"""Read-only share links.

A link is a 256-bit random token; only its SHA-256 is stored, so the list of shares on disk cannot be
turned back into working links. A share points at one file or one folder under the root, can carry a
password (stored as a PBKDF2 hash, with lock-out after repeated wrong tries) and always expires.
A visitor can see and download what is under the shared path and nothing else; the normal path guard
(root boundary, protected names, links) applies on every access.
"""

import hashlib
import hmac
import os
import secrets
import threading
import time

from app import config
from app.i18n import _
from app.paths import JsonStore
from app.services.auth_service import hash_password, verify_password_hash

_store = JsonStore("shares.json", {})
_lock = threading.RLock()
MAX_SHARES = 500
UNLOCK_SECONDS = 12 * 3600
LOCK_TRIES = 8
LOCK_SECONDS = 15 * 60
_unlocked: dict[str, tuple[str, float]] = {}  # access key → (share id, issued)
_failures: dict[str, list[float]] = {}


class ShareError(ValueError):
    pass


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _public(share_id: str, item: dict) -> dict:
    return {
        "id": share_id,
        "path": item["path"],
        "name": os.path.basename(item["path"]) or "/",
        "is_dir": item["is_dir"],
        "created": item["created"],
        "expires": item["expires"],
        "password": bool(item.get("pass_hash")),
        "views": item.get("views", 0),
        "expired": item["expires"] <= time.time(),
    }


def create(path: str, is_dir: bool, hours: int, password: str = "") -> dict:
    if not config.get("sharing_enabled"):
        raise ShareError(_("공유 기능이 꺼져 있습니다."))
    if config.get("share_require_password") and not password:
        raise ShareError(_("공유 링크에는 비밀번호가 필요합니다."))
    if password and len(password) < 6:
        raise ShareError(_("공유 비밀번호는 6자 이상이어야 합니다."))
    hours = max(1, min(int(hours), config.get("share_max_hours")))
    token = secrets.token_urlsafe(32)
    share_id = secrets.token_hex(8)
    now = time.time()
    item = {
        "token": _hash(token),
        "path": path,
        "is_dir": is_dir,
        "created": now,
        "expires": now + hours * 3600,
        "views": 0,
    }
    if password:
        item["pass_hash"] = hash_password(password, 200_000)
    with _lock:
        data = dict(_store.load())
        for key in [k for k, v in data.items() if v["expires"] < now - 7 * 86400]:
            del data[key]
        if len(data) >= MAX_SHARES:
            raise ShareError(
                _("공유 링크가 너무 많습니다. 쓰지 않는 링크를 삭제하세요.")
            )
        data[share_id] = item
        _store.save(data)
    return {**_public(share_id, item), "token": token}


def listing() -> list[dict]:
    with _lock:
        rows = [_public(k, v) for k, v in _store.load().items()]
    return sorted(rows, key=lambda r: -r["created"])


def revoke(share_id: str) -> bool:
    with _lock:
        data = dict(_store.load())
        if data.pop(share_id, None) is None:
            return False
        _store.save(data)
        for key in [k for k, v in _unlocked.items() if v[0] == share_id]:
            del _unlocked[key]
    return True


def revoke_all() -> int:
    with _lock:
        count = len(_store.load())
        _store.save({})
        _unlocked.clear()
    return count


def find(token: str) -> tuple[str, dict] | None:
    """The share for a link token, if it exists, has not expired and sharing is on."""
    if not token or len(token) > 128 or not config.get("sharing_enabled"):
        return None
    digest = _hash(token)
    now = time.time()
    with _lock:
        for share_id, item in _store.load().items():
            if hmac.compare_digest(item["token"], digest):
                return (share_id, item) if item["expires"] > now else None
    return None


def locked(share_id: str) -> int:
    now = time.time()
    with _lock:
        tries = [t for t in _failures.get(share_id, []) if now - t < LOCK_SECONDS]
        _failures[share_id] = tries
        return (
            int(LOCK_SECONDS - (now - tries[0])) + 1 if len(tries) >= LOCK_TRIES else 0
        )


def unlock(share_id: str, item: dict, password: str) -> str | None:
    """An access key for the visitor's cookie when the password is right."""
    if not verify_password_hash(password, item.get("pass_hash", "")):
        with _lock:
            _failures.setdefault(share_id, []).append(time.time())
        return None
    key = secrets.token_urlsafe(32)
    now = time.time()
    with _lock:
        for old in [k for k, v in _unlocked.items() if now - v[1] > UNLOCK_SECONDS]:
            del _unlocked[old]
        _unlocked[key] = (share_id, now)
        _failures.pop(share_id, None)
    return key


def is_unlocked(share_id: str, item: dict, key: str | None) -> bool:
    if not item.get("pass_hash"):
        return True
    with _lock:
        entry = _unlocked.get(key or "")
    return (
        bool(entry) and entry[0] == share_id and time.time() - entry[1] < UNLOCK_SECONDS
    )


def count_view(share_id: str) -> None:
    with _lock:
        data = _store.load()
        if share_id in data:
            data[share_id]["views"] = data[share_id].get("views", 0) + 1
            _store.save()
