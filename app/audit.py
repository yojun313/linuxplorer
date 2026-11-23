"""Security audit log: who signed in, what was changed, from where.

One JSON object per line in `.state/audit.log` (mode 600). The file is rotated at 1 MB and one older
file is kept. Secrets are never written here: no passwords, codes, tokens or share links.
"""

import json
import logging
import os
import threading
import time

from app.paths import state_dir

logger = logging.getLogger("linuxplorer.audit")
MAX_BYTES = 1024 * 1024
_lock = threading.Lock()


def _path():
    return state_dir() / "audit.log"


def record(event: str, request=None, **details) -> None:
    entry = {"at": round(time.time(), 3), "event": event}
    if request is not None:
        entry["ip"] = request.client.host if request.client else ""
        entry["ua"] = (request.headers.get("user-agent") or "")[:160]
    entry.update(
        {
            k: (v if isinstance(v, (int, float, bool)) else str(v)[:300])
            for k, v in details.items()
        }
    )
    line = json.dumps(entry, ensure_ascii=False)
    logger.info("%s", line)
    try:
        with _lock:
            path = _path()
            try:
                if path.stat().st_size > MAX_BYTES:
                    os.replace(path, path.with_name("audit.log.1"))
            except OSError:
                pass
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
    except OSError:
        logger.exception("audit log could not be written")


def recent(limit: int = 200) -> list[dict]:
    """Newest first."""
    lines: list[str] = []
    for name in ("audit.log.1", "audit.log"):
        try:
            lines += (state_dir() / name).read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
    out = []
    for line in reversed(lines[-limit:]):
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out
