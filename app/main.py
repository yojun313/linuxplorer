"""Linuxplorer: a self-hosted web file explorer.

One FastAPI process, no database, no external CDN. All state lives in the private `.state/` folder and
every setting is changed in the browser.
"""

import asyncio
import logging
from contextlib import asynccontextmanager

try:  # an older install kept its settings in .env: read once for the one-time import
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.i18n import translate
from app.paths import APP_DIR, VERSION
from app.security import SecurityMiddleware
from app.services import auth_service

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
logger = logging.getLogger("linuxplorer")
auth_service.ensure_state()

from app.routes import auth_routes, explorer_routes, settings_routes, share_routes
from app.services import self_update, share_service
from app.services.settings_service import configured_root, root_context


async def _housekeeping():
    """Hourly: empty old trash, write pending session timestamps."""
    while True:
        await asyncio.sleep(3600)
        try:
            token = root_context.set(configured_root())
            try:
                await run_in_threadpool(explorer_routes.purge_trash)
            finally:
                root_context.reset(token)
            auth_service.sessions.flush()
        except Exception:
            logger.exception("housekeeping failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(_housekeeping())
    share_task = asyncio.create_task(share_service.cleanup_loop())
    # Linuxplorer's own updates (only when turned on in Settings or at setup)
    update_task = asyncio.create_task(self_update.loop())
    code = auth_service.setup_code()
    if code:
        logger.warning(
            "No account yet. Open /setup in your browser and enter this setup code: %s",
            code,
        )
    yield
    task.cancel()
    share_task.cancel()
    update_task.cancel()
    auth_service.sessions.flush()


app = FastAPI(
    title="Linuxplorer",
    version=VERSION,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    debug=False,
    lifespan=lifespan,
)
app.add_middleware(SecurityMiddleware)
app.mount(
    "/static", StaticFiles(directory=str(APP_DIR / "app" / "static")), name="static"
)
app.include_router(auth_routes.router)
app.include_router(settings_routes.router)
app.include_router(share_routes.router)
app.include_router(explorer_routes.router, prefix="/explorer")


def _lang(request: Request) -> str:
    return getattr(request.state, "lang", "ko")


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    detail = exc.detail
    if isinstance(detail, str):
        detail = translate(detail, _lang(request))
    return JSONResponse(
        {"detail": detail},
        status_code=exc.status_code,
        headers=getattr(exc, "headers", None),
    )


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # no echo of the rejected input, no internal field paths
    return JSONResponse(
        {"detail": translate("요청 형식이 올바르지 않습니다.", _lang(request))},
        status_code=422,
    )


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        {"detail": translate("서버 오류가 발생했습니다.", _lang(request))},
        status_code=500,
    )


@app.get("/")
async def root():
    return RedirectResponse(url="/explorer/view", status_code=303)


@app.get("/healthz")
async def health():
    return {"ok": True}
