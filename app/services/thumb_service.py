"""Image thumbnails, made on demand and cached in `.state/thumbs`.

A folder with thousands of photos would otherwise download every full-size image just to draw a grid.
Thumbnails are WebP, at most 512 px, keyed by path + size + mtime, so an edited image gets a new one.
Decoding runs in its own small thread pool and refuses oversized images (decompression bombs).
"""

import asyncio
import hashlib
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.paths import state_dir

THUMB_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
SIZES = (128, 256, 512)
MAX_SOURCE_BYTES = 64 * 1024 * 1024
MAX_PIXELS = 100_000_000
CACHE_MAX_BYTES = 512 * 1024 * 1024
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="explorer-thumb")
_gate: asyncio.Semaphore | None = None
_last_prune = 0.0


def _cache_dir() -> Path:
    path = state_dir() / "thumbs"
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def supported(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in THUMB_EXTENSIONS


def _make(path: str, size: int) -> str | None:
    from PIL import Image, ImageOps

    info = os.stat(path)
    if info.st_size > MAX_SOURCE_BYTES:
        return None
    key = hashlib.sha256(
        f"{path}\0{size}\0{info.st_mtime_ns}\0{info.st_size}".encode()
    ).hexdigest()
    target = _cache_dir() / f"{key}.webp"
    if target.exists():
        return str(target)
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        with Image.open(path) as image:
            if image.width * image.height > MAX_PIXELS:
                return None
            image.draft("RGB", (size * 2, size * 2))  # JPEG: decode at reduced size
            image = ImageOps.exif_transpose(image)
            image.thumbnail((size, size))
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert(
                    "RGBA" if "A" in image.getbands() or image.mode == "P" else "RGB"
                )
            tmp = target.with_suffix(f".{os.getpid()}.tmp")
            image.save(tmp, "WEBP", quality=78, method=2)
            os.replace(tmp, target)
    except Exception:  # noqa: BLE001 - an unreadable image simply has no thumbnail
        return None
    _prune()
    return str(target)


def _prune() -> None:
    """Keep the cache under its size limit: oldest thumbnails go first. At most once every ten minutes."""
    global _last_prune
    now = time.monotonic()
    if now - _last_prune < 600:
        return
    _last_prune = now
    try:
        entries = [
            (e.stat().st_atime, e.stat().st_size, e.path)
            for e in os.scandir(_cache_dir())
        ]
    except OSError:
        return
    total = sum(size for _a, size, _p in entries)
    for _atime, size, path in sorted(entries):
        if total <= CACHE_MAX_BYTES:
            break
        try:
            os.remove(path)
            total -= size
        except OSError:
            continue


async def thumbnail(path: str, size: int) -> str | None:
    global _gate
    if _gate is None:
        _gate = asyncio.Semaphore(4)
    size = min(SIZES, key=lambda s: abs(s - size))
    async with _gate:
        return await asyncio.get_running_loop().run_in_executor(
            _pool, _make, path, size
        )
