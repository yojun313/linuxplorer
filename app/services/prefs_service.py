"""Display preferences (theme, view, favorites…) kept on the server so every device shows the same layout.

A small JSON object owned by the page script; the server only bounds its size and shape.
"""

from app.paths import JsonStore

_store = JsonStore("prefs.json", {})
MAX_KEYS = 64
MAX_BYTES = 64 * 1024


def load() -> dict:
    return dict(_store.load())


def save(values: dict) -> dict:
    import json

    if len(values) > MAX_KEYS or len(json.dumps(values)) > MAX_BYTES:
        raise ValueError("too large")
    for key in values:
        if not isinstance(key, str) or len(key) > 48:
            raise ValueError("bad key")
    with _store.lock:
        data = dict(_store.load())
        data.update(values)
        data = {k: v for k, v in data.items() if v is not None}
        _store.save(data)
    return data
