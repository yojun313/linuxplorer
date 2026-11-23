"""Share links: managing them (signed in) and opening them (anyone with the link)."""

import os

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app import audit, config
from app.i18n import _
from app.pages import render
from app.routes.explorer_routes import (
    _page,
    _scan,
    _sorted,
    download_response,
    serve_inline,
)
from app.security import client_key, login_limiter, request_is_https
from app.services import share_service as shares
from app.services.auth_service import require_user
from app.services.io_service import file_io
from app.services.settings_service import safe_path

router = APIRouter()
TOKEN = Path(pattern=r"^[A-Za-z0-9_-]{20,64}$")


class ShareCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=4096)
    hours: int = Field(ge=1, le=87600)
    password: str = Field(default="", max_length=128)


@router.get("/api/shares", dependencies=[Depends(require_user)])
async def share_list():
    return {"shares": shares.listing(), "enabled": config.get("sharing_enabled")}


@router.post("/api/shares")
def share_create(
    body: ShareCreate, request: Request, user: str = Depends(require_user)
):
    path = safe_path(body.path)
    if not os.path.exists(path):
        raise HTTPException(404, _("찾을 수 없습니다."))
    try:
        share = shares.create(path, os.path.isdir(path), body.hours, body.password)
    except shares.ShareError as error:
        raise HTTPException(400, str(error)) from error
    audit.record("share.created", request, path=path, password=bool(body.password))
    return share


@router.delete("/api/shares/{share_id}")
async def share_revoke(
    request: Request,
    share_id: str = Path(pattern=r"^[0-9a-f]{16}$"),
    user: str = Depends(require_user),
):
    if not shares.revoke(share_id):
        raise HTTPException(404, _("이미 삭제된 공유 링크입니다."))
    audit.record("share.revoked", request, id=share_id)
    return {"ok": True}


@router.delete("/api/shares")
async def share_revoke_all(request: Request, user: str = Depends(require_user)):
    count = shares.revoke_all()
    audit.record("share.revoked_all", request, count=count)
    return {"ok": True, "count": count}


# ── Public side ───────────────────────────────────────────────────────────────


def _cookie(share_id: str) -> str:
    return f"lp_share_{share_id}"


def _open(request: Request, token: str, sub: str = "") -> tuple[str, dict, str]:
    """(share id, share, real path of `sub` inside it). 404 for anything that is not exactly allowed."""
    found = shares.find(token)
    if not found:
        raise HTTPException(404, _("공유 링크가 없거나 만료되었습니다."))
    share_id, item = found
    if not shares.is_unlocked(share_id, item, request.cookies.get(_cookie(share_id))):
        raise HTTPException(401, "share_locked")
    try:
        base = safe_path(item["path"])
        if sub and (not item["is_dir"] or "\x00" in sub or sub.startswith("/")):
            raise HTTPException(404)
        target = safe_path(os.path.join(base, sub)) if sub else base
        if os.path.commonpath([base, target]) != base or not os.path.exists(target):
            raise HTTPException(404)
    except HTTPException as error:
        # never tell a visitor why: outside the share, protected, or simply gone all look the same
        raise HTTPException(404, _("찾을 수 없습니다.")) from error
    return share_id, item, target


@router.get("/s/{token}")
async def share_page(request: Request, token: str = TOKEN):
    found = shares.find(token)
    if not found:
        return render(request, "share.html", {"state": "gone", "share": {}}, 404)
    share_id, item = found
    locked = not shares.is_unlocked(
        share_id, item, request.cookies.get(_cookie(share_id))
    )
    if not locked:
        shares.count_view(share_id)
    return render(
        request,
        "share.html",
        {
            "state": "locked" if locked else "open",
            "share": {
                "token": token,
                "name": os.path.basename(item["path"]) or "/",
                "is_dir": item["is_dir"],
                "expires": item["expires"],
                "locked": locked,
            },
        },
    )


class Unlock(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str = Field(min_length=1, max_length=128)


@router.post("/s/{token}/unlock")
def share_unlock(body: Unlock, request: Request, token: str = TOKEN):
    found = shares.find(token)
    if not found:
        raise HTTPException(404, _("공유 링크가 없거나 만료되었습니다."))
    share_id, item = found
    wait = max(shares.locked(share_id), login_limiter.retry_after(client_key(request)))
    if wait:
        raise HTTPException(
            429,
            _("시도가 너무 많습니다. {seconds}초 후 다시 시도하세요.", seconds=wait),
            headers={"Retry-After": str(wait)},
        )
    key = shares.unlock(share_id, item, body.password)
    if not key:
        login_limiter.record_failure(client_key(request))
        audit.record("share.unlock_failed", request, id=share_id)
        raise HTTPException(403, _("비밀번호가 맞지 않습니다."))
    response = JSONResponse({"ok": True})
    response.set_cookie(
        _cookie(share_id),
        key,
        max_age=shares.UNLOCK_SECONDS,
        path=f"/s/{token}",
        httponly=True,
        samesite="strict",
        secure=request_is_https(request),
    )
    return response


@router.get("/s/{token}/list")
@file_io
def share_listing(
    request: Request,
    token: str = TOKEN,
    sub: str = "",
    page: int = 1,
    sort: str = "name",
    order: str = "asc",
):
    _id, item, target = _open(request, token, sub)
    base = safe_path(item["path"])
    if not os.path.isdir(target):
        raise HTTPException(404, _("찾을 수 없습니다."))
    items, truncated = _scan(target, show_hidden=False)
    out = []
    for entry in _sorted(items, sort, order):
        # visitors only ever see paths relative to the share, never where it lives on the server
        out.append(
            {
                "name": entry["name"],
                "sub": os.path.relpath(entry["path"], base),
                "is_dir": entry["is_dir"],
                "type": entry["type"],
                "size": entry["size"],
                "size_raw": entry["size_raw"],
                "mtime": entry["mtime"],
                "ext": entry["ext"],
            }
        )
    rel = os.path.relpath(target, base)
    return {
        **_page(out, page, 500),
        "truncated": truncated,
        "sub": "" if rel == "." else rel,
    }


@router.get("/s/{token}/file")
@file_io
def share_file(request: Request, token: str = TOKEN, sub: str = "", dl: int = 0):
    _id, _item, target = _open(request, token, sub)
    if os.path.isdir(target):
        raise HTTPException(404, _("찾을 수 없습니다."))
    return download_response(target) if dl else serve_inline(request, target)


@router.get("/s/{token}/info")
async def share_info(request: Request, token: str = TOKEN):
    _id, item, target = await run_in_threadpool(_open, request, token, "")
    return {
        "name": os.path.basename(target),
        "is_dir": item["is_dir"],
        "size_raw": 0 if item["is_dir"] else os.path.getsize(target),
        "expires": item["expires"],
    }
