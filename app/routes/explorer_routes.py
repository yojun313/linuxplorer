import json
import mimetypes
import os
import re
import shutil
import tempfile
import threading
import time
import uuid

import aiofiles
from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile
from fastapi import File as FastAPIFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask
from starlette.responses import RedirectResponse

from app import config
from app.i18n import _
from app.pages import render
from app.paths import VERSION
from app.security import FILE_CSP, PDF_CSP
from app.services import auth_service as auth
from app.services import prefs_service as prefs
from app.services import thumb_service
from app.services.file_service import FileService
from app.services.io_service import (
    STREAM_POOL,
    UPLOAD_POOL,
    file_io,
    search_io,
    stream_slots,
    upload_slots,
)
from app.services.job_service import run_file_job
from app.services.settings_service import (
    TRASH_DIRNAME,
    get_root,
    require_writable,
    safe_path,
    visible_path,
)


class RenameBody(BaseModel):
    path: str
    new_name: str


class MoveBody(BaseModel):
    src: str
    dst_dir: str


class CopyBody(BaseModel):
    src: str
    dst_dir: str


class MkdirBody(BaseModel):
    parent: str
    name: str


class DeleteBody(BaseModel):
    path: str
    permanent: bool = False


class CompressBody(BaseModel):
    paths: list[str]
    output_name: str  # 확장자 없이, .zip 자동
    output_dir: str


class DuplicateBody(BaseModel):
    path: str


class TrashRestoreBody(BaseModel):
    id: str


router = APIRouter()


def _trash_root():
    return safe_path(os.path.join(get_root(), TRASH_DIRNAME), allow_trash=True)


_trash_meta_lock = threading.Lock()


def _trash_dir() -> str:
    os.makedirs(_trash_root(), exist_ok=True)
    return _trash_root()


def _trash_meta_path() -> str:
    return os.path.join(_trash_dir(), ".meta.json")


def _load_trash_meta() -> dict:
    try:
        with open(_trash_meta_path(), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError, json.JSONDecodeError:
        return {}


def _save_trash_meta(meta: dict) -> None:
    with open(_trash_meta_path(), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)


def _next_available_name(path: str, label: str | None = None) -> str:
    """'name (copy)', 'name (copy 2)'… : the first name that is not taken yet."""
    if not os.path.exists(path):
        return path
    label = label or _("사본")
    parent = os.path.dirname(path)
    stem, ext = os.path.splitext(os.path.basename(path))
    n = 1
    while True:
        candidate_name = f"{stem} ({label})" if n == 1 else f"{stem} ({label} {n})"
        candidate = os.path.join(parent, candidate_name + ext)
        if not os.path.exists(candidate):
            return candidate
        n += 1


EXT_MAP = {
    "image": (
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".svg",
        ".bmp",
        ".ico",
        ".tiff",
    ),
    "video": (".mp4", ".webm", ".ogg", ".mov", ".avi", ".mkv"),
    "audio": (".mp3", ".wav", ".ogg", ".flac", ".aac", ".m4a"),
    "document": (".pdf",),
    "text": (
        ".txt",
        ".json",
        ".jsonl",
        ".ndjson",
        ".jsonc",
        ".csv",
        ".tsv",
        ".md",
        ".markdown",
        ".rst",
        ".adoc",
        ".py",
        ".pyi",
        ".sh",
        ".bash",
        ".zsh",
        ".fish",
        ".js",
        ".mjs",
        ".cjs",
        ".html",
        ".htm",
        ".css",
        ".scss",
        ".sass",
        ".less",
        ".yaml",
        ".yml",
        ".toml",
        ".xml",
        ".log",
        ".cfg",
        ".ini",
        ".conf",
        ".properties",
        ".cpp",
        ".cc",
        ".c",
        ".h",
        ".hpp",
        ".java",
        ".rs",
        ".go",
        ".mod",
        ".sum",
        ".ts",
        ".tsx",
        ".jsx",
        ".vue",
        ".svelte",
        ".sql",
        ".r",
        ".rb",
        ".php",
        ".swift",
        ".kt",
        ".scala",
        ".lua",
        ".dart",
        ".pl",
        ".pm",
        ".ex",
        ".exs",
        ".erl",
        ".hs",
        ".clj",
        ".cljs",
        ".groovy",
        ".gradle",
        ".vim",
        ".el",
        ".bat",
        ".ps1",
        ".psm1",
        ".env",
        ".gitignore",
        ".gitattributes",
        ".dockerignore",
        ".dockerfile",
        ".editorconfig",
        ".diff",
        ".patch",
        ".graphql",
        ".gql",
        ".proto",
        ".tf",
        ".tfvars",
        ".lock",
        ".srt",
        ".vtt",
    ),
    "archive": (".zip", ".tar", ".gz", ".bz2", ".7z", ".rar", ".xz"),
    "spreadsheet": (".xlsx", ".xls", ".csv"),
    "presentation": (".pptx", ".ppt"),
    "word": (".docx", ".doc"),
}

# 확장자가 없거나 특이한(예: Dockerfile, Makefile) 잘 알려진 텍스트 파일명
KNOWN_TEXT_FILENAMES = {
    "dockerfile",
    "makefile",
    "license",
    "license.txt",
    "readme",
    "changelog",
    "authors",
    "contributing",
    "gemfile",
    "gemfile.lock",
    "rakefile",
    "procfile",
    "vagrantfile",
    "cmakelists.txt",
    ".gitignore",
    ".gitattributes",
    ".dockerignore",
    ".npmignore",
    ".editorconfig",
    ".env",
    ".bashrc",
    ".zshrc",
    ".vimrc",
    ".npmrc",
    ".prettierrc",
    ".eslintrc",
    ".babelrc",
    ".flake8",
    ".pylintrc",
}

# ── 비디오/오디오 MIME 타입 명시적 매핑 ──
# mimetypes.guess_type()은 서버 OS의 /etc/mime.types에 의존하기 때문에
# .mkv, .avi 같은 확장자는 None을 반환하는 경우가 많다 (→ 브라우저가 재생 대신
# application/octet-stream으로 받아 다운로드를 시도하거나 아무 반응이 없음).
# 그래서 흔한 확장자는 직접 매핑해서 확실하게 지정한다.
VIDEO_MIME_MAP = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".webm": "video/webm",
    ".ogg": "video/ogg",
    ".ogv": "video/ogg",
    ".mov": "video/quicktime",
    ".avi": "video/x-msvideo",
    ".mkv": "video/x-matroska",
    ".wmv": "video/x-ms-wmv",
    ".flv": "video/x-flv",
    ".3gp": "video/3gpp",
}
AUDIO_MIME_MAP = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
}


def guess_media_type(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in VIDEO_MIME_MAP:
        return VIDEO_MIME_MAP[ext]
    if ext in AUDIO_MIME_MAP:
        return AUDIO_MIME_MAP[ext]
    mime, _ = mimetypes.guess_type(path)
    if mime:
        return mime
    if ext in EXT_MAP.get("text", ()):
        return "text/plain"
    return "application/octet-stream"


require_auth = auth.require_user


# ── 유틸 ──


def classify_file(ext: str, name: str = "") -> str:
    ext = ext.lower()
    for file_type, extensions in EXT_MAP.items():
        if ext in extensions:
            return file_type
    if name.lower() in KNOWN_TEXT_FILENAMES:
        return "text"
    return "other"


def _looks_like_text(path: str, sample_size: int = 8192) -> bool:
    """확장자로 분류되지 않은 파일이 실제로는 텍스트인지 내용을 살짝 엿봐서 판단한다
    (미리보기를 최대한 많은 형식에서 지원하기 위함). 파일 전체가 아니라 앞부분만 읽는다."""
    try:
        with open(path, "rb") as f:
            chunk = f.read(sample_size)
    except OSError:
        return False
    if not chunk:
        return True
    if b"\x00" in chunk:
        return False
    control_bytes = sum(1 for b in chunk if b < 9 or (13 < b < 32))
    return (control_bytes / len(chunk)) < 0.05


def build_file_info(entry_or_path, is_scandir=True):
    if is_scandir:
        name = entry_or_path.name
        path = entry_or_path.path
        is_dir = entry_or_path.is_dir()
        size = entry_or_path.stat().st_size if not is_dir else 0
        mtime = entry_or_path.stat().st_mtime
    else:
        name = os.path.basename(entry_or_path)
        path = entry_or_path
        is_dir = os.path.isdir(path)
        stat = os.stat(path)
        size = stat.st_size if not is_dir else 0
        mtime = stat.st_mtime

    if is_dir:
        child_count = None
        return {
            "name": name,
            "path": path,
            "is_dir": True,
            "type": "directory",
            "size_raw": 0,
            "size": "",
            "ext": "",
            "mtime": mtime,
            "child_count": child_count,
        }

    ext = os.path.splitext(name)[1].lower()
    return {
        "name": name,
        "path": path,
        "is_dir": False,
        "type": classify_file(ext, name),
        "size_raw": size,
        "size": FileService.format_size(size),
        "ext": ext,
        "mtime": mtime,
    }


def _safe_path(path: str) -> str:
    return safe_path(path)


def _raise_fs_error(e: Exception):
    """Turn a filesystem error into a proper status code. The message never carries a server path."""
    if isinstance(e, PermissionError):
        raise HTTPException(403, _("이 작업을 할 권한이 없습니다.")) from e
    if isinstance(e, FileNotFoundError):
        raise HTTPException(404, _("찾을 수 없습니다.")) from e
    if isinstance(e, FileExistsError):
        raise HTTPException(409, _("같은 이름이 이미 있습니다.")) from e
    if isinstance(e, OSError):
        raise HTTPException(500, _("파일 작업에 실패했습니다.")) from e
    raise e


RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")
MAX_RANGE_CHUNK = 2 * 1024 * 1024  # 한 응답 최대 32MB (열린 범위 요청 방어용)


async def _iter_file_range_hdd(path: str, start: int, end: int):
    async with aiofiles.open(path, "rb", executor=STREAM_POOL) as stream:
        await stream.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            chunk = await stream.read(min(256 * 1024, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


class ManagedStreamingResponse(StreamingResponse):
    """Release the stream slot on normal completion, disconnect and cancellation."""

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            stream_slots.release()


def _range_response(request: Request, path: str, file_size: int, media_type: str):
    range_header = request.headers.get("range")

    if range_header:
        m = RANGE_RE.fullmatch(range_header)
        if m:
            start_str, end_str = m.groups()
            if not start_str and end_str:
                start = max(0, file_size - int(end_str))
                end = file_size - 1
            else:
                start = int(start_str) if start_str else 0
                end = int(end_str) if end_str else file_size - 1
            end = min(end, file_size - 1, start + MAX_RANGE_CHUNK - 1)

            if start > end or start >= file_size:
                return ManagedStreamingResponse(
                    iter(()),
                    status_code=416,
                    headers={
                        "Content-Range": f"bytes */{file_size}",
                        "Accept-Ranges": "bytes",
                    },
                )

            content_length = end - start + 1
            headers = {
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Accept-Ranges": "bytes",
                "Content-Length": str(content_length),
                "Cache-Control": "no-cache",
            }
            return ManagedStreamingResponse(
                _iter_file_range_hdd(path, start, end),
                status_code=206,
                media_type=media_type,
                headers=headers,
            )

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(file_size),
        "Cache-Control": "no-cache",
    }
    return ManagedStreamingResponse(
        _iter_file_range_hdd(path, 0, file_size - 1),
        media_type=media_type,
        headers=headers,
    )


# ── ROUTES ──


def _scan(path: str, show_hidden: bool, directories_only: bool = False):
    """One bounded pass over a folder: at most 50,000 entries or 2 seconds."""
    items, truncated = [], False
    trash = _trash_root()
    deadline = time.monotonic() + 2
    with os.scandir(path) as entries:
        for index, entry in enumerate(entries):
            if index >= 50000 or time.monotonic() > deadline:
                truncated = True
                break
            if not show_hidden and entry.name.startswith("."):
                continue
            if entry.path == trash or not visible_path(entry.path):
                continue
            try:
                if directories_only and not entry.is_dir():
                    continue
                items.append(build_file_info(entry))
            except OSError:
                continue
    return items, truncated


SORT_KEYS = {
    "name": lambda x: (not x["is_dir"], _natural(x["name"])),
    "date": lambda x: (not x["is_dir"], x["mtime"]),
    "size": lambda x: (not x["is_dir"], x["size_raw"]),
    "type": lambda x: (not x["is_dir"], x["ext"], _natural(x["name"])),
}
_NUM = re.compile(r"(\d+)")


def _natural(name: str):
    """image2 before image10."""
    return [
        (0, int(part), "") if part.isdigit() else (1, 0, part)
        for part in _NUM.split(name.lower())
        if part
    ]


def _sorted(items: list, sort: str, order: str) -> list:
    key = SORT_KEYS.get(sort, SORT_KEYS["name"])
    if order == "desc":
        # folders stay on top in both directions
        dirs = sorted((i for i in items if i["is_dir"]), key=key, reverse=True)
        files = sorted((i for i in items if not i["is_dir"]), key=key, reverse=True)
        return dirs + files
    return sorted(items, key=key)


def _breadcrumbs(path: str) -> list[dict]:
    root = get_root()
    crumbs = [{"name": "", "path": root}]
    rel = os.path.relpath(path, root)
    if rel != ".":
        current = root
        for part in rel.split(os.sep):
            current = os.path.join(current, part)
            crumbs.append({"name": part, "path": current})
    return crumbs


def _page(items: list, page: int, page_size: int) -> dict:
    page_size = max(1, min(page_size, 2000))
    total = len(items)
    total_pages = max(1, (total + page_size - 1) // page_size)
    page = max(1, min(page, total_pages))
    return {
        "items": items[(page - 1) * page_size : page * page_size],
        "total": total,
        "page": page,
        "total_pages": total_pages,
    }


@router.get("/view")
async def view(request: Request):
    """The app shell. Folder contents are loaded by the page through the JSON API."""
    if not auth.is_setup():
        return RedirectResponse(url="/setup", status_code=303)
    user = auth.current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    return render(
        request,
        "app.html",
        {
            "boot": {
                "root": get_root(),
                "username": user,
                "version": VERSION,
                "readOnly": config.get("read_only"),
                "sharing": config.get("sharing_enabled"),
                "trash": config.get("trash_enabled"),
                "thumbnails": config.get("thumbnails_enabled"),
                "uploadMaxMb": config.get("upload_max_mb"),
                "editMaxMb": config.get("text_edit_max_mb"),
                "shareDefaultHours": config.get("share_default_hours"),
                "shareMaxHours": config.get("share_max_hours"),
                "shareRequirePassword": config.get("share_require_password"),
                "prefs": prefs.load(),
            }
        },
    )


@router.get("/api/list")
@file_io
def api_list(
    path: str = "",
    page: int = 1,
    page_size: int = 500,
    sort: str = "name",
    order: str = "asc",
    show_hidden: bool = False,
    directories_only: bool = False,
    user=Depends(require_auth),
):
    path = _safe_path(path) if path else get_root()
    if not os.path.isdir(path):
        raise HTTPException(404, _("폴더를 찾을 수 없습니다."))
    try:
        items, truncated = _scan(path, show_hidden, directories_only)
    except PermissionError as error:
        raise HTTPException(403, _("이 폴더를 열 권한이 없습니다.")) from error
    root = get_root()
    return {
        **_page(_sorted(items, sort, order), page, page_size),
        "truncated": truncated,
        "path": path,
        "parent": None if path == root else os.path.dirname(path),
        "breadcrumbs": _breadcrumbs(path),
    }


@router.get("/api/search")
@search_io
def api_search(
    q: str = "",
    path: str = "",
    page: int = 1,
    page_size: int = 500,
    sort: str = "relevance",
    order: str = "asc",
    user=Depends(require_auth),
):
    search_root = _safe_path(path) if path else get_root()
    if not os.path.isdir(search_root):
        search_root = get_root()
    q = q.strip()[:200]
    results, truncated = (
        FileService.search_recursive(search_root, q, time_budget=2.0)
        if q
        else ([], False)
    )
    items = []
    for item in results:
        ext = "" if item["is_dir"] else os.path.splitext(item["name"])[1].lower()
        items.append(
            {
                **item,
                "type": "directory"
                if item["is_dir"]
                else classify_file(ext, item["name"]),
                "ext": ext,
            }
        )
    if sort == "relevance":
        items.sort(key=lambda x: -x.get("score", 0))
    else:
        items = _sorted(items, sort, order)
    return {
        **_page(items, page, page_size),
        "truncated": truncated,
        "path": search_root,
        "query": q,
    }


@router.get("/api/stats")
@file_io
def api_stats(user=Depends(require_auth)):
    usage = shutil.disk_usage(get_root())
    return {"total": usage.total, "used": usage.used, "free": usage.free}


@router.get("/api/dir_size")
async def api_dir_size(path: str, user=Depends(require_auth)):
    path = await run_in_threadpool(_safe_path, path)
    result = await run_file_job("size", path=path)
    return {
        "path": path,
        "size_raw": result["size_raw"],
        "size": FileService.format_size(result["size_raw"]),
    }


@router.get("/api/checksum")
async def api_checksum(path: str, user=Depends(require_auth)):
    path = await run_in_threadpool(_safe_path, path)
    if not await run_in_threadpool(os.path.isfile, path):
        raise HTTPException(404, _("파일을 찾을 수 없습니다."))
    return await run_file_job("checksum", path=path)


# Types a browser may display in place. Anything else is sent as plain text or as a download, so an
# uploaded script or stylesheet can never be loaded as one from this origin.
INLINE_TYPES = {
    "application/pdf",
    "text/html",
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/webp",
    "image/bmp",
    "image/x-icon",
    "image/vnd.microsoft.icon",
    "image/tiff",
    "image/svg+xml",
    "image/avif",
}


def inline_media_type(path: str) -> str:
    media_type = guess_media_type(path)
    if media_type in INLINE_TYPES or media_type.startswith(("video/", "audio/")):
        return media_type
    if (
        media_type.startswith("text/")
        or classify_file(os.path.splitext(path)[1], os.path.basename(path)) == "text"
    ):
        return "text/plain; charset=utf-8"
    return "application/octet-stream"


def file_headers(media_type: str) -> dict:
    return {
        "Content-Security-Policy": PDF_CSP
        if media_type == "application/pdf"
        else FILE_CSP,
        "X-Frame-Options": "SAMEORIGIN",
    }


def serve_inline(request: Request, path: str):
    """Preview / playback with Range support, bounded concurrency and never-executable headers."""
    if not os.path.isfile(path):
        raise HTTPException(404, _("파일을 찾을 수 없습니다."))
    media_type = inline_media_type(path)
    file_size = os.path.getsize(path)
    if (
        media_type.startswith("image/")
        and file_size > 64 * 1024**2
        or media_type == "application/pdf"
        and file_size > 128 * 1024**2
    ):
        raise HTTPException(413, _("큰 이미지와 PDF는 다운로드해서 열어주세요."))
    if not stream_slots.acquire(blocking=False):
        raise HTTPException(
            503,
            _("동시 미디어 읽기 제한입니다. 잠시 후 다시 시도하세요."),
            headers={"Retry-After": "1"},
        )
    try:
        response = _range_response(request, path, file_size, media_type)
        response.headers.update(file_headers(media_type))
        return response
    except BaseException:
        stream_slots.release()
        raise


def download_response(path: str):
    if not os.path.isfile(path):
        raise HTTPException(404, _("파일을 찾을 수 없습니다."))
    return FileResponse(
        path=path,
        filename=os.path.basename(path),
        media_type="application/octet-stream",
        headers={"Content-Security-Policy": FILE_CSP},
    )


@router.get("/download_file")
@file_io
def download_file(path: str, user=Depends(require_auth)):
    return download_response(_safe_path(path))


@router.get("/serve_file")
@file_io
def serve_file(request: Request, path: str, user=Depends(require_auth)):
    return serve_inline(request, _safe_path(path))


@router.get("/api/thumb")
async def api_thumb(path: str, size: int = 256, user=Depends(require_auth)):
    if not config.get("thumbnails_enabled"):
        raise HTTPException(404)
    path = await run_in_threadpool(_safe_path, path)
    if not thumb_service.supported(path) or not await run_in_threadpool(
        os.path.isfile, path
    ):
        raise HTTPException(404)
    target = await thumb_service.thumbnail(path, size)
    if not target:
        raise HTTPException(404)
    return FileResponse(
        target,
        media_type="image/webp",
        headers={"Cache-Control": "private, max-age=604800"},
    )


class TextBody(BaseModel):
    path: str
    content: str
    mtime_ns: str | None = None  # a string: nanoseconds do not fit a JavaScript number


@router.get("/api/text")
@file_io
def api_text_read(path: str, user=Depends(require_auth)):
    """The whole file for the editor (up to the edit size limit, UTF-8 only)."""
    path = _safe_path(path)
    if not os.path.isfile(path):
        raise HTTPException(404, _("파일을 찾을 수 없습니다."))
    info = os.stat(path)
    limit = config.get("text_edit_max_mb") * 1024 * 1024
    if info.st_size > limit:
        raise HTTPException(
            413,
            _("편집하기에는 너무 큰 파일입니다 (최대 {mb}MB).", mb=limit // 1024**2),
        )
    try:
        with open(path, "rb") as stream:
            content = stream.read(limit + 1).decode("utf-8")
    except UnicodeDecodeError as error:
        raise HTTPException(415, _("UTF-8 텍스트 파일이 아닙니다.")) from error
    return {
        "path": path,
        "content": content,
        "mtime_ns": str(info.st_mtime_ns),
        "writable": os.access(path, os.W_OK) and not config.get("read_only"),
    }


@router.put("/api/text", dependencies=[Depends(require_writable)])
@file_io
def api_text_write(body: TextBody, user=Depends(require_auth)):
    path = _safe_path(body.path)
    if not os.path.isfile(path):
        raise HTTPException(404, _("파일을 찾을 수 없습니다."))
    data = body.content.encode("utf-8")
    if len(data) > config.get("text_edit_max_mb") * 1024 * 1024:
        raise HTTPException(413, _("저장하기에는 너무 큰 내용입니다."))
    info = os.stat(path)
    if body.mtime_ns and str(info.st_mtime_ns) != body.mtime_ns:
        raise HTTPException(
            409, _("다른 곳에서 파일이 변경되었습니다. 다시 열어서 확인하세요.")
        )
    # write next to the file and swap it in, so a failed save never leaves half a file
    tmp = os.path.join(
        os.path.dirname(path), f".{os.path.basename(path)}.{uuid.uuid4().hex[:8]}.tmp"
    )
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, info.st_mode & 0o777)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(tmp, path)
    except OSError as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        _raise_fs_error(e)
    return {"ok": True, "mtime_ns": str(os.stat(path).st_mtime_ns), "size": len(data)}


@router.get("/api/file_info")
@file_io
def api_file_info(path: str, user=Depends(require_auth)):
    path = _safe_path(path)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail=_("찾을 수 없습니다."))
    info = build_file_info(path, is_scandir=False)
    previewable_as_text = info["type"] == "text" or (
        info["type"] == "other" and 0 < info["size_raw"] and _looks_like_text(path)
    )
    if previewable_as_text:
        try:
            with open(path, "rb") as f:
                limit = config.get("text_preview_kb") * 1024
                info["content"] = f.read(limit).decode("utf-8", errors="replace")
                info["content_truncated"] = info["size_raw"] > limit
        except OSError:
            info["content"] = None
    return info


def _reject_separator(name: str, label: str = ""):
    if (
        not name
        or name in {".", ".."}
        or "\x00" in name
        or "\\" in name
        or os.sep in name
        or (os.altsep and os.altsep in name)
        or len(name.encode()) > 255
    ):
        raise HTTPException(400, _("이름에 / 또는 \\ 를 쓸 수 없습니다."))


@router.delete("/api/delete", dependencies=[Depends(require_writable)])
@file_io
def api_delete(body: DeleteBody, user=Depends(require_auth)):
    if _safe_path(body.path) == get_root():
        raise HTTPException(403, "루트 디렉토리는 변경하거나 삭제할 수 없습니다.")
    path = _safe_path(body.path)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail=_("찾을 수 없습니다."))
    if path == _trash_root() or os.path.dirname(path) == _trash_root():
        raise HTTPException(
            status_code=400, detail=_("휴지통 안의 항목은 휴지통에서 다루세요.")
        )

    if body.permanent or not config.get("trash_enabled"):
        try:
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
        except OSError as e:
            _raise_fs_error(e)
        return {"ok": True, "permanent": True}

    name = os.path.basename(path)
    is_dir = os.path.isdir(path)
    trash_id = uuid.uuid4().hex
    dest = os.path.join(_trash_dir(), trash_id)
    try:
        shutil.move(path, dest)
    except OSError as e:
        _raise_fs_error(e)

    with _trash_meta_lock:
        meta = _load_trash_meta()
        meta[trash_id] = {
            "name": name,
            "original_path": path,
            "is_dir": is_dir,
            "deleted_at": time.time(),
        }
        _save_trash_meta(meta)
    return {"ok": True, "trash_id": trash_id}


@router.post("/api/rename", dependencies=[Depends(require_writable)])
@file_io
def api_rename(body: RenameBody, user=Depends(require_auth)):
    if _safe_path(body.path) == get_root():
        raise HTTPException(403, "루트 디렉토리는 변경하거나 삭제할 수 없습니다.")
    _reject_separator(body.new_name, "새 이름")
    src = _safe_path(body.path)
    dst = _safe_path(os.path.join(os.path.dirname(src), body.new_name))
    if not os.path.exists(src):
        raise HTTPException(status_code=404, detail=_("찾을 수 없습니다."))
    if os.path.exists(dst):
        raise HTTPException(status_code=409, detail=_("같은 이름이 이미 있습니다."))
    try:
        os.rename(src, dst)
    except OSError as e:
        _raise_fs_error(e)
    return {"ok": True, "new_path": dst}


@router.post("/api/mkdir", dependencies=[Depends(require_writable)])
@file_io
def api_mkdir(body: MkdirBody, user=Depends(require_auth)):
    _reject_separator(body.name, "폴더 이름")
    parent = _safe_path(body.parent)
    new_dir = _safe_path(os.path.join(parent, body.name))
    if os.path.exists(new_dir):
        raise HTTPException(status_code=409, detail=_("같은 이름이 이미 있습니다."))
    try:
        os.makedirs(new_dir)
    except OSError as e:
        _raise_fs_error(e)
    return {"ok": True, "path": new_dir}


@router.post("/api/newfile", dependencies=[Depends(require_writable)])
@file_io
def api_newfile(body: MkdirBody, user=Depends(require_auth)):
    _reject_separator(body.name, "파일 이름")
    parent = _safe_path(body.parent)
    new_path = _safe_path(os.path.join(parent, body.name))
    try:
        with open(new_path, "x"):
            pass
    except OSError as e:
        _raise_fs_error(e)
    return {"ok": True, "path": new_path}


@router.post("/api/duplicate", dependencies=[Depends(require_writable)])
async def api_duplicate(body: DuplicateBody, user=Depends(require_auth)):
    src = await run_in_threadpool(_safe_path, body.path)
    dest = await run_in_threadpool(lambda: _safe_path(_next_available_name(src)))
    return await run_file_job("copy", src=src, dst=dest)


def _safe_getsize(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def purge_trash() -> int:
    """Permanently remove trash entries older than the retention period (0 = keep forever)."""
    days = config.get("trash_retention_days")
    if not days or config.get("read_only") or not os.path.isdir(_trash_root()):
        return 0
    cutoff = time.time() - days * 86400
    removed = 0
    with _trash_meta_lock:
        meta = _load_trash_meta()
        for tid in [k for k, v in meta.items() if v.get("deleted_at", cutoff) < cutoff]:
            if not re.fullmatch(r"[0-9a-f]{32}", tid):
                continue
            entry_path = os.path.join(_trash_root(), tid)
            try:
                if os.path.isdir(entry_path) and not os.path.islink(entry_path):
                    shutil.rmtree(entry_path)
                elif os.path.lexists(entry_path):
                    os.remove(entry_path)
            except OSError:
                continue
            del meta[tid]
            removed += 1
        if removed:
            _save_trash_meta(meta)
    return removed


@router.get("/api/trash/list")
@file_io
def api_trash_list(user=Depends(require_auth)):
    purge_trash()
    with _trash_meta_lock:
        meta = _load_trash_meta()
    items = []
    for tid, info in meta.items():
        entry_path = safe_path(os.path.join(_trash_dir(), tid), allow_trash=True)
        if os.path.isdir(entry_path):
            size = 0
        else:
            size = _safe_getsize(entry_path)
        items.append(
            {
                "id": tid,
                "name": info["name"],
                "original_path": info["original_path"],
                "is_dir": info["is_dir"],
                "deleted_at": info["deleted_at"],
                "size": FileService.format_size(size),
                "size_raw": size,
            }
        )
    items.sort(key=lambda x: x["deleted_at"], reverse=True)
    return {"items": items, "total": len(items)}


@router.post("/api/trash/restore", dependencies=[Depends(require_writable)])
@file_io
def api_trash_restore(body: TrashRestoreBody, user=Depends(require_auth)):
    with _trash_meta_lock:
        if not re.fullmatch(r"[0-9a-f]{32}", body.id):
            raise HTTPException(400, "잘못된 휴지통 ID입니다.")
        meta = _load_trash_meta()
        info = meta.get(body.id)
        if not info:
            raise HTTPException(status_code=404, detail=_("찾을 수 없습니다."))

        src = safe_path(os.path.join(_trash_dir(), body.id), allow_trash=True)
        if not os.path.exists(src):
            del meta[body.id]
            _save_trash_meta(meta)
            raise HTTPException(status_code=404, detail=_("찾을 수 없습니다."))

        dest = _safe_path(info["original_path"])
        try:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
        except OSError as e:
            _raise_fs_error(e)
        if os.path.exists(dest):
            dest = _next_available_name(dest, label=_("복원됨"))

        try:
            shutil.move(src, dest)
        except OSError as e:
            _raise_fs_error(e)

        del meta[body.id]
        _save_trash_meta(meta)
    return {"ok": True, "restored_to": dest}


@router.delete("/api/trash/empty", dependencies=[Depends(require_writable)])
@file_io
def api_trash_empty(user=Depends(require_auth)):
    with _trash_meta_lock:
        meta = _load_trash_meta()
        errors = []
        for tid in list(meta.keys()):
            entry_path = safe_path(os.path.join(_trash_dir(), tid), allow_trash=True)
            try:
                if os.path.exists(entry_path):
                    if meta[tid]["is_dir"]:
                        shutil.rmtree(entry_path)
                    else:
                        os.remove(entry_path)
            except OSError as e:
                errors.append(f"{meta[tid]['name']}: {e}")
                continue
            del meta[tid]
        _save_trash_meta(meta)
    return {"ok": True, "errors": errors}


@router.delete("/api/trash/{trash_id}", dependencies=[Depends(require_writable)])
@file_io
def api_trash_delete(trash_id: str, user=Depends(require_auth)):
    with _trash_meta_lock:
        meta = _load_trash_meta()
        info = meta.get(trash_id)
        if not info:
            raise HTTPException(status_code=404, detail=_("찾을 수 없습니다."))
        entry_path = safe_path(os.path.join(_trash_dir(), trash_id), allow_trash=True)
        try:
            if os.path.exists(entry_path):
                if info["is_dir"]:
                    shutil.rmtree(entry_path)
                else:
                    os.remove(entry_path)
        except OSError as e:
            _raise_fs_error(e)
        del meta[trash_id]
        _save_trash_meta(meta)
    return {"ok": True}


@router.post("/api/move", dependencies=[Depends(require_writable)])
async def api_move(body: MoveBody, user=Depends(require_auth)):
    src = await run_in_threadpool(_safe_path, body.src)
    if src == get_root():
        raise HTTPException(403, "루트 디렉토리는 이동할 수 없습니다.")
    dst = await run_in_threadpool(
        lambda: _safe_path(os.path.join(body.dst_dir, os.path.basename(src)))
    )
    return await run_file_job("move", src=src, dst=dst)


@router.post("/api/copy", dependencies=[Depends(require_writable)])
async def api_copy(body: CopyBody, user=Depends(require_auth)):
    src = await run_in_threadpool(_safe_path, body.src)
    dst = await run_in_threadpool(
        lambda: _safe_path(os.path.join(body.dst_dir, os.path.basename(src)))
    )
    return await run_file_job("copy", src=src, dst=dst)


@router.post("/api/upload", dependencies=[Depends(require_writable)])
async def api_upload(
    path: str, files: list[UploadFile] = FastAPIFile(...), user=Depends(require_auth)
):
    if not upload_slots.acquire(blocking=False):
        raise HTTPException(
            503, "다른 업로드가 실행 중입니다. 잠시 후 다시 시도하세요."
        )
    try:
        dir_path = await run_in_threadpool(_safe_path, path)
        if not await run_in_threadpool(os.path.isdir, dir_path):
            raise HTTPException(400, "대상이 디렉토리가 아닙니다.")
        if len(files) > 100:
            raise HTTPException(413, "한 번에 최대 100개 파일을 업로드할 수 있습니다.")
        saved, renamed = [], {}
        max_bytes = config.get("upload_max_mb") * 1024 * 1024
        for file in files:
            _reject_separator(file.filename or "")
            dst = await run_in_threadpool(
                _safe_path, os.path.join(dir_path, file.filename or "")
            )
            if await run_in_threadpool(os.path.exists, dst):
                dst = await run_in_threadpool(_next_available_name, dst)
                renamed[file.filename] = os.path.basename(dst)
            received = 0
            try:
                async with aiofiles.open(dst, "xb", executor=UPLOAD_POOL) as output:
                    while chunk := await file.read(256 * 1024):
                        received += len(chunk)
                        if received > max_bytes:
                            raise HTTPException(
                                413,
                                _(
                                    "파일은 최대 {mb}MB까지 업로드할 수 있습니다.",
                                    mb=max_bytes // 1024**2,
                                ),
                            )
                        await output.write(chunk)
            except BaseException:
                if received and await run_in_threadpool(os.path.exists, dst):
                    await run_in_threadpool(os.unlink, dst)
                raise
            finally:
                await file.close()
            saved.append(os.path.basename(dst))
        return {"ok": True, "saved": saved, "renamed": renamed}
    finally:
        upload_slots.release()


@router.post("/api/compress", dependencies=[Depends(require_writable)])
async def api_compress(body: CompressBody, user=Depends(require_auth)):
    _reject_separator(body.output_name)
    output = await run_in_threadpool(
        lambda: _safe_path(os.path.join(body.output_dir, body.output_name + ".zip"))
    )
    return await run_file_job("compress", paths=body.paths, output=output)


@router.post("/api/extract", dependencies=[Depends(require_writable)])
async def api_extract(path: str, user=Depends(require_auth)):
    path = await run_in_threadpool(_safe_path, path)
    return await run_file_job("extract", path=path, output=os.path.splitext(path)[0])


@router.get("/download_zip")
async def download_zip(
    paths: list[str] = Query(..., max_length=500), user=Depends(require_auth)
):
    """Several selected items as one zip."""
    safe = [await run_in_threadpool(_safe_path, p) for p in paths]
    temporary = await run_in_threadpool(
        lambda: tempfile.mkdtemp(prefix="linuxplorer-archive-")
    )
    output = os.path.join(temporary, "download.zip")
    try:
        await run_file_job("compress", paths=safe, output=output, temporary=True)
    except BaseException:
        await run_in_threadpool(shutil.rmtree, temporary, True)
        raise
    return FileResponse(
        output,
        filename=time.strftime("linuxplorer-%Y%m%d-%H%M%S.zip"),
        media_type="application/zip",
        background=BackgroundTask(shutil.rmtree, temporary, True),
    )


@router.get("/download_dir")
async def download_dir(path: str, user=Depends(require_auth)):
    path = await run_in_threadpool(_safe_path, path)
    temporary = await run_in_threadpool(
        lambda: tempfile.mkdtemp(prefix="linuxplorer-archive-")
    )
    output = os.path.join(temporary, "download.zip")
    try:
        await run_file_job("compress", paths=[path], output=output, temporary=True)
    except BaseException:
        await run_in_threadpool(shutil.rmtree, temporary, True)
        raise
    return FileResponse(
        output,
        filename=(os.path.basename(path) or "root") + ".zip",
        media_type="application/zip",
        background=BackgroundTask(shutil.rmtree, temporary, True),
    )
