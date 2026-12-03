"""HTTP security layer: Host allow-list, same-origin and CSRF checks, request size limits, security headers,
and the sign-in rate limiter.

Linuxplorer can read and change every file under its root folder, so access to it is close to shell access.
Everything a browser could be tricked into doing (CSRF, DNS rebinding, clickjacking, script injection through
a file name or a file's contents) is narrowed here, in one place, before any route runs.
"""

import hmac
import logging
import re
import secrets
import threading
import time
from collections import deque
from http.cookies import SimpleCookie
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import config
from app.i18n import current_lang, pick_lang, translate
from app.services.settings_service import configured_root, root_context

logger = logging.getLogger("linuxplorer.security")

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
CSRF_COOKIE = "lp_csrf"
SHARE_DOWNLOAD = re.compile(r"^/s/[A-Za-z0-9_-]{43}$")
LANG_COOKIE = "lp_lang"

# Every script, style and font is served by this app: no CDN, no inline script, no eval.
# Even if a file name or file content were injected into a page as HTML, a script in it would not run.
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "font-src 'self'",
        "img-src 'self' data: blob:",
        "media-src 'self' blob:",
        "connect-src 'self'",
        "manifest-src 'self'",
        "frame-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)
SECURITY_HEADERS = {
    "content-security-policy": CONTENT_SECURITY_POLICY,
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "permissions-policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), serial=(), hid=()",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
    "x-permitted-cross-domain-policies": "none",
    "x-robots-tag": "noindex, nofollow, noarchive",
}
# The headers a user-supplied file is served with: it may be shown, never run.
FILE_CSP = "sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'"
PDF_CSP = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'"


def hostname(host: str) -> str:
    host = (host or "").strip().lower()
    if host.startswith("["):
        return host.split("]")[0] + "]"
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def host_allowed(host: str, allowed: list[str] | None = None) -> bool:
    if allowed is None:
        allowed = config.get("allowed_hosts")
    if not allowed:
        return True
    name = hostname(host)
    if name in LOOPBACK_HOSTS or name in allowed:
        return True
    return any(a.startswith("*.") and name.endswith(a[1:]) for a in allowed)


def same_origin(headers: Headers) -> bool:
    """The Origin header (Referer when absent) must name this very host. Missing both is refused."""
    source = headers.get("origin") or headers.get("referer")
    if not source or source == "null":
        return False
    host = (headers.get("host") or "").strip().lower()
    try:
        return bool(host) and urlsplit(source).netloc.lower() == host
    except ValueError:
        return False


def is_https(scope: Scope) -> bool:
    return scope.get("scheme") in {"https", "wss"} or config.get("https_only")


def request_is_https(request) -> bool:
    """HTTPS as the browser sees it. Behind a proxy that does not pass X-Forwarded-Proto the scheme here
    is http, so the browser's own Origin header is consulted too."""
    return (
        request.url.scheme == "https"
        or (request.headers.get("origin") or "").startswith("https://")
        or bool(config.get("https_only"))
    )


def body_limit(path: str) -> int:
    if path == "/explorer/api/upload":
        return config.get("upload_max_mb") * 1024 * 1024 + 1024 * 1024
    if path == "/explorer/api/text":
        # JSON escaping can double the size of a text file
        return config.get("text_edit_max_mb") * 1024 * 1024 * 2 + 64 * 1024
    return 256 * 1024


class _TooLarge(Exception):
    pass


class SecurityMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            if scope["type"] == "websocket":  # the app has no WebSocket endpoints
                await send({"type": "websocket.close", "code": 1008})
                return
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        path = scope.get("path", "")
        cookies = SimpleCookie()
        try:
            cookies.load(headers.get("cookie", ""))
        except Exception:  # noqa: BLE001 - a malformed cookie header is simply ignored
            cookies = SimpleCookie()
        lang_cookie = cookies[LANG_COOKIE].value if LANG_COOKIE in cookies else None
        lang = pick_lang(
            lang_cookie, headers.get("accept-language"), config.get("language")
        )
        lang_token = current_lang.set(lang)
        # one root per request: a settings change never splits a request across two roots
        root_token = root_context.set(configured_root())
        csrf_cookie = cookies[CSRF_COOKIE].value if CSRF_COOKIE in cookies else ""
        csrf = csrf_cookie if len(csrf_cookie) >= 32 else secrets.token_urlsafe(32)
        scope.setdefault("state", {})["csrf_token"] = csrf
        scope["state"]["lang"] = lang
        send = self._with_headers(send, scope, None if csrf_cookie == csrf else csrf)

        async def reject(status: int, text: str) -> None:
            response = JSONResponse(
                {"detail": translate(text, lang)}, status_code=status
            )
            await response(scope, receive, send)

        try:
            if not host_allowed(headers.get("host") or ""):
                logger.warning("blocked Host %r on %s", headers.get("host"), path)
                await reject(400, "허용되지 않은 주소로 접속했습니다.")
                return

            if scope["method"] in UNSAFE_METHODS:
                if not same_origin(headers):
                    logger.warning(
                        "blocked cross-origin %s %s from %r",
                        scope["method"],
                        path,
                        headers.get("origin") or headers.get("referer"),
                    )
                    await reject(403, "다른 사이트의 요청은 허용하지 않습니다.")
                    return
                supplied = headers.get("x-csrf-token", "")
                # A share link's download button is a plain form on a page without a session:
                # the link token is the whole credential, so only the same-origin check applies.
                if not SHARE_DOWNLOAD.match(path) and (
                    not csrf_cookie
                    or not hmac.compare_digest(supplied.encode(), csrf_cookie.encode())
                ):
                    await reject(
                        403, "요청을 확인할 수 없습니다. 페이지를 새로고침하세요."
                    )
                    return

            limit = body_limit(path)
            length = headers.get("content-length")
            if length is not None and (not length.isdigit() or int(length) > limit):
                await reject(413, "요청 크기 제한을 초과합니다.")
                return

            received = 0

            async def limited_receive() -> Message:
                nonlocal received
                message = await receive()
                if message["type"] == "http.request":
                    received += len(message.get("body", b""))
                    if received > limit:
                        raise _TooLarge
                return message

            started = False
            inner_send = send

            async def tracking_send(message: Message) -> None:
                nonlocal started
                if message["type"] == "http.response.start":
                    started = True
                await inner_send(message)

            try:
                await self.app(scope, limited_receive, tracking_send)
            except _TooLarge:
                if not started:
                    await reject(413, "요청 크기 제한을 초과합니다.")
        finally:
            current_lang.reset(lang_token)
            root_context.reset(root_token)

    def _with_headers(self, send: Send, scope: Scope, new_csrf: str | None) -> Send:
        path = scope.get("path", "")
        secure = is_https(scope)

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if k.lower() != b"server"
                ]
                present = {name.lower() for name, _ in raw}
                for name, value in SECURITY_HEADERS.items():
                    if name.encode() not in present:
                        raw.append((name.encode(), value.encode()))
                if secure and b"strict-transport-security" not in present:
                    raw.append((b"strict-transport-security", b"max-age=63072000"))
                if b"cache-control" not in present:
                    static = path.startswith("/static/") and b"v=" in scope.get(
                        "query_string", b""
                    )
                    raw.append(
                        (
                            b"cache-control",
                            b"public, max-age=31536000, immutable"
                            if static
                            else b"no-store",
                        )
                    )
                if new_csrf:
                    cookie = (
                        f"{CSRF_COOKIE}={new_csrf}; Path=/; HttpOnly; SameSite=Strict"
                    )
                    if secure:
                        cookie += "; Secure"
                    raw.append((b"set-cookie", cookie.encode()))
                message["headers"] = raw
            await send(message)

        return send_wrapper


class LoginRateLimiter:
    """Slows down password guessing. Limits failures per client address and, against attempts spread over
    many addresses, in total. Kept in memory: a restart clears it."""

    GLOBAL_FACTOR = 6

    def __init__(self) -> None:
        self._failures: dict[str, deque[float]] = {}
        self._locked_until: dict[str, float] = {}
        self._global: deque[float] = deque()
        self._global_locked_until = 0.0
        self._lock = threading.Lock()

    @staticmethod
    def _limits() -> tuple[int, int]:
        return config.get("login_max_attempts"), config.get(
            "login_lockout_minutes"
        ) * 60

    def retry_after(self, key: str) -> int:
        with self._lock:
            now = time.monotonic()
            until = max(self._locked_until.get(key, 0), self._global_locked_until)
            if until <= now:
                self._locked_until.pop(key, None)
                return 0
            return int(until - now) + 1

    def record_failure(self, key: str) -> None:
        attempts, lockout = self._limits()
        now = time.monotonic()
        with self._lock:
            failures = self._failures.setdefault(key, deque())
            failures.append(now)
            while failures and now - failures[0] > lockout:
                failures.popleft()
            if len(failures) >= attempts:
                self._locked_until[key] = now + lockout
                failures.clear()
                logger.warning("sign-in locked for %s (%ss)", key, lockout)
            self._global.append(now)
            while self._global and now - self._global[0] > lockout:
                self._global.popleft()
            if len(self._global) >= attempts * self.GLOBAL_FACTOR:
                self._global_locked_until = now + lockout
                self._global.clear()
                logger.error(
                    "too many failed sign-ins overall; all sign-ins locked for %ss",
                    lockout,
                )
            if len(self._failures) > 10000:
                for stale in [
                    k
                    for k, v in self._failures.items()
                    if not v or now - v[-1] > lockout
                ]:
                    self._failures.pop(stale, None)

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
            self._locked_until.pop(key, None)


login_limiter = LoginRateLimiter()


def client_key(request) -> str:
    # Behind a reverse proxy on this machine, uvicorn fills client from X-Forwarded-For.
    return request.client.host if request.client else "unknown"
