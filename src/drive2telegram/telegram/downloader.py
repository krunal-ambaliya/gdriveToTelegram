"""Telegram document downloader for verification and backup restoration."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from drive2telegram.core.exceptions import TelegramUploadError
from drive2telegram.telegram.client import ManagedTelegramClient, translate_telegram_error

DownloadProgressCallback = Callable[[int, int], None]


class TelegramDownloader:
    """Downloads backed-up documents from Telegram channels/chats."""

    def __init__(self, tg_client: ManagedTelegramClient) -> None:
        self.tg_client = tg_client

    async def download_message_document(
        self,
        *,
        peer_id: int,
        message_id: int,
        dest_path: Path,
        progress_cb: DownloadProgressCallback | None = None,
    ) -> Path:
        client = await self.tg_client.ensure_connected()
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            msg = await client.get_messages(peer_id, ids=message_id)
            if msg is None or getattr(msg, "empty", False):
                raise TelegramUploadError(
                    f"Telegram message {message_id} was not found in destination {peer_id}.",
                    code="D2T-3104",
                    temporary=False,
                    affected=str(message_id),
                    recovery="Verify that the backup message has not been deleted in Telegram.",
                )
            result = await client.download_media(
                msg,
                file=str(dest_path),
                progress_callback=progress_cb,
            )
            if not result:
                raise TelegramUploadError(
                    f"Failed to download media for Telegram message {message_id}.",
                    code="D2T-3105",
                    affected=str(message_id),
                )
            return Path(result)
        except TelegramUploadError:
            raise
        except Exception as exc:
            raise translate_telegram_error(exc, affected=f"message:{message_id}") from exc
