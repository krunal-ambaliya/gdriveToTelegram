"""Tests for SQLite migrations, repositories, locking, recovery, and duplicate checker."""

from __future__ import annotations

from pathlib import Path

from drive2telegram.backup.duplicate_checker import DuplicateChecker
from drive2telegram.core.constants import DuplicatePolicy, TransferState
from drive2telegram.engine.recovery import RecoveryManager
from drive2telegram.google_drive.scanner import ScannedFile
from drive2telegram.storage.database import Database
from drive2telegram.storage.repositories import (
    AccountRepository,
    DestinationRepository,
    SettingsRepository,
    TransferRepository,
)


async def test_database_migrations_and_repositories(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    await db.connect()
    try:
        assert await db.integrity_check() is True

        settings = SettingsRepository(db)
        tok1 = await settings.acquire_scheduler_lock()
        assert tok1 is not None
        await settings.release_scheduler_lock(tok1)

        accts = AccountRepository(db)
        await accts.upsert(
            account_id="tg_1",
            provider="telegram",
            display_name="Alice",
            credential_ref="file://test.json",
            is_active=True,
        )
        assert (await accts.get_active("telegram"))["id"] == "tg_1"

        dests = DestinationRepository(db)
        await dests.upsert(
            destination_id="dest_1",
            telegram_account_id="tg_1",
            peer_id=-100123456,
            title="Backup Channel",
            destination_type="private_channel",
            is_default=True,
        )
        assert (await dests.get_default("tg_1"))["peer_id"] == -100123456

        trepo = TransferRepository(db)
        await trepo.create_job(
            job_id="job_1",
            job_name="Test Backup",
            source_account_id="g_1",
            destination_account_id="tg_1",
            destination_id="dest_1",
            transfer_mode="folder",
        )
        await trepo.add_file(
            file_id="f_1",
            job_id="job_1",
            gdrive_file_id="gd_1",
            original_filename="photo_ünicode.jpg",
            original_path="My Drive/photo_ünicode.jpg",
            file_size=1234,
            source_modified_time="2026-01-01T00:00:00Z",
        )
        await trepo.update_file("f_1", transfer_status=TransferState.DOWNLOADING)

        # Crash recovery should reset DOWNLOADING back to QUEUED
        recovery = RecoveryManager(trepo)
        unfinished = await recovery.inspect_unfinished_jobs()
        assert len(unfinished) == 1
        requeued = await recovery.reconcile_job("job_1")
        assert requeued == 1
        assert (await trepo.get_file("f_1"))["transfer_status"] == "QUEUED"

        # Record verified message and test duplicate policies
        await trepo.record_telegram_message(
            file_id="f_1",
            job_id="job_1",
            gdrive_file_id="gd_1",
            destination_id="dest_1",
            peer_id=-100123456,
            message_id=42,
            document_size=1234,
            sha256="abc",
            verified=True,
            verification_level="standard",
        )
        dup_checker = DuplicateChecker(trepo)
        same_item = ScannedFile(
            gdrive_file_id="gd_1",
            filename="photo_ünicode.jpg",
            relative_path="My Drive/photo_ünicode.jpg",
            mime_type="image/jpeg",
            size_bytes=1234,
            modified_time="2026-01-01T00:00:00Z",
        )
        assert (await dup_checker.evaluate(same_item, "dest_1", DuplicatePolicy.SKIP_VERIFIED)).should_skip
        assert (await dup_checker.evaluate(same_item, "dest_1", DuplicatePolicy.UPLOAD_CHANGED)).should_skip
        changed = ScannedFile(
            gdrive_file_id="gd_1",
            filename="photo_ünicode.jpg",
            relative_path="My Drive/photo_ünicode.jpg",
            mime_type="image/jpeg",
            size_bytes=9999,
            modified_time="2026-02-01T00:00:00Z",
        )
        assert not (await dup_checker.evaluate(changed, "dest_1", DuplicatePolicy.UPLOAD_CHANGED)).should_skip
        assert not (await dup_checker.evaluate(same_item, "dest_1", DuplicatePolicy.ALWAYS_UPLOAD)).should_skip
    finally:
        await db.close()
