"""Startup crash recovery and queue reconciliation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from drive2telegram.core.constants import TransferState
from drive2telegram.core.logging import get_logger
from drive2telegram.storage.repositories import TransferRepository

logger = get_logger("engine.recovery")


@dataclass
class RecoverySummary:
    job: dict[str, Any]
    total_files: int
    completed_files: int
    remaining_files: int
    recovered_bytes: int
    pending_cooldowns: int


class RecoveryManager:
    """Inspects unfinished transfer jobs on startup and resets transient states safely."""

    def __init__(self, repo: TransferRepository) -> None:
        self.repo = repo

    async def inspect_unfinished_jobs(self) -> list[RecoverySummary]:
        unfinished = await self.repo.list_unfinished_jobs()
        cooldowns = await self.repo.list_pending_cooldowns()
        summaries: list[RecoverySummary] = []

        for job in unfinished:
            files = await self.repo.list_files(job_id=job["job_id"])
            completed = sum(
                1
                for f in files
                if f["transfer_status"] in (TransferState.COMPLETED.value, TransferState.SKIPPED.value)
            )
            remaining = len(files) - completed
            recovered_bytes = 0
            for f in files:
                tmp = str(f.get("temp_file_path") or "")
                if tmp and Path(tmp).exists():
                    try:
                        recovered_bytes += Path(tmp).stat().st_size
                    except OSError:
                        pass
            if remaining > 0:
                summaries.append(
                    RecoverySummary(
                        job=job,
                        total_files=len(files),
                        completed_files=completed,
                        remaining_files=remaining,
                        recovered_bytes=recovered_bytes,
                        pending_cooldowns=len(cooldowns),
                    )
                )
        return summaries

    async def reconcile_job(self, job_id: str) -> int:
        """Reset interrupted in-flight files back to QUEUED without discarding temp data."""
        await self.repo.clear_expired_cooldowns()
        files = await self.repo.list_files(job_id=job_id)
        requeued = 0
        for f in files:
            status = str(f["transfer_status"])
            if status in (
                TransferState.DOWNLOADING.value,
                TransferState.SPLITTING.value,
                TransferState.UPLOADING.value,
                TransferState.VERIFYING.value,
                TransferState.RETRY_WAIT.value,
                TransferState.RATE_LIMITED.value,
                TransferState.PAUSED.value,
            ):
                # Check if already mapped & verified in Telegram (reconcile ambiguous upload)
                msgs = await self.repo.get_messages_for_file(f["file_id"])
                if msgs and all(m.get("verified") for m in msgs):
                    await self.repo.update_file(
                        f["file_id"],
                        transfer_status=TransferState.COMPLETED,
                        verification_status=str(msgs[0].get("verification_level") or "STANDARD").upper(),
                    )
                    logger.info("Reconciled already-uploaded file %s as COMPLETED.", f["file_id"])
                else:
                    await self.repo.update_file(f["file_id"], transfer_status=TransferState.QUEUED)
                    requeued += 1
        await self.repo.refresh_job_totals(job_id)
        return requeued
