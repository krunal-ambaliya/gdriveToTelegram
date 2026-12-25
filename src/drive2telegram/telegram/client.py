"""Managed Telethon MTProto client wrapper with error classification."""

from __future__ import annotations

from typing import Any

from telethon import TelegramClient
from telethon.errors import (
    AuthKeyUnregisteredError,
    FloodWaitError,
    PeerFloodError,
    RPCError,
    SlowModeWaitError,
    UserDeactivatedBanError,
)

from drive2telegram.auth.telegram_auth import TelegramAuthManager
from drive2telegram.core.constants import (
    TELEGRAM_DEFAULT_PART_BYTES,
    TELEGRAM_PREMIUM_MAX_BYTES,
    TELEGRAM_PREMIUM_PART_BYTES,
    TELEGRAM_STANDARD_MAX_BYTES,
)
from drive2telegram.core.exceptions import (
    D2TError,
    NetworkError,
    TelegramAuthError,
    TelegramRateLimitError,
    TelegramUploadError,
)
from drive2telegram.core.logging import get_logger

logger = get_logger("telegram.client")


def translate_telegram_error(exc: BaseException, *, affected: str = "") -> D2TError:
    """Translate Telethon exceptions into structured D2TError instances."""
    if isinstance(exc, D2TError):
        return exc
    if isinstance(exc, FloodWaitError):
        return TelegramRateLimitError(
            f"Telegram rate limit detected. Required wait: {exc.seconds} seconds.",
            code="D2T-3201",
            affected=affected,
            retry_after=float(exc.seconds),
            action_taken="Uploads temporarily paused.",
            recovery="Transfer will resume automatically after cooldown.",
            cause=exc,
        )
    if isinstance(exc, SlowModeWaitError):
        return TelegramRateLimitError(
            f"Destination slow mode requires waiting {exc.seconds} seconds.",
            code="D2T-3202",
            affected=affected,
            retry_after=float(exc.seconds),
            recovery="Upload will resume automatically when slow mode expires.",
            cause=exc,
        )
    if isinstance(exc, PeerFloodError):
        return TelegramRateLimitError(
            "Telegram has temporarily restricted this account from sending requests.",
            code="D2T-3203",
            affected=affected,
            temporary=False,
            user_action_required=True,
            recovery="Stop transfers and check @SpamBot in Telegram for account restrictions.",
            cause=exc,
        )
    if isinstance(exc, (AuthKeyUnregisteredError, UserDeactivatedBanError)):
        return TelegramAuthError(
            "Telegram session is no longer valid or authorized.",
            code="D2T-3007",
            affected=affected,
            recovery="Run `d2t login telegram` to re-authenticate.",
            cause=exc,
        )
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return NetworkError(
            "Telegram connection was interrupted.",
            code="D2T-4001",
            reason=str(exc),
            affected=affected,
            recovery="Reconnecting automatically.",
            cause=exc,
        )
    if isinstance(exc, RPCError):
        return TelegramUploadError(
            f"Telegram RPC error: {exc.__class__.__name__}",
            code="D2T-3101",
            reason=str(exc),
            affected=affected,
            temporary=True,
            cause=exc,
        )
    return TelegramUploadError(
        f"Telegram operation failed: {exc}",
        code="D2T-3100",
        affected=affected,
        cause=exc,
    )


class ManagedTelegramClient:
    """Lifecycle-managed Telethon client with reconnect and capability helpers."""

    def __init__(self, auth_manager: TelegramAuthManager, account_id: str | None = None) -> None:
        self.auth_manager = auth_manager
        self.account_id = account_id
        self._client: TelegramClient | None = None
        self.is_premium: bool = False
        self.me: Any = None

    @property
    def raw(self) -> TelegramClient:
        if self._client is None:
            raise TelegramAuthError(
                "Telegram client is not connected.",
                code="D2T-3008",
                recovery="Reconnect to Telegram before running transfers.",
            )
        return self._client

    def max_file_bytes(
        self,
        *,
        standard_limit: int = TELEGRAM_STANDARD_MAX_BYTES,
        premium_limit: int = TELEGRAM_PREMIUM_MAX_BYTES,
    ) -> int:
        return premium_limit if self.is_premium else standard_limit

    def recommended_split_bytes(self) -> int:
        return TELEGRAM_PREMIUM_PART_BYTES if self.is_premium else TELEGRAM_DEFAULT_PART_BYTES

    async def connect(self) -> TelegramClient:
        if self._client is not None and self._client.is_connected():
            return self._client
        if self._client is None:
            self._client = await self.auth_manager.build_client(self.account_id)
        try:
            await self._client.connect()
            if not await self._client.is_user_authorized():
                raise TelegramAuthError(
                    "Telegram session is not authorized or has expired.",
                    code="D2T-3007",
                    recovery="Run `d2t login telegram` to re-authenticate.",
                )
            self.me = await self._client.get_me()
            self.is_premium = bool(getattr(self.me, "premium", False))
            logger.info("Connected to Telegram (premium=%s)", self.is_premium)
            return self._client
        except D2TError:
            raise
        except Exception as exc:
            raise translate_telegram_error(exc, affected="Telegram connection") from exc

    async def disconnect(self) -> None:
        if self._client is not None:
            try:
                await self._client.disconnect()
            finally:
                self._client = None

    async def ensure_connected(self) -> TelegramClient:
        if self._client is None or not self._client.is_connected():
            return await self.connect()
        return self._client

    async def message_exists(self, peer_id: int, message_id: int) -> bool:
        client = await self.ensure_connected()
        try:
            msg = await client.get_messages(peer_id, ids=message_id)
            return msg is not None and not getattr(msg, "empty", False)
        except Exception as exc:
            logger.warning("Failed to verify message %s in peer %s: %s", message_id, peer_id, exc)
            return False

    async def get_document_size(self, peer_id: int, message_id: int) -> int | None:
        client = await self.ensure_connected()
        msg = await client.get_messages(peer_id, ids=message_id)
        if msg is None or getattr(msg, "document", None) is None:
            return None
        return int(msg.document.size)
