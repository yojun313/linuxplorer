"""Account, sign-in and sessions.

- Account: one administrator, created in the browser on first run (or in the terminal with
  `linuxplorer setup`). The password is stored only as a PBKDF2 hash in `.state/auth.json`.
- Two-factor: TOTP (RFC 6238) enrolled in the browser, with one-time recovery codes. A code is never
  accepted twice.
- Sessions: the cookie holds a random ID; the server keeps its SHA-256 in `.state/sessions.json`. Signing
  out, signing out everywhere and expiry therefore work on the server and survive a restart.
- Step-up: changing security-relevant settings needs the password (or a passkey) again within the last
  ten minutes, so a borrowed, unlocked browser cannot quietly open the server up.
"""

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import struct
import threading
import time

from fastapi import HTTPException, Request

from app import config
from app.i18n import _
from app.paths import JsonStore, state_dir, state_file

logger = logging.getLogger("linuxplorer.auth")

PBKDF2_ITERATIONS = 600_000
MIN_PASSWORD = 10
ELEVATION_SECONDS = 10 * 60
USERNAME_RE = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")
WEAK_PASSWORDS = {
    "changeme",
    "password",
    "password1",
    "password123",
    "1234567890",
    "0123456789",
    "qwertyuiop",
    "linuxplorer",
    "administrator",
    "letmein123",
    "iloveyou123",
}

_auth = JsonStore("auth.json", {})


# ── Password ──────────────────────────────────────────────────────────────────


def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password_hash(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, digest = encoded.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), base64.b64decode(salt), int(iterations)
        )
    except ValueError, TypeError:
        return False
    return hmac.compare_digest(actual, expected)


# Verified when the user name is wrong, so a wrong name and a wrong password take the same time.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def password_problem(password: str, username: str = "") -> str | None:
    if len(password) < MIN_PASSWORD:
        return _("비밀번호는 {n}자 이상이어야 합니다.", n=MIN_PASSWORD)
    if len(password) > 256:
        return _("비밀번호가 너무 깁니다.")
    lowered = password.lower()
    if lowered in WEAK_PASSWORDS or len(set(password)) < 4:
        return _("너무 흔하거나 단순한 비밀번호입니다. 다른 값을 사용하세요.")
    if username and lowered == username.lower():
        return _("비밀번호는 아이디와 달라야 합니다.")
    return None


# ── Account ───────────────────────────────────────────────────────────────────


def account() -> dict:
    return _auth.load()


def is_setup() -> bool:
    data = account()
    return bool(data.get("username") and data.get("pass_hash"))


def username() -> str:
    return str(account().get("username") or "")


def create_account(name: str, password: str, *, enforce_policy: bool = True) -> None:
    if not USERNAME_RE.fullmatch(name or ""):
        raise ValueError(
            _("아이디는 영문, 숫자와 . _ @ - 만 사용할 수 있습니다 (64자 이하).")
        )
    if enforce_policy:
        problem = password_problem(password, name)
        if problem:
            raise ValueError(problem)
    with _auth.lock:
        data = dict(account())
        data.update(
            username=name,
            pass_hash=hash_password(password),
            created=data.get("created") or time.time(),
            changed_at=time.time(),
        )
        _auth.save(data)
    state_file("setup.code").unlink(missing_ok=True)


def import_legacy_env() -> bool:
    """An older install kept the login in .env (ADMIN_USERNAME / ADMIN_PASSWORD). Import it once, as a hash."""
    if is_setup():
        return False
    name = os.getenv("ADMIN_USERNAME") or os.getenv("ADMIN_USER") or ""
    password = os.getenv("ADMIN_PASSWORD") or os.getenv("ADMIN_PASS") or ""
    if not name or not password or password == "changeme":
        return False
    try:
        create_account(name, password, enforce_policy=False)
    except ValueError:
        return False
    logger.warning(
        "Imported the login from .env into the private state folder. "
        "The plain-text ADMIN_PASSWORD line in .env is no longer used: remove it."
    )
    return True


def check_password(password: str) -> bool:
    encoded = str(account().get("pass_hash") or "")
    if not encoded:
        verify_password_hash(password, _DUMMY_HASH)
        return False
    return verify_password_hash(password, encoded)


def authenticate(name: str, password: str) -> bool:
    user_ok = hmac.compare_digest(name.encode(), username().encode()) and is_setup()
    pass_ok = (
        check_password(password)
        if user_ok
        else verify_password_hash(password, _DUMMY_HASH) and False
    )
    return user_ok and pass_ok


def change_password(current: str, new: str) -> None:
    if not check_password(current):
        raise ValueError(_("현재 비밀번호가 맞지 않습니다."))
    problem = password_problem(new, username())
    if problem:
        raise ValueError(problem)
    if hmac.compare_digest(new.encode(), current.encode()):
        raise ValueError(_("새 비밀번호가 현재 비밀번호와 같습니다."))
    set_password(new)


def set_password(new: str) -> None:
    with _auth.lock:
        data = dict(account())
        data.update(pass_hash=hash_password(new), changed_at=time.time())
        _auth.save(data)


# ── First-run setup code ──────────────────────────────────────────────────────
# Until an account exists, whoever reaches the server first could claim it. The setup page therefore asks
# for a code that is only shown where the server was started (terminal / log) and stored with mode 600.


def setup_code() -> str | None:
    if is_setup():
        return None
    path = state_file("setup.code")
    try:
        code = path.read_text(encoding="utf-8").strip()
        if code:
            return code
    except OSError:
        pass
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    code = "-".join(
        "".join(secrets.choice(alphabet) for _i in range(4)) for _j in range(3)
    )
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(code)
    return code


def setup_code_matches(code: str) -> bool:
    expected = setup_code()
    supplied = re.sub(r"[^A-Z0-9]", "", (code or "").upper())
    return bool(expected) and hmac.compare_digest(
        supplied.encode(), expected.replace("-", "").encode()
    )


# ── TOTP (RFC 6238) ───────────────────────────────────────────────────────────

TOTP_PENDING_SECONDS = 15 * 60
TOTP_MAX_ATTEMPTS = 6
RECOVERY_CODES = 10
_totp_lock = threading.Lock()
_totp_pending: dict[str, dict] = {}


def _b32decode(secret: str) -> bytes:
    return base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)


def totp_code(secret: str, counter: int, digits: int = 6) -> str:
    digest = hmac.new(
        _b32decode(secret), struct.pack(">Q", counter), hashlib.sha1
    ).digest()
    offset = digest[-1] & 0x0F
    value = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return str(value % 10**digits).zfill(digits)


class _TotpGuard:
    """Allows ±30 seconds of clock drift, and never accepts a time step that was already used."""

    def __init__(self) -> None:
        self.last_counter = -1
        self.lock = threading.Lock()

    def verify(self, secret: str, code: str) -> bool:
        code = re.sub(r"\s", "", code or "")
        if len(code) != 6 or not code.isdigit() or not secret:
            return False
        current = int(time.time() // 30)
        with self.lock:
            for counter in (current - 1, current, current + 1):
                if counter > self.last_counter and hmac.compare_digest(
                    totp_code(secret, counter), code
                ):
                    self.last_counter = counter
                    return True
        return False


totp_guard = _TotpGuard()


def _totp() -> dict:
    value = account().get("totp")
    return value if isinstance(value, dict) else {}


def totp_enabled() -> bool:
    return bool(_totp().get("secret"))


def totp_status() -> dict:
    state = _totp()
    enabled = bool(state.get("secret"))
    return {
        "enabled": enabled,
        "enabled_at": state.get("enabled_at"),
        "recovery_left": len(state.get("recovery") or []) if enabled else 0,
        "prompt": not enabled and not account().get("totp_dismissed"),
    }


def passkey_prompt() -> bool:
    """Ask after sign-in whether to add a passkey: none yet, and not told to stop asking."""
    from app.services import passkeys

    return not account().get("passkey_dismissed") and not passkeys.any_registered()


def totp_dismiss() -> None:
    """Do not ask again after sign-in about two-factor codes or a passkey (both stay in Settings)."""
    with _auth.lock:
        data = dict(account())
        data["totp_dismissed"] = True
        data["passkey_dismissed"] = True
        _auth.save(data)


def _qr_svg(text: str) -> str:
    """Drawn on the server, so the secret never leaves this site."""
    try:
        import io

        import segno

        buffer = io.BytesIO()
        segno.make(text, error="m").save(
            buffer, kind="svg", scale=5, border=2, xmldecl=False, svgns=True, nl=False
        )
        return buffer.getvalue().decode("utf-8")
    except Exception:
        logger.debug("QR code could not be drawn", exc_info=True)
        return ""


def totp_begin(sid: str) -> dict:
    from urllib.parse import quote

    if totp_enabled():
        raise ValueError(_("2단계 인증이 이미 켜져 있습니다."))
    secret = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    with _totp_lock:
        now = time.time()
        for key in [
            k for k, v in _totp_pending.items() if now - v["at"] > TOTP_PENDING_SECONDS
        ]:
            del _totp_pending[key]
        _totp_pending[sid] = {"secret": secret, "at": now, "tries": 0}
    label = quote(f"Linuxplorer:{username() or 'admin'}")
    uri = (
        f"otpauth://totp/{label}?secret={secret}&issuer=Linuxplorer&digits=6&period=30"
    )
    return {
        "secret": " ".join(secret[i : i + 4] for i in range(0, len(secret), 4)),
        "uri": uri,
        "qr": _qr_svg(uri),
    }


def _new_recovery_codes() -> tuple[list[str], list[str]]:
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    codes = [
        "-".join(
            "".join(secrets.choice(alphabet) for _i in range(5)) for _j in range(2)
        )
        for _k in range(RECOVERY_CODES)
    ]
    return codes, [
        hashlib.sha256(c.replace("-", "").encode()).hexdigest() for c in codes
    ]


def totp_enable(sid: str, code: str) -> list[str]:
    """Activate the pending secret once the authenticator shows a matching code. Returns the recovery codes
    (shown once; only their hashes are stored)."""
    with _totp_lock:
        pending = _totp_pending.get(sid)
        if not pending or time.time() - pending["at"] > TOTP_PENDING_SECONDS:
            _totp_pending.pop(sid, None)
            raise ValueError(_("등록 시간이 지났습니다. 처음부터 다시 진행하세요."))
        pending["tries"] += 1
        if pending["tries"] > TOTP_MAX_ATTEMPTS:
            del _totp_pending[sid]
            raise ValueError(
                _("코드를 너무 많이 틀렸습니다. 처음부터 다시 진행하세요.")
            )
        code = re.sub(r"\s", "", code or "")
        current = int(time.time() // 30)
        valid = (
            len(code) == 6
            and code.isdigit()
            and any(
                hmac.compare_digest(totp_code(pending["secret"], counter), code)
                for counter in (current - 1, current, current + 1)
            )
        )
        if not valid:
            raise ValueError(
                _("코드가 맞지 않습니다. 인증 앱에 표시된 6자리 숫자를 입력하세요.")
            )
        codes, hashes = _new_recovery_codes()
        with _auth.lock:
            data = dict(account())
            data["totp"] = {
                "secret": pending["secret"],
                "enabled_at": time.time(),
                "recovery": hashes,
            }
            data.pop("totp_dismissed", None)
            _auth.save(data)
        del _totp_pending[sid]
        totp_guard.last_counter = current
        return codes


def totp_disable() -> None:
    with _auth.lock:
        data = dict(account())
        data.pop("totp", None)
        data["totp_dismissed"] = True
        _auth.save(data)


def recovery_regenerate() -> list[str]:
    if not totp_enabled():
        raise ValueError(_("2단계 인증이 켜져 있지 않습니다."))
    codes, hashes = _new_recovery_codes()
    with _auth.lock:
        data = dict(account())
        data["totp"] = dict(_totp(), recovery=hashes)
        _auth.save(data)
    return codes


def verify_second_factor(code: str) -> str | None:
    """'totp' or 'recovery' when the code is accepted. A recovery code is removed as it is used."""
    state = _totp()
    if totp_guard.verify(str(state.get("secret") or ""), code):
        return "totp"
    cleaned = re.sub(r"[^a-z0-9]", "", (code or "").lower())
    if len(cleaned) != 10:
        return None
    digest = hashlib.sha256(cleaned.encode()).hexdigest()
    with _auth.lock:
        hashes = list(_totp().get("recovery") or [])
        match = next((h for h in hashes if hmac.compare_digest(h, digest)), None)
        if match is None:
            return None
        hashes.remove(match)
        data = dict(account())
        data["totp"] = dict(_totp(), recovery=hashes)
        _auth.save(data)
    return "recovery"


# ── Sign-in tickets (password accepted, second factor still to come) ───────────

TICKET_SECONDS = 5 * 60
TICKET_TRIES = 5
_tickets: dict[str, dict] = {}
_ticket_lock = threading.Lock()


def ticket_issue() -> str:
    ticket = secrets.token_urlsafe(32)
    now = time.time()
    with _ticket_lock:
        for old in [t for t, v in _tickets.items() if now - v["at"] > TICKET_SECONDS]:
            del _tickets[old]
        if len(_tickets) > 2000:
            _tickets.clear()
        _tickets[ticket] = {"at": now, "tries": 0}
    return ticket


def ticket_try(ticket: str) -> bool:
    """Counts one attempt against the ticket; False when it is unknown, expired or used up."""
    with _ticket_lock:
        entry = _tickets.get(ticket or "")
        if not entry or time.time() - entry["at"] > TICKET_SECONDS:
            _tickets.pop(ticket, None)
            return False
        entry["tries"] += 1
        if entry["tries"] > TICKET_TRIES:
            del _tickets[ticket]
            return False
        return True


def ticket_close(ticket: str) -> None:
    with _ticket_lock:
        _tickets.pop(ticket, None)


# ── Sessions ──────────────────────────────────────────────────────────────────


def cookie_name() -> str:
    # The __Host- prefix makes the browser refuse the cookie unless it is Secure, host-only and Path=/.
    return "__Host-lp_session" if config.get("https_only") else "lp_session"


class SessionRegistry:
    FLUSH_INTERVAL = 60

    def __init__(self) -> None:
        self.store = JsonStore("sessions.json", {})
        self.lock = threading.RLock()
        self.dirty_since = 0.0

    def _data(self) -> dict:
        data = self.store.load()
        if not isinstance(data.get("sessions"), dict) or not isinstance(
            data.get("salt"), str
        ):
            data.clear()
            data.update(salt=secrets.token_hex(16), sessions={})
        return data

    def _save(self) -> None:
        self.store.save()
        self.dirty_since = 0.0

    @staticmethod
    def _key(sid: str) -> str:
        return hashlib.sha256(sid.encode()).hexdigest()

    @staticmethod
    def _expired(entry: dict, now: float) -> bool:
        return (
            now - entry.get("created", 0) > config.get("session_max_hours") * 3600
            or now - entry.get("seen", 0) > config.get("session_idle_minutes") * 60
        )

    def create(self, sid: str, meta: dict) -> None:
        now = time.time()
        with self.lock:
            sessions = self._data()["sessions"]
            for key in [k for k, v in sessions.items() if self._expired(v, now)]:
                sessions.pop(key, None)
            while len(sessions) >= 50:  # oldest first
                sessions.pop(min(sessions, key=lambda k: sessions[k].get("seen", 0)))
            sessions[self._key(sid)] = {
                "created": now,
                "seen": now,
                "elevated": now,
                **meta,
            }
            self._save()

    def validate(self, sid: str, ip: str = "") -> dict | None:
        now = time.time()
        with self.lock:
            sessions = self._data()["sessions"]
            entry = sessions.get(self._key(sid))
            if entry is None:
                return None
            if self._expired(entry, now):
                sessions.pop(self._key(sid), None)
                self._save()
                return None
            entry["seen"] = now
            if ip and entry.get("last_ip", entry.get("ip")) != ip:
                entry["last_ip"] = ip
            if not self.dirty_since:
                self.dirty_since = now
            elif now - self.dirty_since > self.FLUSH_INTERVAL:
                self._save()
            return entry

    def elevate(self, sid: str) -> None:
        with self.lock:
            entry = self._data()["sessions"].get(self._key(sid))
            if entry is not None:
                entry["elevated"] = time.time()
                self._save()

    def _public_id(self, key: str) -> str:
        return hashlib.sha256((self._data()["salt"] + "\0" + key).encode()).hexdigest()[
            :20
        ]

    def active(self, current_sid: str = "") -> list[dict]:
        now = time.time()
        current = self._key(current_sid) if current_sid else ""
        with self.lock:
            rows = [
                {
                    "id": self._public_id(key),
                    "created": entry.get("created", 0),
                    "seen": entry.get("seen", 0),
                    "ip": entry.get("ip", ""),
                    "last_ip": entry.get("last_ip", entry.get("ip", "")),
                    "ua": entry.get("ua", ""),
                    "method": entry.get("method", ""),
                    "current": key == current,
                }
                for key, entry in self._data()["sessions"].items()
                if not self._expired(entry, now)
            ]
        return sorted(rows, key=lambda row: (not row["current"], -row["seen"]))

    def revoke(self, sid: str) -> None:
        with self.lock:
            if self._data()["sessions"].pop(self._key(sid), None) is not None:
                self._save()

    def revoke_id(self, public_id: str) -> bool:
        with self.lock:
            sessions = self._data()["sessions"]
            for key in list(sessions):
                if hmac.compare_digest(self._public_id(key), public_id):
                    sessions.pop(key)
                    self._save()
                    return True
        return False

    def revoke_others(self, current_sid: str = "") -> int:
        current = self._key(current_sid) if current_sid else ""
        with self.lock:
            sessions = self._data()["sessions"]
            others = [key for key in sessions if key != current]
            for key in others:
                sessions.pop(key)
            if others:
                self._save()
            return len(others)

    def flush(self) -> None:
        with self.lock:
            if self.dirty_since:
                self._save()


sessions = SessionRegistry()


def start_session(request: Request, response, method: str) -> str:
    """A fresh session ID on every sign-in (no session fixation). Returns the ID."""
    sid = secrets.token_urlsafe(32)
    sessions.create(
        sid,
        {
            "ip": request.client.host if request.client else "",
            "ua": (request.headers.get("user-agent") or "")[:200],
            "method": method,
        },
    )
    from app.security import request_is_https

    response.set_cookie(
        cookie_name(),
        sid,
        max_age=config.get("session_max_hours") * 3600,
        path="/",
        httponly=True,
        secure=request_is_https(request),
        samesite="strict",
    )
    return sid


def end_session(request: Request, response) -> None:
    sid = request.cookies.get(cookie_name())
    if sid:
        sessions.revoke(sid)
    response.delete_cookie(cookie_name(), path="/")


def current_sid(request: Request) -> str:
    return request.cookies.get(cookie_name()) or ""


def current_session(request: Request) -> dict | None:
    sid = current_sid(request)
    if not sid or len(sid) > 128 or not is_setup():
        return None
    return sessions.validate(sid, request.client.host if request.client else "")


def current_user(request: Request) -> str | None:
    return username() if current_session(request) is not None else None


def require_user(request: Request) -> str:
    """Dependency for API routes."""
    if not is_setup():
        raise HTTPException(status_code=409, detail="setup_required")
    user = current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail=_("로그인이 필요합니다."))
    return user


def is_elevated(request: Request) -> bool:
    entry = current_session(request)
    return bool(entry) and time.time() - entry.get("elevated", 0) < ELEVATION_SECONDS


def require_elevated(request: Request) -> str:
    """Dependency for security-relevant changes: the password or a passkey was confirmed recently."""
    user = require_user(request)
    if not is_elevated(request):
        raise HTTPException(status_code=403, detail="reauth_required")
    return user


def ensure_state() -> None:
    state_dir()
    import_legacy_env()
