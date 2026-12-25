"""Standard reliable Telethon MTProto uploader (also serves as fallback)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from telethon.tl.types import DocumentAttributeFilename

from drive2telegram.core.exceptions import TelegramUploadError
from drive2telegram.telegram.client import ManagedTelegramClient, translate_telegram_error

UploadProgressCallback = Callable[[int, int], None]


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
    """Uploads files as documents using standard Telethon send_file."""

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
                attributes=[DocumentAttributeFilename(file_name=target_name)],
                reply_to=topic_id,
                progress_callback=_on_progress if input_file is None else None,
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
