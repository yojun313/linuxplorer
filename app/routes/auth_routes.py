"""Sign-in, first-run setup, and everything under Settings › Sign-in & security."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from app import audit
from app.i18n import _
from app.pages import render
from app.security import client_key, login_limiter
from app.services import auth_service as auth
from app.services import passkeys
from app.services.auth_service import require_elevated, require_user, sessions

router = APIRouter()
logger = logging.getLogger("linuxplorer.auth")

BAD_LOGIN = "아이디 또는 비밀번호가 올바르지 않습니다."


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _limited(request: Request) -> None:
    retry_after = login_limiter.retry_after(client_key(request))
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail=_(
                "시도가 너무 많습니다. {seconds}초 후 다시 시도하세요.",
                seconds=retry_after,
            ),
            headers={"Retry-After": str(retry_after)},
        )


def _site(request: Request) -> tuple[str, str]:
    try:
        return passkeys.site(request.headers.get("origin"), request.headers.get("host"))
    except passkeys.PasskeyError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


def _host(request: Request) -> str:
    return (request.headers.get("host") or "").split(":")[0].strip("[]").lower()


# ── Pages ─────────────────────────────────────────────────────────────────────


@router.get("/login")
async def login_page(request: Request):
    if not auth.is_setup():
        return RedirectResponse(url="/setup", status_code=303)
    if auth.current_user(request):
        return RedirectResponse(url="/", status_code=303)
    return render(request, "login.html", {"passkey": passkeys.any_registered()})


@router.get("/setup")
async def setup_page(request: Request):
    if auth.is_setup():
        return RedirectResponse(url="/login", status_code=303)
    code = auth.setup_code()
    logger.warning("First-run setup is open. Setup code: %s", code)
    return render(request, "setup.html", {})


# ── First-run setup ───────────────────────────────────────────────────────────


class SetupBody(Strict):
    code: str = Field(min_length=1, max_length=32)
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


@router.post("/api/auth/setup")
async def setup(body: SetupBody, request: Request):
    if auth.is_setup():
        raise HTTPException(status_code=409, detail=_("이미 설정이 끝났습니다."))
    _limited(request)
    if not auth.setup_code_matches(body.code):
        login_limiter.record_failure(client_key(request))
        audit.record("setup.refused", request)
        raise HTTPException(status_code=403, detail=_("설정 코드가 맞지 않습니다."))
    try:
        auth.create_account(body.username, body.password)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    response = JSONResponse({"ok": True, "redirect": "/"})
    auth.start_session(request, response, "setup")
    audit.record("setup.done", request, user=body.username)
    return response


# ── Password sign-in (two steps when two-factor is on) ─────────────────────────


class LoginBody(Strict):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class SecondFactorBody(Strict):
    ticket: str = Field(min_length=10, max_length=128)
    code: str = Field(min_length=6, max_length=16)


@router.post("/api/auth/login")
def login(body: LoginBody, request: Request):
    if not auth.is_setup():
        raise HTTPException(status_code=409, detail="setup_required")
    _limited(request)
    client = client_key(request)
    if not auth.authenticate(body.username, body.password):
        login_limiter.record_failure(client)
        audit.record("login.failed", request, user=body.username[:64])
        # never says which of the two was wrong
        raise HTTPException(status_code=401, detail=_(BAD_LOGIN))
    if auth.totp_enabled():
        return {"step": "totp", "ticket": auth.ticket_issue()}
    login_limiter.reset(client)
    response = JSONResponse({"ok": True, "redirect": "/"})
    auth.start_session(request, response, "password")
    audit.record("login.ok", request, method="password")
    return response


@router.post("/api/auth/login/totp")
def login_second_factor(body: SecondFactorBody, request: Request):
    _limited(request)
    client = client_key(request)
    if not auth.ticket_try(body.ticket):
        raise HTTPException(
            status_code=401, detail=_("시간이 지났습니다. 처음부터 다시 로그인하세요.")
        )
    used = auth.verify_second_factor(body.code)
    if not used:
        login_limiter.record_failure(client)
        audit.record("login.failed", request, step="second-factor")
        raise HTTPException(status_code=401, detail=_("인증 코드가 맞지 않습니다."))
    auth.ticket_close(body.ticket)
    login_limiter.reset(client)
    response = JSONResponse({"ok": True, "redirect": "/"})
    auth.start_session(request, response, f"password+{used}")
    audit.record("login.ok", request, method=f"password+{used}")
    return response


@router.post("/api/auth/logout")
async def logout(request: Request):
    response = JSONResponse({"ok": True, "redirect": "/login"})
    if auth.current_user(request):
        audit.record("logout", request)
    auth.end_session(request, response)
    return response


# ── Step-up: confirm it is really you before a sensitive change ────────────────


class PasswordBody(Strict):
    password: str = Field(min_length=1, max_length=256)


@router.get("/api/auth/me")
async def me(request: Request, user: str = Depends(require_user)):
    return {
        "username": user,
        "elevated": auth.is_elevated(request),
        "totp": auth.totp_status(),
        "passkeys": len(passkeys.public_list()),
        "passkey_prompt": auth.passkey_prompt(),
    }


@router.post("/api/auth/reauth")
def reauth(body: PasswordBody, request: Request, user: str = Depends(require_user)):
    _limited(request)
    if not auth.check_password(body.password):
        login_limiter.record_failure(client_key(request))
        audit.record("reauth.failed", request)
        raise HTTPException(status_code=403, detail=_("비밀번호가 맞지 않습니다."))
    sessions.elevate(auth.current_sid(request))
    return {"ok": True}


# ── Signed-in devices ─────────────────────────────────────────────────────────


@router.get("/api/auth/sessions", dependencies=[Depends(require_user)])
async def session_list(request: Request):
    return {"sessions": sessions.active(auth.current_sid(request))}


@router.delete("/api/auth/sessions/{session_id}", dependencies=[Depends(require_user)])
async def session_revoke(
    request: Request, session_id: str = Path(pattern=r"^[0-9a-f]{20}$")
):
    mine = any(
        row["current"] and row["id"] == session_id
        for row in sessions.active(auth.current_sid(request))
    )
    if not sessions.revoke_id(session_id):
        raise HTTPException(status_code=404, detail=_("이미 로그아웃된 기기입니다."))
    audit.record("session.revoked", request, current=mine)
    return {"ok": True, "current": mine}


@router.post("/api/auth/sessions/revoke-others", dependencies=[Depends(require_user)])
async def session_revoke_others(request: Request):
    count = sessions.revoke_others(auth.current_sid(request))
    audit.record("session.revoked_others", request, count=count)
    return {"ok": True, "count": count}


# ── Password ──────────────────────────────────────────────────────────────────


class PasswordChange(Strict):
    current: str = Field(min_length=1, max_length=256)
    new: str = Field(min_length=1, max_length=256)


@router.post("/api/auth/password")
def password_change(
    body: PasswordChange, request: Request, user: str = Depends(require_user)
):
    _limited(request)
    if not auth.check_password(body.current):
        login_limiter.record_failure(client_key(request))
        audit.record("password.change_refused", request)
        raise HTTPException(status_code=400, detail=_("현재 비밀번호가 맞지 않습니다."))
    try:
        auth.change_password(body.current, body.new)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    # every other device has to sign in again with the new password
    count = sessions.revoke_others(auth.current_sid(request))
    sessions.elevate(auth.current_sid(request))
    audit.record("password.changed", request, signed_out=count)
    return {"ok": True, "signed_out": count}


# ── Two-factor authentication ─────────────────────────────────────────────────


class TotpCode(Strict):
    code: str = Field(min_length=6, max_length=16)


@router.get("/api/auth/totp", dependencies=[Depends(require_user)])
async def totp_status():
    return auth.totp_status()


@router.post("/api/auth/totp/setup")
async def totp_setup(request: Request, user: str = Depends(require_elevated)):
    try:
        return auth.totp_begin(auth.current_sid(request))
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/api/auth/totp/enable")
async def totp_enable(
    body: TotpCode, request: Request, user: str = Depends(require_elevated)
):
    try:
        codes = auth.totp_enable(auth.current_sid(request), body.code)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    count = sessions.revoke_others(auth.current_sid(request))
    audit.record("totp.enabled", request, signed_out=count)
    return {"ok": True, "recovery_codes": codes, **auth.totp_status()}


@router.post("/api/auth/totp/disable")
def totp_disable(
    body: TotpCode, request: Request, user: str = Depends(require_elevated)
):
    """Needs a recent password confirmation and a current code: a stolen session alone cannot turn it off."""
    _limited(request)
    if not auth.totp_enabled():
        raise HTTPException(
            status_code=409, detail=_("2단계 인증이 켜져 있지 않습니다.")
        )
    if not auth.verify_second_factor(body.code):
        login_limiter.record_failure(client_key(request))
        audit.record("totp.disable_refused", request)
        raise HTTPException(status_code=400, detail=_("인증 코드가 맞지 않습니다."))
    auth.totp_disable()
    audit.record("totp.disabled", request)
    return auth.totp_status()


@router.post("/api/auth/totp/recovery")
async def totp_recovery(request: Request, user: str = Depends(require_elevated)):
    try:
        codes = auth.recovery_regenerate()
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    audit.record("totp.recovery_regenerated", request)
    return {"recovery_codes": codes}


@router.post("/api/auth/totp/dismiss", dependencies=[Depends(require_user)])
async def totp_dismiss():
    auth.totp_dismiss()
    return {"ok": True}


# ── Passkeys (WebAuthn) ───────────────────────────────────────────────────────
# A passkey sign-in needs neither the password nor a two-factor code: the device checks the person
# (biometrics / PIN) before it answers. Adding one needs a recent password confirmation.


class PasskeyCredential(Strict):
    ticket: str = Field(min_length=10, max_length=128)
    credential: dict
    name: str = Field(default="", max_length=40)


class PasskeyName(Strict):
    name: str = Field(min_length=1, max_length=40)


@router.get("/api/auth/passkeys", dependencies=[Depends(require_user)])
async def passkey_list(request: Request):
    return {"passkeys": passkeys.public_list(_host(request) or None)}


@router.post("/api/auth/passkeys/options")
async def passkey_register_options(
    request: Request, user: str = Depends(require_elevated)
):
    rp_id, _origin = _site(request)
    try:
        return passkeys.register_options(rp_id, user)
    except passkeys.PasskeyError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.post("/api/auth/passkeys")
async def passkey_register(
    body: PasskeyCredential, request: Request, user: str = Depends(require_elevated)
):
    rp_id, origin = _site(request)
    try:
        saved = passkeys.register_verify(
            body.ticket, rp_id, origin, body.credential, body.name
        )
    except passkeys.PasskeyError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    audit.record("passkey.added", request, name=saved["name"])
    return saved


@router.patch("/api/auth/passkeys/{passkey_id}", dependencies=[Depends(require_user)])
async def passkey_rename(
    body: PasskeyName, passkey_id: str = Path(pattern=r"^[A-Za-z0-9_-]{16}$")
):
    try:
        passkeys.rename(passkey_id, body.name)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error.args[0])) from error
    return {"ok": True}


@router.delete("/api/auth/passkeys/{passkey_id}")
async def passkey_remove(
    request: Request,
    passkey_id: str = Path(pattern=r"^[A-Za-z0-9_-]{16}$"),
    user: str = Depends(require_user),
):
    try:
        passkeys.remove(passkey_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error.args[0])) from error
    audit.record("passkey.removed", request)
    return {"ok": True}


class PasskeyAnswer(Strict):
    ticket: str = Field(min_length=10, max_length=128)
    credential: dict


@router.post("/api/auth/passkey/login/options")
async def passkey_login_options(request: Request):
    """Public: the challenge for a passkey sign-in. It reveals nothing about which passkeys exist."""
    _limited(request)
    rp_id, _origin = _site(request)
    return passkeys.login_options(rp_id)


@router.post("/api/auth/passkey/login")
async def passkey_login(body: PasskeyAnswer, request: Request):
    _limited(request)
    if not auth.is_setup():
        raise HTTPException(status_code=409, detail="setup_required")
    client = client_key(request)
    rp_id, origin = _site(request)
    try:
        used = passkeys.login_verify(body.ticket, rp_id, origin, body.credential)
    except passkeys.PasskeyError as error:
        login_limiter.record_failure(client)
        audit.record("login.failed", request, method="passkey")
        raise HTTPException(status_code=401, detail=str(error)) from error
    login_limiter.reset(client)
    response = JSONResponse({"ok": True, "redirect": "/"})
    auth.start_session(request, response, "passkey")
    audit.record("login.ok", request, method="passkey", passkey=used)
    return response


@router.post("/api/auth/reauth/passkey/options")
async def reauth_passkey_options(request: Request, user: str = Depends(require_user)):
    rp_id, _origin = _site(request)
    return passkeys.login_options(rp_id, "reauth")


@router.post("/api/auth/reauth/passkey")
async def reauth_passkey(
    body: PasskeyAnswer, request: Request, user: str = Depends(require_user)
):
    _limited(request)
    rp_id, origin = _site(request)
    try:
        passkeys.login_verify(body.ticket, rp_id, origin, body.credential, "reauth")
    except passkeys.PasskeyError as error:
        login_limiter.record_failure(client_key(request))
        raise HTTPException(status_code=403, detail=str(error)) from error
    sessions.elevate(auth.current_sid(request))
    return {"ok": True}
