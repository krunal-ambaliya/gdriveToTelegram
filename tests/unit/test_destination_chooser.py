"""Tests for per-transfer destination chooser and deduplicated destination saving."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

from rich.console import Console

from drive2telegram.app import Drive2TelegramApp
from drive2telegram.storage.database import Database
from drive2telegram.storage.repositories import AccountRepository, DestinationRepository
from drive2telegram.telegram.destinations import DestinationInfo, DestinationManager


async def test_save_destination_reuses_existing_id_for_same_peer(tmp_path: Path) -> None:
    db = Database(tmp_path / "dest.db")
    await db.connect()
    try:
        accts = AccountRepository(db)
        await accts.upsert(
            account_id="tg_1",
            provider="telegram",
            display_name="User",
            credential_ref="file://creds.json",
            is_active=True,
        )
        repo = DestinationRepository(db)
        mgr = DestinationManager(AsyncMock(), repo, "tg_1")

        info = DestinationInfo(
            peer_id=-100555666,
            title="Backup A",
            destination_type="private_channel",
        )
        first = await mgr.save_destination(info, set_default=True)
        second = await mgr.save_destination(info, set_default=True)
        assert first["id"] == second["id"]
        assert len(await repo.list_for_account("tg_1")) == 1
    finally:
        await db.close()


async def test_choose_transfer_destination_same_existing_new_cancel(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.toml"
    console = Console(force_terminal=False)
    async with Drive2TelegramApp(config_path=cfg_path) as d2t:
        d2t.config.storage.database_path = str(tmp_path / "app.db")
        await d2t.db.close()
        d2t.db = Database(tmp_path / "app.db")
        await d2t.db.connect()
        d2t.accounts_repo = AccountRepository(d2t.db)
        d2t.destinations_repo = DestinationRepository(d2t.db)
        d2t.accounts.repo = d2t.accounts_repo

        await d2t.accounts_repo.upsert(
            account_id="tg_1",
            provider="telegram",
            display_name="User",
            credential_ref="file://creds.json",
            is_active=True,
        )
        await d2t.destinations_repo.upsert(
            destination_id="dest_prev",
            telegram_account_id="tg_1",
            peer_id=-100111,
            title="Prev Backup",
            destination_type="private_channel",
            is_default=True,
        )

        # 1. Same as previous
        with patch("drive2telegram.app.select_option", new=AsyncMock(return_value="same")):
            chosen = await d2t._choose_transfer_destination(console, suggested_title="MyFolder")
        assert chosen is not None and chosen["id"] == "dest_prev"

        # 2. Cancel
        with patch("drive2telegram.app.select_option", new=AsyncMock(return_value="cancel")):
            assert await d2t._choose_transfer_destination(console) is None

        # 3. Choose existing
        fake_dm = AsyncMock()
        existing_info = DestinationInfo(
            peer_id=-100222,
            title="Other Channel",
            destination_type="private_channel",
        )
        fake_dm.list_available.return_value = [existing_info]
        fake_dm.save_destination.return_value = {
            "id": "dest_other",
            "peer_id": -100222,
            "title": "Other Channel",
            "destination_type": "private_channel",
        }
        with (
            patch.object(d2t, "get_destination_manager", new=AsyncMock(return_value=fake_dm)),
            patch("drive2telegram.app.select_option", new=AsyncMock(side_effect=["existing", "0"])),
        ):
            chosen = await d2t._choose_transfer_destination(console)
        assert chosen is not None and chosen["id"] == "dest_other"
        fake_dm.save_destination.assert_awaited_once()

        # 4. Create new private channel
        fake_dm.create_private_backup_channel.return_value = {
            "id": "dest_new",
            "peer_id": -100333,
            "title": "Do not Back Up",
            "destination_type": "private_channel",
        }
        with (
            patch.object(d2t, "get_destination_manager", new=AsyncMock(return_value=fake_dm)),
            patch("drive2telegram.app.select_option", new=AsyncMock(return_value="new")),
            patch("drive2telegram.app.prompt_text", new=AsyncMock(return_value="Do not Back Up")),
        ):
            chosen = await d2t._choose_transfer_destination(console, suggested_title="Do not Back Up")
        assert chosen is not None and chosen["id"] == "dest_new"
        fake_dm.create_private_backup_channel.assert_awaited_once_with(
            title="Do not Back Up",
            set_default=True,
        )
