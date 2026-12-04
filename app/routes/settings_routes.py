"""Settings: server configuration, display preferences, the audit log and server status."""

import asyncio
import os
import platform
import shutil
import sys
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from app import audit, config
from app.i18n import LANGS, _
from app.paths import APP_DIR, VERSION
from app.security import LANG_COOKIE, host_allowed, request_is_https
from app.services import auth_service as auth
from app.services import passkeys, prefs_service, share_service
from app.services.auth_service import require_elevated, require_user
from app.services.settings_service import get_root, validate_root

router = APIRouter(prefix="/api")
STARTED = time.time()


class Values(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict


@router.get("/settings", dependencies=[Depends(require_user)])
async def read_settings():
    return {"values": config.all_values(), "schema": config.describe()}


@router.put("/settings")
def update_settings(body: Values, request: Request, user: str = Depends(require_user)):
    values = dict(body.values)
    if not values:
        return {"ok": True, "changed": []}
    try:
        for key in values:
            config.validate(key, values[key])
    except config.SettingError as error:
        raise HTTPException(400, error.localized()) from error
    if any(config.SETTINGS[key].elevated for key in values) and not auth.is_elevated(
        request
    ):
        raise HTTPException(403, "reauth_required")
    if "root_dir" in values:
        values["root_dir"] = validate_root(values["root_dir"])
    hosts = values.get("allowed_hosts")
    if hosts and not host_allowed(
        request.headers.get("host") or "", config.validate("allowed_hosts", hosts)
    ):
        # do not let the admin lock this very browser out
        raise HTTPException(
            400,
            _(
                "지금 접속 중인 주소({host})가 허용 목록에 없습니다. 목록에 추가하세요.",
                host=request.headers.get("host") or "",
            ),
        )
    if values.get("https_only") is True and not request_is_https(request):
        raise HTTPException(
            400, _("HTTPS로 접속한 상태에서만 켤 수 있습니다. (지금은 HTTP 접속)")
        )
    changed = config.update(values)
    for key, (old, new) in changed.items():
        audit.record("settings.changed", request, key=key, old=old, new=new)
    response = JSONResponse(
        {
            "ok": True,
            "changed": list(changed),
            "restart": any(config.SETTINGS[key].restart for key in changed),
            "values": config.all_values(),
        }
    )
    if "https_only" in changed:
        # the session cookie name depends on it: issue a fresh session under the new name
        auth.sessions.revoke(auth.current_sid(request))
        auth.start_session(request, response, "settings")
    return response


class Prefs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict


@router.put("/prefs", dependencies=[Depends(require_user)])
async def save_prefs(body: Prefs):
    try:
        return {"prefs": prefs_service.save(body.values)}
    except ValueError as error:
        raise HTTPException(400, _("저장할 수 없는 값입니다.")) from error


class Lang(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lang: str


@router.post("/lang")
async def set_language(body: Lang, request: Request):
    """Public (works on the sign-in page too): only stores a display language in a cookie."""
    if body.lang not in LANGS:
        raise HTTPException(400, _("지원하지 않는 언어입니다."))
    response = JSONResponse({"ok": True})
    response.set_cookie(
        LANG_COOKIE,
        body.lang,
        max_age=365 * 86400,
        path="/",
        samesite="lax",
        secure=request_is_https(request),
    )
    return response


@router.get("/audit", dependencies=[Depends(require_user)])
async def audit_log(limit: int = 200):
    return {"events": audit.recent(max(1, min(limit, 500)))}


def _checks(https: bool) -> list[dict]:
    """A short security review of this install, shown in Settings."""
    env_file = Path(os.getenv("LINUXPLORER_ENV_FILE") or APP_DIR / ".env")
    legacy_password = False
    try:
        legacy_password = any(
            line.strip().startswith(("ADMIN_PASSWORD=", "ADMIN_PASS="))
            and line.strip().split("=", 1)[1].strip()
            for line in env_file.read_text(encoding="utf-8").splitlines()
        )
    except OSError:
        pass
    totp = auth.totp_enabled()
    keys = passkeys.any_registered()
    public = config.get("host") in {"0.0.0.0", "::"}
    checks = [{"id": "second_factor", "ok": totp or keys}]
    if https:
        checks.append({"id": "https", "ok": True})
        checks.append({"id": "https_only", "ok": config.get("https_only")})
        checks.append({"id": "allowed_hosts", "ok": bool(config.get("allowed_hosts"))})
    else:
        # plain HTTP is fine only while nothing but this machine can reach the server
        checks.append({"id": "local_http", "ok": not public})
    checks.append({"id": "legacy_env", "ok": not legacy_password})
    if totp:
        checks.append(
            {"id": "recovery", "ok": auth.totp_status()["recovery_left"] >= 3}
        )
    return checks


@router.get("/status")
def status(request: Request, https: bool = False, user: str = Depends(require_user)):
    # `https` is what the page itself sees (location.protocol): only used for the advice shown
    https = https or request_is_https(request)
    usage = shutil.disk_usage(get_root())
    return {
        "version": VERSION,
        "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.release()}",
        "hostname": platform.node(),
        "uptime": int(time.time() - STARTED),
        "root": get_root(),
        "disk": {"total": usage.total, "used": usage.used, "free": usage.free},
        "running": {
            "host": os.getenv("LINUXPLORER_BOUND_HOST", ""),
            "port": os.getenv("LINUXPLORER_BOUND_PORT", ""),
        },
        "shares": len(share_service.active()),
        "checks": _checks(https),
        "https": https,
        "request_host": request.headers.get("host") or "",
    }


# ── Self update ───────────────────────────────────────────────────────────────


@router.get("/update", dependencies=[Depends(require_user)])
async def update_status():
    from app.services import self_update

    return await asyncio.to_thread(self_update.status)


@router.post("/update/check")
async def update_check(request: Request, user: str = Depends(require_elevated)):
    """Check for a new version now and move to it (the server restarts itself afterwards)."""
    from app.services import self_update

    audit.record("server.update", request)
    try:
        return await asyncio.to_thread(self_update.check_now)
    except self_update.UpdateError as error:
        raise HTTPException(409, str(error)) from error


@router.post("/restart")
async def restart(request: Request, user: str = Depends(require_elevated)):
    """Restart the server process in place (same PID), so a new bind address or port takes effect.
    Works the same under the launcher, systemd and PM2."""
    audit.record("server.restart", request)
    auth.sessions.flush()

    async def later():
        await asyncio.sleep(0.6)
        os.execv(sys.executable, [sys.executable, str(APP_DIR / "run.py")])

    request.app.state.restart_task = asyncio.create_task(later())
    return {"ok": True, "port": config.get("port")}
