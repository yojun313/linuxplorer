"""Server settings, edited in the browser (Settings) and stored in `.state/config.json`.

There is no required `.env`. On the very first start, values from an older `.env` (ROOT_DIR, PORT,
ALLOWED_HOSTS, COOKIE_SECURE, ACCESS_TOKEN_EXPIRE_MINUTES) are imported once so an existing install keeps
working; after that the file in the state folder is the only source.

Each setting has a type, a default and bounds, and is validated here no matter who writes it.
`restart` marks the few that only take effect after the server restarts (bind address and port).
`elevated` marks the ones that change who can reach what: the browser has to confirm the password
(or a passkey) again shortly before changing them.
"""

import os
import re
from dataclasses import dataclass
from pathlib import Path

from app.paths import JsonStore

HOST_RE = re.compile(r"^(\*\.)?[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$|^\[[0-9a-f:]+\]$")
NAME_RE = re.compile(r"^[^/\\\x00]{1,128}$")


@dataclass(frozen=True)
class Setting:
    kind: str  # bool | int | str | list | choice
    default: object
    section: str
    low: int = 0
    high: int = 0
    choices: tuple = ()
    restart: bool = False
    elevated: bool = False


SETTINGS: dict[str, Setting] = {
    # files
    "root_dir": Setting("str", "", "files", elevated=True),
    "read_only": Setting("bool", False, "files", elevated=True),
    "trash_enabled": Setting("bool", True, "files"),
    "trash_retention_days": Setting("int", 30, "files", 0, 3650),
    "thumbnails_enabled": Setting("bool", True, "files"),
    "blocked_names": Setting("list", [], "files", elevated=True),
    # network
    "host": Setting(
        "choice",
        "127.0.0.1",
        "network",
        choices=("127.0.0.1", "0.0.0.0", "::1", "::"),
        restart=True,
        elevated=True,
    ),
    "port": Setting("int", 8003, "network", 1024, 65535, restart=True, elevated=True),
    "allowed_hosts": Setting("list", [], "network", elevated=True),
    "https_only": Setting("bool", False, "network", elevated=True),
    # sign-in
    "session_max_hours": Setting("int", 24, "signin", 1, 8760, elevated=True),
    "session_idle_minutes": Setting("int", 480, "signin", 5, 525600, elevated=True),
    "login_max_attempts": Setting("int", 5, "signin", 3, 50, elevated=True),
    "login_lockout_minutes": Setting("int", 15, "signin", 1, 1440, elevated=True),
    # limits
    "upload_max_mb": Setting("int", 1024, "limits", 1, 102400),
    "text_preview_kb": Setting("int", 128, "limits", 16, 4096),
    "text_edit_max_mb": Setting("int", 2, "limits", 1, 32),
    "job_timeout_seconds": Setting("int", 120, "limits", 10, 3600),
    "job_concurrency": Setting("int", 2, "limits", 1, 8),
    "extract_max_mb": Setting("int", 2048, "limits", 1, 102400),
    "extract_max_entries": Setting("int", 10000, "limits", 100, 1000000),
    # sharing
    "sharing_enabled": Setting("bool", True, "sharing", elevated=True),
    "share_default_minutes": Setting("int", 15, "sharing", 1, 10080),
    "share_max_minutes": Setting("int", 10080, "sharing", 1, 10080),
    "share_require_code": Setting("bool", False, "sharing", elevated=True),
    "share_zip_max_mb": Setting("int", 4096, "sharing", 1, 1048576),
    # updates: fetch Linuxplorer's own repository and move to new versions (app/services/self_update.py).
    # It runs whatever is pushed there, so turning it on asks for the password again.
    "auto_update": Setting("bool", False, "updates", elevated=True),
    "auto_update_hours": Setting("int", 1, "updates", 1, 168),
    # display
    "language": Setting("choice", "auto", "display", choices=("auto", "ko", "en")),
}

_store = JsonStore("config.json", {})


class SettingError(ValueError):
    """A message for the user. `localized()` gives it in the language of the current request."""

    def __init__(self, text: str, **values) -> None:
        super().__init__(text.format(**values) if values else text)
        self.text, self.values = text, values

    def localized(self) -> str:
        from app.i18n import _

        return _(self.text, **self.values)


def _clean_list(key: str, value) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[\s,]+", value)
    if not isinstance(value, list) or len(value) > 64:
        raise SettingError("목록 형식이 올바르지 않습니다.")
    out: list[str] = []
    for item in value:
        item = str(item).strip()
        if not item:
            continue
        if key == "allowed_hosts":
            item = item.lower()
            if not HOST_RE.fullmatch(item):
                raise SettingError(
                    "허용할 수 없는 호스트 이름입니다: {item}", item=item
                )
        elif not NAME_RE.fullmatch(item) or item in {".", ".."}:
            raise SettingError("사용할 수 없는 이름입니다: {item}", item=item)
        if item not in out:
            out.append(item)
    return out


def validate(key: str, value):
    spec = SETTINGS.get(key)
    if spec is None:
        raise SettingError("알 수 없는 설정입니다: {key}", key=key)
    if spec.kind == "bool":
        if not isinstance(value, bool):
            raise SettingError("켜기/끄기 값이어야 합니다.")
        return value
    if spec.kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise SettingError("숫자를 입력하세요.")
        if not spec.low <= value <= spec.high:
            raise SettingError(
                "{low}에서 {high} 사이의 값을 입력하세요.", low=spec.low, high=spec.high
            )
        return value
    if spec.kind == "choice":
        if value not in spec.choices:
            raise SettingError("선택할 수 없는 값입니다.")
        return value
    if spec.kind == "list":
        return _clean_list(key, value)
    if not isinstance(value, str) or len(value) > 4096 or "\x00" in value:
        raise SettingError("값이 올바르지 않습니다.")
    return value


def _legacy_defaults() -> dict:
    """One-time import of an older .env based install."""
    out: dict = {}
    env = os.environ
    if env.get("ROOT_DIR"):
        out["root_dir"] = os.path.realpath(env["ROOT_DIR"])
    try:
        # the settings.sqlite3 written by earlier versions wins over .env
        import sqlite3

        from app.paths import STATE_DIR

        db_path = STATE_DIR / "settings.sqlite3"
        if db_path.exists():
            with sqlite3.connect(db_path) as db:
                row = db.execute(
                    "SELECT value FROM settings WHERE key='root'"
                ).fetchone()
                if row:
                    out["root_dir"] = row[0]
    except Exception:  # noqa: BLE001, S110 - a broken legacy file must not stop the start
        pass
    if env.get("PORT", "").isdigit():
        out["port"] = int(env["PORT"])
    if env.get("HOST") in SETTINGS["host"].choices:
        out["host"] = env["HOST"]
    hosts = [h.strip().lower() for h in env.get("ALLOWED_HOSTS", "").split(",")]
    hosts = [h for h in hosts if h and HOST_RE.fullmatch(h)]
    if hosts:
        out["allowed_hosts"] = hosts
    if env.get("COOKIE_SECURE", "").lower() == "true":
        out["https_only"] = True
    minutes = env.get("ACCESS_TOKEN_EXPIRE_MINUTES", "")
    if minutes.isdigit() and int(minutes) >= 60:
        out["session_max_hours"] = min(8760, int(minutes) // 60)
        out["session_idle_minutes"] = int(minutes)
    return out


def _data() -> dict:
    data = _store.load()
    if not data and not _store.path.exists():
        with _store.lock:
            if not _store.path.exists():
                seeded = {}
                for key, value in _legacy_defaults().items():
                    try:
                        seeded[key] = validate(key, value)
                    except SettingError:
                        continue
                seeded.setdefault("root_dir", str(Path.home()))
                _store.save(seeded)
        data = _store.load()
    return data


def get(key: str):
    value = _data().get(key)
    spec = SETTINGS[key]
    if value is None:
        if key == "root_dir":
            return str(Path.home())
        return list(spec.default) if spec.kind == "list" else spec.default
    return value


def all_values() -> dict:
    return {key: get(key) for key in SETTINGS}


def describe() -> dict:
    """What the Settings screen needs to draw a field: type, bounds, flags."""
    return {
        key: {
            "kind": spec.kind,
            "section": spec.section,
            "default": spec.default,
            "min": spec.low,
            "max": spec.high,
            "choices": list(spec.choices),
            "restart": spec.restart,
            "elevated": spec.elevated,
        }
        for key, spec in SETTINGS.items()
    }


def update(values: dict) -> dict:
    """Validate everything first, then write once. Returns {key: (old, new)} for what actually changed."""
    cleaned = {key: validate(key, value) for key, value in values.items()}
    changed: dict = {}
    with _store.lock:
        data = dict(_data())
        for key, value in cleaned.items():
            old = get(key)
            if old != value:
                changed[key] = (old, value)
                data[key] = value
        if changed:
            _store.save(data)
    return changed
