"""Two languages: Korean is the source text in the code, English lives in `en.json`.

The language is picked per browser: the `lp_lang` cookie (set from Settings), otherwise the server default
(Settings › Display), otherwise the browser's Accept-Language. The same catalog is handed to the page as a
JSON block, so the scripts translate with the same table.
"""

import json
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

LANGS = ("ko", "en")
current_lang: ContextVar[str] = ContextVar("lp_lang", default="ko")


@lru_cache(maxsize=1)
def catalog() -> dict:
    try:
        data = json.loads(
            (Path(__file__).parent / "en.json").read_text(encoding="utf-8")
        )
    except OSError, ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def pick_lang(cookie: str | None, accept: str | None, default: str = "auto") -> str:
    if cookie in LANGS:
        return cookie
    if default in LANGS:
        return default
    for part in (accept or "").split(","):
        code = part.split(";")[0].strip().lower()[:2]
        if code in LANGS:
            return code
    return "en"


def translate(text: str, lang: str | None = None) -> str:
    if (lang or current_lang.get()) == "ko":
        return text
    return catalog().get(text, text)


def _(text: str, **values) -> str:
    out = translate(text)
    return out.format(**values) if values else out
