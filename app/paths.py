"""Where Linuxplorer keeps its own state, and small helpers to read and write it safely.

Everything the server remembers (account, sessions, passkeys, settings, shares, audit log) lives in one
private folder: `.state/` next to the code, or LINUXPLORER_STATE_DIR. Files are written atomically with
mode 600, and the folder itself is never reachable through the file explorer.
"""

import json
import os
import secrets
import threading
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
STATE_DIR = Path(os.getenv("LINUXPLORER_STATE_DIR") or APP_DIR / ".state")
VERSION = "1.0.0"

_write_lock = threading.Lock()


def state_dir() -> Path:
    STATE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    return STATE_DIR


def state_file(name: str) -> Path:
    return state_dir() / name


def read_json(path: Path, default):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return default
    return data if isinstance(data, type(default)) else default


def write_json(path: Path, data) -> None:
    """Atomic replace, readable only by the owner."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    with _write_lock:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False)
            os.replace(tmp, path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise


class JsonStore:
    """A JSON file cached in memory and re-read when another process changes it."""

    def __init__(self, name: str, default):
        self.name = name
        self.default = default
        self.lock = threading.RLock()
        self._stamp = None
        self._data = None
        self._checked = 0.0

    @property
    def path(self) -> Path:
        return STATE_DIR / self.name

    def load(self):
        with self.lock:
            # Hot paths call this per directory entry: look at the file at most twice a second.
            # Writes from this process go through save(), which refreshes the cache immediately.
            now = time.monotonic()
            if self._data is not None and now - self._checked < 0.5:
                return self._data
            self._checked = now
            try:
                stat = self.path.stat()
                stamp = (stat.st_mtime_ns, stat.st_size)
            except OSError:
                stamp = None
            if self._data is None or stamp != self._stamp:
                fresh = type(self.default)()
                self._data = read_json(self.path, fresh) if stamp is not None else fresh
                self._stamp = stamp
            return self._data

    def save(self, data=None) -> None:
        with self.lock:
            if data is not None:
                self._data = data
            write_json(self.path, self._data)
            try:
                stat = self.path.stat()
                self._stamp = (stat.st_mtime_ns, stat.st_size)
            except OSError:
                self._stamp = None
