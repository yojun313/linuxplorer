"""Share links: let one file or folder be downloaded without signing in for a set time.

Security
- The link token is a 256-bit random value and the server stores only its SHA-256 hash
  (`.state/shares.json`, 0600). A leaked store cannot be turned into links, and the link is shown
  only once, at creation.
- One link serves exactly one fixed path. The receiver cannot choose a path or a name.
- A file is re-checked on every download: still inside the root, not protected, not replaced by a
  link (O_NOFOLLOW + the really opened path is re-checked through /proc).
- A folder is packed into a zip with its contents at the moment of sharing. Links inside the folder
  are included only when they point inside that folder; protected names, `.env`, private keys and
  `.git` are left out. The server never compresses on a receiver's request.
- The root folder itself, protected locations and secret files cannot be shared.
- Expired, used-up and revoked links answer exactly like links that never existed.
- Optionally an access code is created too: a code delivered separately from the link is needed to
  download, and before the code is entered not even the file name or size is shown
  (app/services/access_code.py).
"""

import asyncio
import hashlib
import logging
import os
import re
import secrets
import shutil
import stat as statmod
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from fastapi import HTTPException

from app import config
from app.i18n import _
from app.paths import read_json, state_dir, write_json
from app.services import access_code
from app.services.settings_service import TRASH_DIRNAME, _blocked, get_root, safe_path

logger = logging.getLogger("linuxplorer.share")

MINUTES_MIN = 1
MINUTES_MAX = 7 * 24 * 60
MINUTES_DEFAULT = 15
MAX_ACTIVE = 30  # links alive at the same time
TOKEN = re.compile(r"^[A-Za-z0-9_-]{43}$")  # secrets.token_urlsafe(32)
ZIP_MAX_FILES = 200_000
ZIP_CHUNK = 1024 * 1024
SECRET_NAME = re.compile(
    r"^(\.env(\..+)?|id_(rsa|dsa|ecdsa|ed25519)(_sk)?|.+\.(pem|key|p12|pfx|jks|keystore|ppk|kdbx)"
    r"|\.git|\.git-credentials|\.netrc|\.npmrc|\.pypirc|\.pgpass)$",
    re.IGNORECASE,
)
_FIELDS = (
    "id",
    "path",
    "kind",
    "name",
    "size",
    "created",
    "expires",
    "max_downloads",
    "downloads",
)

_lock = threading.Lock()


class ShareError(ValueError):
    pass


def _path() -> Path:
    return state_dir() / "shares.json"


def cache_dir() -> Path:
    return state_dir() / "share-cache"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _load() -> dict[str, dict]:
    data = read_json(_path(), {})
    # entries written by an older version (another shape) are dropped
    return {
        key: share
        for key, share in data.items()
        if isinstance(share, dict) and all(field in share for field in _FIELDS)
    }


def _save(shares: dict[str, dict]) -> None:
    write_json(_path(), shares)


def _archive(share: dict) -> Path | None:
    name = share.get("archive")
    return cache_dir() / name if name else None


def _alive(share: dict, now: float) -> bool:
    limit = share.get("max_downloads") or 0
    return now < share["expires"] and not (limit and share["downloads"] >= limit)


def _drop(share: dict) -> None:
    archive = _archive(share)
    if archive:
        archive.unlink(missing_ok=True)


def cleanup() -> None:
    """Removes expired links with their packed zips, and orphaned zips."""
    now = time.time()
    with _lock:
        shares = _load()
        dead = [h for h, s in shares.items() if not _alive(s, now)]
        for key in dead:
            _drop(shares.pop(key))
        if dead:
            _save(shares)
        keep = {s.get("archive") for s in shares.values()}
    folder = cache_dir()
    if folder.is_dir():
        for item in folder.iterdir():
            # a file still being packed (.part) is removed only if it is still there after an hour
            if item.name in keep:
                continue
            try:
                if item.suffix != ".part" or now - item.stat().st_mtime > 3600:
                    item.unlink()
            except OSError:
                pass


async def cleanup_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(cleanup)
        except Exception:
            logger.exception("share link cleanup failed")
        await asyncio.sleep(60)


def _within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def check_target(path: str) -> tuple[Path, str]:
    """Checks that the path may be shared and returns (real path, 'file' | 'dir')."""
    if not config.get("sharing_enabled"):
        raise ShareError(_("공유 기능이 꺼져 있습니다."))
    try:
        real = Path(safe_path(path))
    except HTTPException as error:
        raise ShareError(str(error.detail)) from error
    if real.is_dir():
        kind = "dir"
    elif real.is_file():
        kind = "file"
    else:
        raise ShareError(_("파일이나 폴더만 공유할 수 있습니다."))
    if str(real) == os.path.realpath(get_root()):
        raise ShareError(_("탐색기 맨 위 폴더(루트 전체)는 공유할 수 없습니다."))
    if kind == "file" and SECRET_NAME.match(real.name):
        raise ShareError(_(".env · 개인 키 같은 비밀 파일은 공유할 수 없습니다."))
    return real, kind


def open_confined(file: Path, root: Path):
    """Opens only regular files inside root. Blocks following a link out of root, and also a path
    component being swapped for a link between the check and the open (re-checked against the really
    opened path in /proc). Returns (file object, stat)."""
    target = file.resolve(strict=True)
    if not _within(target, root):
        raise PermissionError("outside the shared range")
    fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        st = os.fstat(fd)
        opened = Path(os.readlink(f"/proc/self/fd/{fd}"))
        if not statmod.S_ISREG(st.st_mode) or not _within(opened, root):
            raise PermissionError("outside the shared range")
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, "rb"), st


def _git_files(directory: Path) -> list[Path] | None:
    """Inside a git repository: the files without .gitignore matches (tracked + new). None otherwise."""
    git = shutil.which("git")
    if not git:
        return None
    # hooks and helpers a repository could configure are switched off: this only lists names
    base = [
        git,
        "-c",
        "core.fsmonitor=false",
        "-c",
        "core.hooksPath=/dev/null",
        "-C",
        str(directory),
    ]
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}
    try:
        result = subprocess.run(
            [*base, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            capture_output=True,
            timeout=30,
            env=env,
        )
    except OSError, subprocess.SubprocessError:
        return None
    if result.returncode != 0:
        return None
    return [
        directory / name
        for name in result.stdout.decode(errors="replace").split("\0")
        if name
    ]


def _zip_write(
    archive: zipfile.ZipFile, file: Path, name: str, on_bytes, jail: Path
) -> None:
    """Adds one file by reading it in small pieces (so progress rises smoothly for large files too)."""
    source, st = open_confined(file, jail)
    with source:
        stamp = time.localtime(st.st_mtime)[:6]
        info = zipfile.ZipInfo(name, max(stamp, (1980, 1, 1, 0, 0, 0)))
        info.external_attr = (st.st_mode & 0xFFFF) << 16
        info.file_size = st.st_size
        info.compress_type = zipfile.ZIP_DEFLATED
        info._compresslevel = 6
        with archive.open(
            info, "w", force_zip64=info.file_size >= zipfile.ZIP64_LIMIT
        ) as target:
            while chunk := source.read(ZIP_CHUNK):
                target.write(chunk)
                on_bytes(len(chunk))


def zip_for_share(directory: Path, skip_ignored: bool, progress) -> tuple[Path, int]:
    """Packs a folder into a zip for sharing and keeps it in the cache. (zip path, size)

    progress(state): stage ("scan" · "zip"), files · files_total · done_bytes · total_bytes.
    A True return value stops the job (cancel).
    """
    max_bytes = config.get("share_zip_max_mb") * 1024 * 1024

    def skip(name: str) -> bool:
        return bool(SECRET_NAME.match(name)) or name == TRASH_DIRNAME

    files = _git_files(directory) if skip_ignored else None
    if files is not None:
        files = [f for f in files if not any(map(skip, f.relative_to(directory).parts))]
    else:
        files = []
        for current, dirs, names in os.walk(directory, followlinks=False):
            dirs[:] = sorted(
                d for d in dirs if not skip(d) and not _blocked(f"{current}/{d}")
            )
            for name in sorted(names):
                if skip(name):
                    continue
                files.append(Path(current) / name)
                if len(files) > ZIP_MAX_FILES:
                    raise ShareError(
                        _(
                            "파일이 너무 많습니다 (최대 {count}개).",
                            count=f"{ZIP_MAX_FILES:,}",
                        )
                    )
            if progress({"stage": "scan", "files": len(files)}):
                raise ShareError(_("압축을 취소했습니다."))
    total = 0
    chosen = []
    for file in files:
        if _blocked(file):  # protected names and the names blocked in Settings
            continue
        try:
            st = file.lstat()
            if statmod.S_ISLNK(st.st_mode):
                target = file.resolve()
                if (
                    not target.is_file()
                    or not _within(target, directory)
                    or _blocked(target)
                ):
                    continue
                st = file.stat()
            elif not statmod.S_ISREG(st.st_mode):
                continue
        except OSError:
            continue
        total += st.st_size
        if total > max_bytes:
            raise ShareError(
                _(
                    "폴더가 너무 큽니다 (최대 {size}). .gitignore 제외 옵션이나 하위 폴더로 공유해 보세요.",
                    size=f"{max_bytes / 1024**3:.1f} GB",
                )
            )
        chosen.append((file, st.st_size))
    state = {
        "stage": "zip",
        "files": 0,
        "files_total": len(chosen),
        "done_bytes": 0,
        "total_bytes": total,
    }
    progress(dict(state))
    last = [0.0]

    def on_bytes(count: int) -> None:
        state["done_bytes"] += count
        now = time.monotonic()
        if now - last[0] >= 0.2:
            last[0] = now
            if progress(dict(state)):
                raise ShareError(_("압축을 취소했습니다."))

    folder = cache_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if shutil.disk_usage(folder).free < total + 256 * 1024 * 1024:
        raise ShareError(_("서버에 묶어 둘 공간이 부족합니다."))
    fd, temp = tempfile.mkstemp(dir=folder, suffix=".part")
    os.close(fd)
    target = folder / f"{secrets.token_hex(16)}.zip"
    base = directory.name or "root"
    try:
        with zipfile.ZipFile(
            temp,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=6,
            allowZip64=True,
        ) as archive:
            for file, size in chosen:
                before = state["done_bytes"]
                try:
                    _zip_write(
                        archive,
                        file,
                        f"{base}/{file.relative_to(directory).as_posix()}",
                        on_bytes,
                        directory,
                    )
                except OSError, ValueError:
                    pass
                # files that changed while reading, or could not be read, still count as planned progress
                state["done_bytes"] = before + size
                state["files"] += 1
            progress(dict(state))
        os.chmod(temp, 0o600)
        os.replace(temp, target)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        target.unlink(missing_ok=True)
        raise
    return target, target.stat().st_size


def create(
    real: Path,
    kind: str,
    minutes: int,
    max_downloads: int,
    archive: Path | None = None,
    size: int | None = None,
    require_code: bool = False,
) -> tuple[str, str | None, dict]:
    """Creates a link. (token, access code or None, public info): token and code are only known here."""
    minutes = max(
        MINUTES_MIN, min(MINUTES_MAX, config.get("share_max_minutes"), int(minutes))
    )
    require_code = require_code or config.get("share_require_code")
    now = time.time()
    token = secrets.token_urlsafe(32)
    code, stored = access_code.make() if require_code else (None, {})
    share = {
        "id": secrets.token_hex(8),
        "path": str(real),
        "kind": kind,
        "name": f"{real.name}.zip" if kind == "dir" else real.name,
        "size": size if size is not None else real.stat().st_size,
        "created": now,
        "expires": now + minutes * 60,
        "max_downloads": max(0, int(max_downloads)),
        "downloads": 0,
        "archive": archive.name if archive else None,
        **stored,
    }
    try:
        with _lock:
            shares = _load()
            alive = {h: s for h, s in shares.items() if _alive(s, now)}
            for key in shares.keys() - alive.keys():
                _drop(shares[key])
            if len(alive) >= MAX_ACTIVE:
                raise ShareError(
                    _(
                        "공유 링크가 너무 많습니다 (최대 {count}개). 안 쓰는 링크를 끊어 주세요.",
                        count=MAX_ACTIVE,
                    )
                )
            alive[_hash(token)] = share
            _save(alive)
    except BaseException:
        if archive:
            archive.unlink(missing_ok=True)
        raise
    return token, code, public(share)


def public(share: dict) -> dict:
    return {
        "has_code": bool(share.get("code_hash")),
        **{key: share[key] for key in _FIELDS},
    }


def active() -> list[dict]:
    now = time.time()
    with _lock:
        shares = _load()
    items = [public(s) for s in shares.values() if _alive(s, now)]
    return sorted(items, key=lambda s: s["created"], reverse=True)


def revoke(share_id: str) -> dict | None:
    with _lock:
        shares = _load()
        for key, share in list(shares.items()):
            if share.get("id") == share_id:
                _drop(shares.pop(key))
                _save(shares)
                access_code.forget(share_id)
                return share
    return None


def revoke_all() -> int:
    with _lock:
        shares = _load()
        for share in shares.values():
            _drop(share)
            access_code.forget(share["id"])
        _save({})
    return len(shares)


def find(token: str) -> dict | None:
    """Info of a live link (None when the token is malformed, unknown or expired, or sharing is off)."""
    if not isinstance(token, str) or not TOKEN.match(token):
        return None
    if not config.get("sharing_enabled"):
        return None
    with _lock:
        share = _load().get(_hash(token))
    return share if share and _alive(share, time.time()) else None


def claim(token: str) -> dict | None:
    """Counts one download (inside the lock so the download limit is never exceeded)."""
    if not isinstance(token, str) or not TOKEN.match(token):
        return None
    key = _hash(token)
    with _lock:
        shares = _load()
        share = shares.get(key)
        if not share or not _alive(share, time.time()):
            return None
        share["downloads"] += 1
        _save(shares)
    return dict(share)


def open_shared(share: dict):
    """Opens the file to serve. (file object, size). FileNotFoundError when the path changed or left the range."""
    try:
        if share["kind"] == "dir":
            archive = _archive(share)
            if archive is None:
                raise FileNotFoundError
            source, st = open_confined(archive, cache_dir().resolve())
        else:
            real = Path(share["path"])
            # still inside the root and not protected, and the same place as when shared
            if safe_path(str(real)) != str(real) or SECRET_NAME.match(real.name):
                raise FileNotFoundError
            source, st = open_confined(real, real)
    except (OSError, HTTPException) as error:
        logger.warning("cannot open shared file · %s · %s", share.get("id"), error)
        raise FileNotFoundError from error
    return source, st.st_size
