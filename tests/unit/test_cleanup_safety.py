"""Tests for Google Drive cleanup safety guards (PRD Section 36)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from drive2telegram.core.constants import CleanupMode, TransferState
from drive2telegram.core.exceptions import CleanupError
from drive2telegram.google_drive.cleanup import GoogleDriveCleanup
from drive2telegram.google_drive.client import DriveQuota
from drive2telegram.storage.database import Database
from drive2telegram.storage.repositories import TransferRepository


async def _seed_file(repo: TransferRepository, **overrides) -> str:
    if not await repo.get_job("job_c1"):
        await repo.create_job(
            job_id="job_c1",
            job_name="CleanupJob",
            source_account_id="g1",
            destination_account_id="t1",
            destination_id="d1",
            transfer_mode="folder",
        )
    fid = overrides.pop("file_id", "f_ok")
    await repo.add_file(
        file_id=fid,
        job_id="job_c1",
        gdrive_file_id=overrides.pop("gdrive_file_id", f"gd_{fid}"),
        original_filename=overrides.pop("original_filename", f"{fid}.zip"),
        file_size=overrides.pop("file_size", 1000),
        source_modified_time=overrides.pop("source_modified_time", "2026-01-01T00:00:00Z"),
        is_workspace_doc=overrides.pop("is_workspace_doc", False),
    )
    if overrides:
        await repo.update_file(fid, **overrides)
    return fid


async def test_cleanup_blocks_unsafe_files_and_requires_phrase(tmp_path: Path) -> None:
    db = Database(tmp_path / "cleanup.db")
    await db.connect()
    try:
        repo = TransferRepository(db)
        # 1. Eligible fully verified file
        await _seed_file(repo, file_id="ok", transfer_status=TransferState.COMPLETED, verification_status="FULL")
        await repo.record_telegram_message(
            file_id="ok",
            job_id="job_c1",
            gdrive_file_id="gd_ok",
            destination_id="d1",
            peer_id=-100,
            message_id=1,
            document_size=1000,
            verified=True,
        )
        # 2. Unverified (standard only)
        await _seed_file(repo, file_id="std", transfer_status=TransferState.COMPLETED, verification_status="STANDARD")
        # 3. Partially uploaded / failed
        await _seed_file(repo, file_id="fail", transfer_status=TransferState.FAILED, verification_status="NONE")
        # 4. Modified source
        await _seed_file(repo, file_id="mod", transfer_status=TransferState.COMPLETED, verification_status="FULL")
        await repo.record_telegram_message(
            file_id="mod", job_id="job_c1", gdrive_file_id="gd_mod", destination_id="d1", peer_id=-100, message_id=2, verified=True
        )
        # 5. Missing Telegram message
        await _seed_file(repo, file_id="miss", transfer_status=TransferState.COMPLETED, verification_status="FULL")
        await repo.record_telegram_message(
            file_id="miss", job_id="job_c1", gdrive_file_id="gd_miss", destination_id="d1", peer_id=-100, message_id=3, verified=True
        )
        # 6. Insufficient permissions
        await _seed_file(repo, file_id="perm", transfer_status=TransferState.COMPLETED, verification_status="FULL")
        await repo.record_telegram_message(
            file_id="perm", job_id="job_c1", gdrive_file_id="gd_perm", destination_id="d1", peer_id=-100, message_id=4, verified=True
        )

        drive = AsyncMock()

        async def _meta(gid: str, resource_key: str = ""):
            if gid == "gd_mod":
                return {"modifiedTime": "2026-09-09T00:00:00Z", "ownedByMe": True, "capabilities": {"canDelete": True}}
            if gid == "gd_perm":
                return {"modifiedTime": "2026-01-01T00:00:00Z", "ownedByMe": False, "capabilities": {"canDelete": False}}
            return {"modifiedTime": "2026-01-01T00:00:00Z", "ownedByMe": True, "capabilities": {"canDelete": True}}

        drive.get_file_metadata.side_effect = _meta
        drive.get_about.side_effect = [
            DriveQuota(10_000, 5_000, 5_000, 0, "U", "u@example.com"),
            DriveQuota(10_000, 4_000, 4_000, 0, "U", "u@example.com"),
        ]

        async def _exists(peer_id: int, msg_id: int) -> bool:
            return msg_id != 3

        cleanup = GoogleDriveCleanup(drive, repo, message_exists_checker=_exists)
        cands = await cleanup.evaluate_job("job_c1", require_full_verification=True)
        eligible_ids = [c.file_row["file_id"] for c in cands if c.eligible]
        assert eligible_ids == ["ok"]

        # Wrong confirmation phrase must block permanent delete
        with pytest.raises(CleanupError):
            await cleanup.execute_cleanup("job_c1", CleanupMode.PERMANENT_DELETE, confirmation_text="YES")
        drive.delete_file_permanently.assert_not_awaited()

        # Exact phrase deletes only the 1 eligible file
        report = await cleanup.execute_cleanup(
            "job_c1",
            CleanupMode.PERMANENT_DELETE,
            confirmation_text="DELETE 1 FILES",
        )
        assert report.succeeded_count == 1
        assert report.skipped_count == 5
        assert report.confirmed_freed_bytes == 1000
        drive.delete_file_permanently.assert_awaited_once_with("gd_ok")
    finally:
        await db.close()
