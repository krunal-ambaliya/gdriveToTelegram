"""Cross-platform filesystem safety, filename sanitization, and disk checks."""

from __future__ import annotations

import os
import re
import shutil
import stat
from pathlib import Path

from drive2telegram.core.constants import WINDOWS_RESERVED_NAMES
from drive2telegram.core.exceptions import DiskError

_INVALID_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DRIVE_LETTER_RE = re.compile(r"^[A-Za-z]:")


def sanitize_filename(name: str, replacement: str = "_", max_length: int = 200) -> str:
    """Sanitize an untrusted filename for Windows, macOS, and Linux safety."""
    cleaned = _INVALID_CHARS_RE.sub(replacement, name.strip())
    cleaned = cleaned.rstrip(" .")
    if not cleaned or cleaned in {".", ".."}:
        cleaned = "unnamed_file"

    stem, dot, ext = cleaned.rpartition(".")
    if not dot:
        stem, ext = cleaned, ""
    else:
        ext = "." + ext

    if stem.upper() in WINDOWS_RESERVED_NAMES:
        stem = f"_{stem}"

    allowed_stem = max(1, max_length - len(ext))
    if len(stem) > allowed_stem:
        stem = stem[:allowed_stem].rstrip(" .")
    return f"{stem}{ext}"


def safe_join_relative(base_dir: Path, relative_path: str) -> Path:
    """Safely join a relative path onto base_dir, preventing path traversal."""
    base_resolved = base_dir.resolve()
    raw_parts = re.split(r"[\\/]+", relative_path.replace("\x00", ""))
    safe_parts: list[str] = []
    for part in raw_parts:
        if not part or part == ".":
            continue
        if part == ".." or _DRIVE_LETTER_RE.match(part):
            raise DiskError(
                "Unsafe path detected during path resolution.",
                code="D2T-5003",
                reason=f"Path traversal component in {relative_path!r}",
                affected=relative_path,
                recovery="Verify manifest entries before restoring.",
            )
        safe_parts.append(sanitize_filename(part))

    target = base_resolved.joinpath(*safe_parts).resolve()
    try:
        target.relative_to(base_resolved)
    except ValueError as exc:
        raise DiskError(
            "Resolved path escapes the destination directory.",
            code="D2T-5003",
            reason=f"{target} is outside {base_resolved}",
            affected=relative_path,
            cause=exc,
        ) from exc
    return target


def get_disk_usage(path: Path) -> tuple[int, int, int]:
    """Return (total, used, free) bytes for the filesystem containing path."""
    target = Path(path)
    while not target.exists() and target != target.parent:
        target = target.parent
    usage = shutil.disk_usage(target)
    return usage.total, usage.used, usage.free


def get_directory_size(path: Path) -> int:
    """Return total byte size of regular files under path."""
    if not path.exists():
        return 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for fname in files:
            fpath = os.path.join(root, fname)
            try:
                total += os.path.getsize(fpath)
            except OSError:
                continue
    return total


def restrict_file_permissions(path: Path) -> None:
    """Restrict file permissions to owner read/write where supported."""
    try:
        if os.name != "nt":
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def preallocate_file(path: Path, size: int) -> None:
    """Create a parent directory and preallocate file size when supported."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as handle:
        if size > 0:
            handle.seek(size - 1)
            handle.write(b"\x00")


def ensure_unique_path(path: Path) -> Path:
    """Return a non-colliding path by appending (1), (2), ... if needed."""
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    parent = path.parent
    counter = 1
    while True:
        candidate = parent / f"{stem} ({counter}){suffix}"
        if not candidate.exists():
            return candidate
        counter += 1
