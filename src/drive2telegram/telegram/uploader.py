"""Standard reliable Telethon MTProto uploader (also serves as fallback)."""

from __future__ import annotations

import asyncio
import json
import mimetypes
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from telethon.tl.types import DocumentAttributeFilename, DocumentAttributeVideo

from drive2telegram.core.exceptions import TelegramUploadError
from drive2telegram.core.logging import get_logger
from drive2telegram.telegram.client import ManagedTelegramClient, translate_telegram_error

logger = get_logger("telegram.uploader")

UploadProgressCallback = Callable[[int, int], None]

VIDEO_EXTENSIONS = frozenset({".mp4", ".mkv", ".mov", ".m4v", ".webm", ".avi", ".flv", ".ts", ".wmv"})
IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp"})

_EXTRA_MIME_TYPES = {
    ".mkv": "video/x-matroska",
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".avi": "video/x-msvideo",
    ".ts": "video/mp2t",
    ".webp": "image/webp",
}


def is_video_filename(name: str) -> bool:
    return Path(name).suffix.lower() in VIDEO_EXTENSIONS


def is_image_filename(name: str) -> bool:
    return Path(name).suffix.lower() in IMAGE_EXTENSIONS


def guess_mime_type(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext in _EXTRA_MIME_TYPES:
        return _EXTRA_MIME_TYPES[ext]
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


def should_upload_as_document(
    filename: str,
    *,
    is_split: bool = False,
    default_as_document: bool = True,
    send_videos_as_media: bool = True,
    send_images_as_media: bool = False,
) -> bool:
    """Decide whether a file should be uploaded as a document or inline media."""
    if is_split:
        return True
    if is_video_filename(filename):
        return not send_videos_as_media
    if is_image_filename(filename):
        return not send_images_as_media
    return default_as_document


async def _probe_video_metadata(file_path: Path) -> tuple[int, int, int]:
    """Return (duration_seconds, width, height) using ffprobe if installed."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return 0, 0, 0
    try:
        proc = await asyncio.create_subprocess_exec(
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height:format=duration",
            "-of",
            "json",
            str(file_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=10.0)
        if proc.returncode != 0 or not stdout:
            return 0, 0, 0
        data = json.loads(stdout.decode("utf-8", errors="replace"))
        streams = data.get("streams") or []
        width = int(streams[0].get("width", 0) or 0) if streams else 0
        height = int(streams[0].get("height", 0) or 0) if streams else 0
        fmt = data.get("format") or {}
        duration = int(round(float(fmt.get("duration", 0) or 0)))
        return max(0, duration), max(0, width), max(0, height)
    except Exception as exc:
        logger.debug("ffprobe metadata probe skipped for %s: %s", file_path.name, exc)
        return 0, 0, 0


async def _generate_video_thumbnail(file_path: Path) -> Path | None:
    """Create a JPEG thumbnail frame using ffmpeg if installed."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    fd, raw = tempfile.mkstemp(prefix="d2t_thumb_", suffix=".jpg")
    import os

    os.close(fd)
    thumb_path = Path(raw)
    try:
        proc = await asyncio.create_subprocess_exec(
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-ss",
            "1",
            "-i",
            str(file_path),
            "-frames:v",
            "1",
            "-vf",
            "scale=320:-1",
            str(thumb_path),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.communicate(), timeout=15.0)
        if proc.returncode == 0 and thumb_path.exists() and thumb_path.stat().st_size > 0:
            return thumb_path
        thumb_path.unlink(missing_ok=True)
        return None
    except Exception as exc:
        logger.debug("ffmpeg thumbnail skipped for %s: %s", file_path.name, exc)
        thumb_path.unlink(missing_ok=True)
        return None


@dataclass
class UploadResult:
    message_id: int
    peer_id: int
    document_size: int
    used_fast_uploader: bool = False


def build_backup_caption(
    *,
    filename: str,
    original_path: str,
    size_label: str,
    backup_id: str,
    part_info: str = "",
) -> str:
    """Build folder-structure-preserving caption metadata."""
    lines = [f"File: {filename}"]
    if part_info:
        lines.append(f"Part: {part_info}")
    if original_path:
        parent = str(Path(original_path).parent).replace("\\", "/")
        if parent and parent != ".":
            lines.append(f"Original path:\n{parent}/")
    lines.append(f"Size: {size_label}")
    if backup_id:
        lines.append(f"Backup ID: {backup_id}")
    return "\n\n".join(lines)[:1024]


class StandardTelegramUploader:
    """Uploads files as documents or full-quality inline media using Telethon send_file."""

    def __init__(self, tg_client: ManagedTelegramClient) -> None:
        self.tg_client = tg_client

    async def upload_file(
        self,
        *,
        peer_id: int,
        file_path: Path,
        filename: str | None = None,
        caption: str = "",
        topic_id: int | None = None,
        force_document: bool = True,
        progress_cb: UploadProgressCallback | None = None,
        input_file: Any = None,
    ) -> UploadResult:
        client = await self.tg_client.ensure_connected()
        target_name = filename or file_path.name
        file_size = file_path.stat().st_size
        is_video_media = not force_document and is_video_filename(target_name)
        thumb_path: Path | None = None

        attributes: list[Any] = [DocumentAttributeFilename(file_name=target_name)]
        extra_kwargs: dict[str, Any] = {}

        if is_video_media:
            duration, width, height = await _probe_video_metadata(file_path)
            attributes.append(
                DocumentAttributeVideo(
                    duration=duration,
                    w=width,
                    h=height,
                    supports_streaming=True,
                )
            )
            extra_kwargs["supports_streaming"] = True
            extra_kwargs["mime_type"] = guess_mime_type(target_name)
            thumb_path = await _generate_video_thumbnail(file_path)
            if thumb_path is not None:
                extra_kwargs["thumb"] = str(thumb_path)
        elif not force_document:
            extra_kwargs["mime_type"] = guess_mime_type(target_name)

        def _on_progress(current: int, total: int) -> None:
            if progress_cb is not None:
                progress_cb(current, total or file_size)

        try:
            payload = input_file if input_file is not None else str(file_path)
            msg = await client.send_file(
                peer_id,
                file=payload,
                caption=caption or None,
                force_document=force_document,
                attributes=attributes,
                reply_to=topic_id,
                progress_callback=_on_progress if input_file is None else None,
                **extra_kwargs,
            )
            doc = getattr(msg, "document", None)
            doc_size = int(doc.size) if doc is not None else file_size
            return UploadResult(
                message_id=int(msg.id),
                peer_id=int(peer_id),
                document_size=doc_size,
                used_fast_uploader=False,
            )
        except Exception as exc:
            if isinstance(exc, TelegramUploadError):
                raise
            raise translate_telegram_error(exc, affected=target_name) from exc
        finally:
            if thumb_path is not None:
                thumb_path.unlink(missing_ok=True)
