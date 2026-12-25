"""Safe Google Drive storage cleanup with strict verification guards."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from drive2telegram.core.constants import CleanupMode, CleanupStatus
from drive2telegram.core.exceptions import CleanupError
from drive2telegram.core.logging import get_logger
from drive2telegram.google_drive.client import GoogleDriveClient
from drive2telegram.storage.repositories import TransferRepository

logger = get_logger("google_drive.cleanup")

MessageExistsChecker = Callable[[int, int], Awaitable[bool]]


@dataclass
class CleanupCandidate:
    file_row: dict[str, Any]
    eligible: bool
    skip_reason: str = ""


@dataclass
class CleanupReport:
    mode: CleanupMode
    eligible_count: int = 0
    skipped_count: int = 0
    succeeded_count: int = 0
    failed_count: int = 0
    estimated_bytes: int = 0
    confirmed_freed_bytes: int = 0
    usage_before_bytes: int | None = None
    usage_after_bytes: int | None = None
    skipped_reasons: list[tuple[str, str]] = field(default_factory=list)


class GoogleDriveCleanup:
    """Enforces all data-safety checks before trashing or deleting Drive files."""

    def __init__(
        self,
        drive_client: GoogleDriveClient,
        transfer_repo: TransferRepository,
        message_exists_checker: MessageExistsChecker | None = None,
    ) -> None:
        self.drive_client = drive_client
        self.transfer_repo = transfer_repo
        self.message_exists_checker = message_exists_checker

    async def evaluate_file(
        self,
        file_row: dict[str, Any],
        *,
        allow_workspace_delete: bool = False,
        require_full_verification: bool = True,
    ) -> CleanupCandidate:
        name = str(file_row.get("original_filename", file_row["file_id"]))

        if file_row.get("transfer_status") != "COMPLETED":
            return CleanupCandidate(file_row, False, "Transfer is not completed.")

        v_status = str(file_row.get("verification_status", "NONE")).upper()
        if require_full_verification and v_status not in {"FULL", "RESTORE"}:
            return CleanupCandidate(
                file_row,
                False,
                f"Full verification is required before cleanup (current: {v_status}).",
            )
        if not require_full_verification and v_status == "NONE":
            return CleanupCandidate(file_row, False, "File has not been verified.")

        if file_row.get("is_workspace_doc") and not allow_workspace_delete:
            return CleanupCandidate(
                file_row,
                False,
                "Google Workspace original requires explicit confirmation.",
            )

        messages = await self.transfer_repo.get_messages_for_file(file_row["file_id"])
        if not messages:
            return CleanupCandidate(file_row, False, "No Telegram message mapping found.")

        if any(not msg.get("verified") for msg in messages):
            return CleanupCandidate(file_row, False, "Telegram message mapping is not verified.")

        # Confirm source file is unchanged and owned/deletable
        gdrive_id = file_row["gdrive_file_id"]
        try:
            meta = await self.drive_client.get_file_metadata(
                gdrive_id,
                resource_key=str(file_row.get("resource_key") or ""),
            )
        except Exception as exc:
            return CleanupCandidate(file_row, False, f"Could not revalidate Drive metadata: {exc}")

        if meta.get("trashed"):
            return CleanupCandidate(file_row, False, "Source file is already in trash.")

        saved_mtime = str(file_row.get("source_modified_time") or "")
        current_mtime = str(meta.get("modifiedTime") or "")
        if saved_mtime and current_mtime and saved_mtime != current_mtime:
            return CleanupCandidate(file_row, False, "Source file was modified after backup.")

        caps = meta.get("capabilities") or {}
        if isinstance(caps, dict):
            if not caps.get("canDelete", True) and not meta.get("ownedByMe", False):
                return CleanupCandidate(file_row, False, "Insufficient deletion permissions.")

        # Confirm Telegram destination messages still exist
        if self.message_exists_checker is not None:
            for msg in messages:
                exists = await self.message_exists_checker(int(msg["peer_id"]), int(msg["message_id"]))
                if not exists:
                    return CleanupCandidate(
                        file_row,
                        False,
                        f"Telegram message {msg['message_id']} is missing.",
                    )

        logger.debug("Cleanup eligible: %s", name)
        return CleanupCandidate(file_row, True)

    async def evaluate_job(
        self,
        job_id: str,
        *,
        allow_workspace_delete: bool = False,
        require_full_verification: bool = True,
    ) -> list[CleanupCandidate]:
        files = await self.transfer_repo.list_files(job_id=job_id)
        results: list[CleanupCandidate] = []
        for row in files:
            results.append(
                await self.evaluate_file(
                    row,
                    allow_workspace_delete=allow_workspace_delete,
                    require_full_verification=require_full_verification,
                )
            )
        return results

    async def execute_cleanup(
        self,
        job_id: str,
        mode: CleanupMode,
        *,
        confirmation_text: str = "",
        allow_workspace_delete: bool = False,
        require_full_verification: bool = True,
    ) -> CleanupReport:
        report = CleanupReport(mode=mode)
        if mode == CleanupMode.COPY_ONLY:
            return report

        candidates = await self.evaluate_job(
            job_id,
            allow_workspace_delete=allow_workspace_delete,
            require_full_verification=require_full_verification,
        )
        eligible = [c for c in candidates if c.eligible]
        skipped = [c for c in candidates if not c.eligible]
        report.eligible_count = len(eligible)
        report.skipped_count = len(skipped)
        report.estimated_bytes = sum(int(c.file_row.get("file_size", 0) or 0) for c in eligible)
        report.skipped_reasons = [
            (str(c.file_row.get("original_filename", "")), c.skip_reason) for c in skipped
        ]

        if not eligible:
            return report

        if mode == CleanupMode.PERMANENT_DELETE:
            expected_phrase = f"DELETE {len(eligible)} FILES"
            if confirmation_text.strip() != expected_phrase:
                raise CleanupError(
                    "Permanent deletion confirmation did not match.",
                    code="D2T-8001",
                    reason=f"Expected exact confirmation phrase: '{expected_phrase}'",
                    recovery="Re-run cleanup and type the exact confirmation phrase.",
                )

        try:
            before = await self.drive_client.get_about()
            report.usage_before_bytes = before.usage_bytes
        except Exception:
            report.usage_before_bytes = None

        action_label = mode.value
        for cand in eligible:
            row = cand.file_row
            file_id = row["file_id"]
            gdrive_id = row["gdrive_file_id"]
            fname = str(row.get("original_filename", ""))
            fsize = int(row.get("file_size", 0) or 0)
            try:
                if mode == CleanupMode.MOVE_TO_TRASH:
                    await self.drive_client.trash_file(gdrive_id)
                    await self.transfer_repo.update_file(file_id, cleanup_status=CleanupStatus.TRASHED)
                elif mode == CleanupMode.PERMANENT_DELETE:
                    await self.drive_client.delete_file_permanently(gdrive_id)
                    await self.transfer_repo.update_file(file_id, cleanup_status=CleanupStatus.DELETED)
                await self.transfer_repo.record_cleanup(
                    job_id=job_id,
                    file_id=file_id,
                    gdrive_file_id=gdrive_id,
                    filename=fname,
                    file_size=fsize,
                    action=action_label,
                    result="SUCCESS",
                )
                report.succeeded_count += 1
            except Exception as exc:
                await self.transfer_repo.update_file(file_id, cleanup_status=CleanupStatus.FAILED)
                await self.transfer_repo.record_cleanup(
                    job_id=job_id,
                    file_id=file_id,
                    gdrive_file_id=gdrive_id,
                    filename=fname,
                    file_size=fsize,
                    action=action_label,
                    result="FAILED",
                    detail=str(exc),
                )
                report.failed_count += 1

        try:
            after = await self.drive_client.get_about()
            report.usage_after_bytes = after.usage_bytes
            if report.usage_before_bytes is not None:
                report.confirmed_freed_bytes = max(0, report.usage_before_bytes - report.usage_after_bytes)
        except Exception:
            report.usage_after_bytes = None

        return report
