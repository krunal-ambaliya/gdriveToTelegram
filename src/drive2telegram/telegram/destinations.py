"""Telegram destination discovery, validation, creation, and persistence."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from telethon import functions
from telethon.tl.types import Channel, Chat, User

from drive2telegram.core.exceptions import TelegramUploadError
from drive2telegram.core.logging import get_logger
from drive2telegram.storage.repositories import DestinationRepository
from drive2telegram.telegram.client import ManagedTelegramClient, translate_telegram_error

logger = get_logger("telegram.destinations")


@dataclass
class DestinationInfo:
    peer_id: int
    title: str
    destination_type: str
    access_hash: int | None = None
    can_upload: bool = True
    is_forum: bool = False


class DestinationManager:
    """Discovers and manages Telegram backup destinations (channels, groups, Saved Messages)."""

    def __init__(
        self,
        tg_client: ManagedTelegramClient,
        repo: DestinationRepository,
        telegram_account_id: str,
    ) -> None:
        self.tg_client = tg_client
        self.repo = repo
        self.telegram_account_id = telegram_account_id

    async def list_available(self, limit: int = 200) -> list[DestinationInfo]:
        client = await self.tg_client.ensure_connected()
        results: list[DestinationInfo] = []
        try:
            me = await client.get_me()
            results.append(
                DestinationInfo(
                    peer_id=int(me.id),
                    title="Saved Messages",
                    destination_type="saved_messages",
                    access_hash=getattr(me, "access_hash", None),
                    can_upload=True,
                )
            )
            async for dialog in client.iter_dialogs(limit=limit):
                entity = dialog.entity
                if isinstance(entity, User) and entity.id == me.id:
                    continue
                if isinstance(entity, Channel):
                    is_megagroup = bool(getattr(entity, "megagroup", False))
                    is_forum = bool(getattr(entity, "forum", False))
                    if is_megagroup:
                        dtype = "forum" if is_forum else "supergroup"
                    else:
                        dtype = "public_channel" if getattr(entity, "username", None) else "private_channel"
                    can_post = bool(
                        getattr(entity, "creator", False)
                        or (
                            getattr(entity, "admin_rights", None)
                            and (
                                getattr(entity.admin_rights, "post_messages", False)
                                or is_megagroup
                            )
                        )
                        or (is_megagroup and not getattr(entity, "default_banned_rights", None))
                    )
                    if is_megagroup and getattr(entity, "default_banned_rights", None):
                        can_post = can_post or not bool(
                            getattr(entity.default_banned_rights, "send_media", False)
                        )
                    if not can_post:
                        continue
                    results.append(
                        DestinationInfo(
                            peer_id=int(dialog.id),
                            title=str(dialog.name or "Untitled"),
                            destination_type=dtype,
                            access_hash=getattr(entity, "access_hash", None),
                            can_upload=can_post,
                            is_forum=is_forum,
                        )
                    )
                elif isinstance(entity, Chat):
                    results.append(
                        DestinationInfo(
                            peer_id=int(dialog.id),
                            title=str(dialog.name or "Untitled Group"),
                            destination_type="group",
                            can_upload=True,
                        )
                    )
            return results
        except Exception as exc:
            raise translate_telegram_error(exc, affected="list destinations") from exc

    async def create_private_backup_channel(
        self,
        title: str = "Drive2Telegram Backup",
        about: str = "Private Google Drive backup storage created by Drive2Telegram.",
        set_default: bool = True,
    ) -> dict[str, Any]:
        client = await self.tg_client.ensure_connected()
        try:
            updates = await client(
                functions.channels.CreateChannelRequest(
                    title=title,
                    about=about,
                    megagroup=False,
                )
            )
            channel = updates.chats[0]
            peer_id = int(f"-100{channel.id}")
            return await self.save_destination(
                DestinationInfo(
                    peer_id=peer_id,
                    title=str(channel.title),
                    destination_type="private_channel",
                    access_hash=getattr(channel, "access_hash", None),
                    can_upload=True,
                ),
                set_default=set_default,
            )
        except Exception as exc:
            raise translate_telegram_error(exc, affected=title) from exc

    async def validate_upload_permission(self, peer_id: int) -> bool:
        client = await self.tg_client.ensure_connected()
        try:
            entity = await client.get_entity(peer_id)
            if isinstance(entity, User):
                return True
            if isinstance(entity, Channel):
                if getattr(entity, "creator", False):
                    return True
                rights = getattr(entity, "admin_rights", None)
                if getattr(entity, "broadcast", False):
                    return bool(rights and getattr(rights, "post_messages", False))
                banned = getattr(entity, "default_banned_rights", None)
                if banned and getattr(banned, "send_media", False):
                    return bool(rights)
                return True
            return True
        except Exception as exc:
            raise TelegramUploadError(
                "Destination could not be accessed or upload permission is missing.",
                code="D2T-3102",
                reason=str(exc),
                affected=str(peer_id),
                temporary=False,
                user_action_required=True,
                recovery="Select another destination or verify channel admin permissions.",
                cause=exc,
            ) from exc

    async def save_destination(
        self,
        info: DestinationInfo,
        *,
        topic_id: int | None = None,
        set_default: bool = True,
    ) -> dict[str, Any]:
        existing = await self.repo.find_by_peer(
            self.telegram_account_id,
            info.peer_id,
            topic_id=topic_id,
        )
        dest_id = str(existing["id"]) if existing else f"dest_{uuid.uuid4().hex[:10]}"
        await self.repo.upsert(
            destination_id=dest_id,
            telegram_account_id=self.telegram_account_id,
            peer_id=info.peer_id,
            access_hash=info.access_hash,
            title=info.title,
            destination_type=info.destination_type,
            topic_id=topic_id,
            is_default=set_default,
            metadata={"is_forum": info.is_forum},
        )
        row = await self.repo.get(dest_id)
        assert row is not None
        logger.info("Saved Telegram destination '%s' (%s)", info.title, info.peer_id)
        return row
