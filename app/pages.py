"""Rendering of the few HTML pages (app shell, sign-in, setup, shared link).

Pages carry no inline script. What a script needs from the server (CSRF token, language catalog, initial
data) is put into `<meta>` tags and JSON data blocks, which the Content-Security-Policy allows.
"""

import hashlib
import json
from functools import lru_cache

from fastapi import Request
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from app.i18n import catalog, translate
from app.paths import APP_DIR, VERSION

templates = Jinja2Templates(directory=str(APP_DIR / "app" / "templates"))
STATIC_DIR = APP_DIR / "app" / "static"


@lru_cache(maxsize=256)
def _digest(name: str, stamp: int) -> str:
    return hashlib.sha256((STATIC_DIR / name).read_bytes()).hexdigest()[:12]


def asset(name: str) -> str:
    """/static/<name>?v=<content hash>: cached for a year, replaced the moment the file changes."""
    try:
        stamp = (STATIC_DIR / name).stat().st_mtime_ns
        return f"/static/{name}?v={_digest(name, stamp)}"
    except OSError:
        return f"/static/{name}"


def icon(name: str, cls: str = "") -> Markup:
    return Markup(
        f'<svg class="ic {cls}" aria-hidden="true"><use href="{asset("icons.svg")}#{name}"/></svg>'
    )


def json_block(data) -> Markup:
    """JSON that is safe inside <script type="application/json">."""
    text = json.dumps(data, ensure_ascii=False)
    return Markup(
        text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    )


def render(
    request: Request, name: str, context: dict, status_code: int = 200, headers=None
):
    lang = getattr(request.state, "lang", "ko")
    return templates.TemplateResponse(
        request=request,
        name=name,
        context={
            "t": lambda text: translate(text, lang),
            "lang": lang,
            "csrf_token": request.state.csrf_token,
            "asset": asset,
            "icon": icon,
            "version": VERSION,
            "i18n": json_block(catalog() if lang != "ko" else {}),
            "json_block": json_block,
            **context,
        },
        status_code=status_code,
        headers=headers,
    )
