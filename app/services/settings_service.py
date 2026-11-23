"""The root folder, and the single place that decides whether a path may be touched.

Every file operation resolves its path here first. A path is allowed only when its real location (after
following links) is inside the configured root, and no part of it is a protected name (keys, credentials,
this app's own state). The root is read once per request so one request never sees two different roots.
"""

import os
import stat
from contextvars import ContextVar
from pathlib import Path

from fastapi import HTTPException

from app import config
from app.i18n import _
from app.paths import STATE_DIR

root_context = ContextVar("explorer_root", default=None)
PROTECTED_NAMES = {
    ".git",
    ".ssh",
    ".aws",
    ".azure",
    ".kube",
    ".docker",
    ".codex",
    ".claude",
    ".agents",
    ".gnupg",
    ".password-store",
    ".state",
    ".venv",
    ".env",
    ".netrc",
    ".pgpass",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "authorized_keys",
}
PROTECTED_SYSTEM = ("/proc", "/sys", "/dev", "/etc", "/root", "/run", "/boot")
TRASH_DIRNAME = ".trash"

_STATE_RESOLVED = str(STATE_DIR.resolve())


def _under(path, base):
    return path == base or path.startswith(base.rstrip("/") + "/")


def _blocked(candidate) -> bool:
    """Pure string check on an absolute normalized path (no filesystem calls)."""
    candidate = str(candidate)
    extra = config.get("blocked_names")
    if any(
        part in PROTECTED_NAMES or part.startswith(".env.") or part in extra
        for part in candidate.split("/")
    ):
        return True
    if _under(candidate, _STATE_RESOLVED):
        return True
    return any(_under(candidate, base) for base in PROTECTED_SYSTEM)


def protected(path) -> bool:
    path = Path(os.path.abspath(path))
    return _blocked(path) or _blocked(path.resolve())


def configured_root() -> str:
    return os.path.realpath(config.get("root_dir"))


def get_root() -> str:
    return root_context.get() or configured_root()


def validate_root(value: str) -> str:
    if not value or "\x00" in value or not os.path.isabs(value):
        raise HTTPException(400, _("절대 경로를 입력하세요."))
    path = os.path.realpath(value)
    if protected(value):
        raise HTTPException(403, _("보호된 디렉토리는 루트로 사용할 수 없습니다."))
    if not os.path.isdir(path) or not os.access(path, os.R_OK | os.X_OK):
        raise HTTPException(400, _("읽을 수 있는 디렉토리를 입력하세요."))
    return path


def safe_path(value, *, allow_trash=False, root=None) -> str:
    if not value or "\x00" in value:
        raise HTTPException(400, _("잘못된 경로입니다."))
    root = os.path.realpath(root or get_root())
    absolute = os.path.abspath(value)
    resolved = os.path.realpath(absolute)
    if os.path.commonpath([root, resolved]) != root or protected(absolute):
        raise HTTPException(403, _("접근할 수 없는 경로입니다."))
    if not allow_trash and TRASH_DIRNAME in Path(absolute).parts:
        raise HTTPException(403, _("휴지통 안의 항목은 휴지통에서 다루세요."))
    if os.path.exists(resolved):
        mode = os.stat(resolved).st_mode
        if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
            raise HTTPException(403, _("특수 파일에는 접근할 수 없습니다."))
    return resolved


def visible_path(path) -> bool:
    """Whether a directory entry may be listed.

    Callers only pass entries of a directory that was already validated with safe_path (or walked from one
    without following links), so a regular entry only needs the cheap name check. Symlinks are shown only
    when their target stays inside the root and is a regular file or directory.
    """
    try:
        if _blocked(os.path.abspath(path)):
            return False
        if not os.path.islink(path):
            return True
        root = os.path.realpath(get_root())
        resolved = os.path.realpath(path)
        if os.path.commonpath([root, resolved]) != root or _blocked(resolved):
            return False
        mode = os.stat(resolved).st_mode
        return stat.S_ISREG(mode) or stat.S_ISDIR(mode)
    except OSError, ValueError:
        return False


def require_writable() -> None:
    """Dependency for every route that changes files."""
    if config.get("read_only"):
        raise HTTPException(
            403, _("읽기 전용 모드입니다. 설정에서 해제할 수 있습니다.")
        )
