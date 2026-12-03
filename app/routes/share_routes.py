"""Share links.

- Management (sign-in required): create · list · revoke. For a folder the progress is polled while it is packed.
- Receiving (no sign-in): GET /s/{token} only shows an info page; the download happens only through that
  page's button (POST). A link-preview bot of a messenger or mail client opening the address neither gets
  the file nor uses up a download.
"""

import asyncio
import contextvars
import logging
import secrets
import threading
import time
from collections import deque
from datetime import datetime
from functools import partial
from urllib.parse import parse_qs, quote

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app import audit, config
from app.i18n import _
from app.pages import render
from app.security import client_key
from app.services import access_code
from app.services import share_service as shares
from app.services.auth_service import require_user
from app.services.share_service import ShareError

router = APIRouter()
logger = logging.getLogger("linuxplorer.share")

STREAM_CHUNK = 256 * 1024
PER_SHARE_STREAMS = 3
TOTAL_STREAMS = 8
_streams: dict[str, int] = {}
_streams_lock = threading.Lock()

# Referrer-Policy is relaxed to same-origin on these pages only: with no-referrer the browser sends
# "Origin: null" on the form POST, which the same-origin check refuses. The page has no outside links
# or resources, so the token cannot leak to another site.
PUBLIC_HEADERS = {
    "Cache-Control": "no-store, max-age=0",
    "X-Robots-Tag": "noindex, nofollow, noarchive, nosnippet",
    "Referrer-Policy": "same-origin",
}


class _Misses:
    """Slows down repeated wrong links (a 256-bit token cannot be guessed; this keeps logs and load down)."""

    PER_CLIENT, WINDOW, LOCKOUT = 20, 600.0, 900.0
    GLOBAL, GLOBAL_LOCKOUT = 300, 300.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen: dict[str, deque[float]] = {}
        self._locked: dict[str, float] = {}
        self._all: deque[float] = deque()
        self._all_locked = 0.0

    def retry_after(self, key: str) -> int:
        now = time.monotonic()
        with self._lock:
            until = max(self._locked.get(key, 0.0), self._all_locked)
            return int(until - now) + 1 if until > now else 0

    def record(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            seen = self._seen.setdefault(key, deque())
            seen.append(now)
            while seen and now - seen[0] > self.WINDOW:
                seen.popleft()
            if len(seen) >= self.PER_CLIENT:
                self._locked[key] = now + self.LOCKOUT
                seen.clear()
            self._all.append(now)
            while self._all and now - self._all[0] > self.WINDOW:
                self._all.popleft()
            if len(self._all) >= self.GLOBAL:
                self._all_locked = now + self.GLOBAL_LOCKOUT
                self._all.clear()
            if len(self._seen) > 5000:
                for stale in [k for k, v in self._seen.items() if not v]:
                    self._seen.pop(stale, None)
                    self._locked.pop(stale, None)


_misses = _Misses()


# ── Management ────────────────────────────────────────────────────────────────
class ShareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=4096)
    minutes: int = Field(
        default=shares.MINUTES_DEFAULT, ge=shares.MINUTES_MIN, le=shares.MINUTES_MAX
    )
    max_downloads: int = Field(default=0, ge=0, le=1000)
    skip_ignored: bool = False
    # require an access code, delivered separately from the link, to download
    require_code: bool = False


_jobs: dict[str, dict] = {}
JOBS_MAX = 2
_JOB_FIELDS = (
    "state",
    "stage",
    "files",
    "files_total",
    "done_bytes",
    "total_bytes",
    "url",
    "code",
    "share",
    "error",
)


def _link(token: str, code: str | None, share: dict) -> dict:
    return {"state": "done", "url": f"/s/{token}", "code": code, "share": share}


def _created(request: Request, share: dict) -> None:
    audit.record(
        "share.created",
        request,
        id=share["id"],
        path=share["path"],
        minutes=round((share["expires"] - share["created"]) / 60),
        max_downloads=share["max_downloads"],
        code=share["has_code"],
    )


def _run_job(job: dict, real, body: ShareRequest, request: Request) -> None:
    def progress(state: dict) -> bool:
        job.update(state)
        return job["cancel"] or time.monotonic() - job["seen"] > 30

    try:
        archive, size = shares.zip_for_share(real, body.skip_ignored, progress)
        token, code, share = shares.create(
            real,
            "dir",
            body.minutes,
            body.max_downloads,
            archive,
            size,
            require_code=body.require_code,
        )
    except (ShareError, OSError) as error:
        message = str(error) if isinstance(error, ShareError) else ""
        job.update(state="error", error=message or _("공유 링크를 만들지 못했습니다."))
        return
    except Exception:
        logger.exception("creating share link failed · %s", real)
        job.update(state="error", error=_("공유 링크를 만들지 못했습니다."))
        return
    _created(request, share)
    job.update(_link(token, code, share))


@router.post("/api/share")
async def create_share(
    body: ShareRequest, request: Request, user: str = Depends(require_user)
):
    try:
        real, kind = await asyncio.to_thread(shares.check_target, body.path)
        if kind == "file":
            token, code, share = await asyncio.to_thread(
                partial(
                    shares.create,
                    real,
                    kind,
                    body.minutes,
                    body.max_downloads,
                    require_code=body.require_code,
                )
            )
            _created(request, share)
            return _link(token, code, share)
    except ShareError as error:
        raise HTTPException(400, str(error)) from error
    except OSError as error:
        raise HTTPException(400, _("공유할 수 없는 파일이나 폴더입니다.")) from error
    now = time.monotonic()
    for job_id in [
        j
        for j, job in _jobs.items()
        if job["state"] != "running" and now - job["seen"] > 600
    ]:
        _jobs.pop(job_id, None)
    if sum(job["state"] == "running" for job in _jobs.values()) >= JOBS_MAX:
        raise HTTPException(
            429, _("묶는 중인 공유가 있습니다. 잠시 뒤 다시 시도하세요.")
        )
    job_id = secrets.token_urlsafe(18)
    job = {
        "state": "running",
        "stage": "scan",
        "files": 0,
        "cancel": False,
        "seen": now,
    }
    _jobs[job_id] = job
    # run in a copy of the request context: same root folder and language as this request
    threading.Thread(
        target=contextvars.copy_context().run,
        args=(_run_job, job, real, body, request),
        daemon=True,
        name="share-zip",
    ).start()
    return {"state": "running", "job": job_id}


@router.get("/api/share/job/{job_id}", dependencies=[Depends(require_user)])
async def share_job(job_id: str):
    job = _jobs.get(job_id)
    if job is None:
        raise HTTPException(404, _("작업을 찾을 수 없습니다."))
    job["seen"] = time.monotonic()
    result = {key: job[key] for key in _JOB_FIELDS if key in job}
    if job["state"] != "running":
        _jobs.pop(job_id, None)  # the link is handed out only once
    return result


@router.delete("/api/share/job/{job_id}", dependencies=[Depends(require_user)])
async def cancel_share_job(job_id: str):
    job = _jobs.get(job_id)
    if job is not None:
        job["cancel"] = True
    return {"ok": True}


@router.get("/api/shares", dependencies=[Depends(require_user)])
async def list_shares():
    return {
        "shares": await asyncio.to_thread(shares.active),
        "enabled": config.get("sharing_enabled"),
    }


@router.delete("/api/shares/{share_id}")
async def revoke_share(
    request: Request,
    share_id: str = Path(pattern=r"^[0-9a-f]{16}$"),
    user: str = Depends(require_user),
):
    share = await asyncio.to_thread(shares.revoke, share_id)
    if share is None:
        raise HTTPException(404, _("이미 없는 링크입니다."))
    audit.record("share.revoked", request, id=share_id, path=share["path"])
    return {"ok": True}


@router.delete("/api/shares")
async def revoke_all_shares(request: Request, user: str = Depends(require_user)):
    count = await asyncio.to_thread(shares.revoke_all)
    audit.record("share.revoked_all", request, count=count)
    return {"ok": True, "count": count}


# ── Receiving (no sign-in) ────────────────────────────────────────────────────
def _size(n: int) -> str:
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{n} B"


def _page(request: Request, status: int, **context):
    response = render(request, "share.html", context, status)
    response.headers.update(PUBLIC_HEADERS)
    return response


def _gone(request: Request):
    return _page(request, 404, missing=True)


def _lookup(request: Request, token: str):
    """(share info, error response): only one of them is set.

    A correct link opens regardless of the lockout, so a receiver is not blocked when someone else
    hammers wrong links. Only wrong links are counted and slowed.
    """
    share = shares.find(token)
    if share is not None:
        return share, None
    key = client_key(request)
    wait = _misses.retry_after(key)
    if wait:
        response = _page(request, 429, locked=True)
        response.headers["Retry-After"] = str(wait)
        return None, response
    _misses.record(key)
    logger.warning("unknown or expired share link · client=%s", key)
    return None, _gone(request)


@router.get("/s/{token}")
async def share_page(request: Request, token: str):
    share, error = await asyncio.to_thread(_lookup, request, token)
    if error:
        return error
    if share.get("code_hash"):
        # before the code is entered not even the file name or size is shown
        return _page(request, 200, need_code=True, action=f"/s/{token}")
    left = (
        share["max_downloads"] - share["downloads"] if share["max_downloads"] else None
    )
    expires = datetime.fromtimestamp(share["expires"])
    return _page(
        request,
        200,
        name=share["name"],
        is_dir=share["kind"] == "dir",
        size=_size(share["size"]),
        expires_text=_(
            "{expires}까지 받을 수 있습니다 (약 {minutes}분 남음)",
            expires=expires.strftime(_("%m월 %d일 %H:%M")).lstrip("0"),
            minutes=max(1, int((share["expires"] - time.time() + 59) // 60)),
        ),
        left_text=_("{left}번 더 받을 수 있습니다", left=left) if left else "",
        action=f"/s/{token}",
    )


CODE_FORM_MAX = 1024


async def _form_code(request: Request) -> str:
    """Access code sent by the form (empty when the body is too large or of another type)."""
    if not (request.headers.get("content-type") or "").startswith(
        "application/x-www-form-urlencoded"
    ):
        return ""
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > CODE_FORM_MAX:
            return ""
    values = parse_qs(body.decode("utf-8", "replace"), max_num_fields=4).get("code")
    return values[0] if values else ""


async def _code_denied(request: Request, share: dict, token: str):
    """None when the access code is correct, otherwise the page that asks for it again."""
    result = await asyncio.to_thread(
        access_code.check, share, await _form_code(request)
    )
    if result:
        return None
    if result is None:
        wait = access_code.locked(share["id"]) or 60
        if access_code.should_notify(share["id"]):
            audit.record(
                "share.code_locked", request, id=share["id"], path=share["path"]
            )
        response = _page(
            request,
            429,
            code_locked=True,
            wait_text=_(
                "접근 코드가 여러 번 틀려 약 {wait}분 동안 막혔습니다.",
                wait=max(1, (wait + 59) // 60),
            ),
        )
        response.headers["Retry-After"] = str(wait)
        return response
    logger.warning(
        "share link access code wrong · %s · client=%s",
        share["id"],
        client_key(request),
    )
    return _page(request, 403, need_code=True, wrong=True, action=f"/s/{token}")


def _take_slot(share_id: str) -> bool:
    with _streams_lock:
        if (
            sum(_streams.values()) >= TOTAL_STREAMS
            or _streams.get(share_id, 0) >= PER_SHARE_STREAMS
        ):
            return False
        _streams[share_id] = _streams.get(share_id, 0) + 1
        return True


def _give_slot(share_id: str) -> None:
    with _streams_lock:
        count = _streams.get(share_id, 0) - 1
        if count > 0:
            _streams[share_id] = count
        else:
            _streams.pop(share_id, None)


@router.post("/s/{token}")
async def share_download(request: Request, token: str):
    share, error = await asyncio.to_thread(_lookup, request, token)
    if error:
        return error
    if share.get("code_hash") and (denied := await _code_denied(request, share, token)):
        return denied
    if not _take_slot(share["id"]):
        response = _page(request, 429, busy=True)
        response.headers["Retry-After"] = "30"
        return response
    try:
        try:
            source, size = await asyncio.to_thread(shares.open_shared, share)
        except FileNotFoundError:
            _give_slot(share["id"])
            return _gone(request)
        claimed = await asyncio.to_thread(shares.claim, token)
        if claimed is None:  # expired, used up or revoked in the meantime
            source.close()
            _give_slot(share["id"])
            return _gone(request)
    except BaseException:
        _give_slot(share["id"])
        raise

    async def body():
        try:
            while chunk := await asyncio.to_thread(source.read, STREAM_CHUNK):
                yield chunk
        finally:
            source.close()
            _give_slot(share["id"])

    # the owner sees every download in Settings › Activity
    audit.record(
        "share.downloaded",
        request,
        id=share["id"],
        path=share["path"],
        count=claimed["downloads"],
    )
    fallback = "download.zip" if share["kind"] == "dir" else "download"
    headers = {
        **PUBLIC_HEADERS,
        "Content-Disposition": f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(share['name'])}",
        "Content-Length": str(size),
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
    }
    media = "application/zip" if share["kind"] == "dir" else "application/octet-stream"
    return StreamingResponse(body(), media_type=media, headers=headers)
