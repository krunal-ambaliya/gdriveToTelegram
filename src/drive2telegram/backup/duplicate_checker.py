"""Duplicate detection policies backed by SQLite message mappings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from drive2telegram.core.constants import DuplicatePolicy
from drive2telegram.google_drive.scanner import ScannedFile
from drive2telegram.storage.repositories import TransferRepository


@dataclass
class DuplicateDecision:
    should_skip: bool
    reason: str = ""
    existing_backup: dict[str, Any] | None = None


class DuplicateChecker:
    """Checks whether a scanned Drive file already has a verified Telegram backup."""

    def __init__(self, repo: TransferRepository) -> None:
        self.repo = repo

    async def evaluate(
        self,
        item: ScannedFile,
        destination_id: str,
        policy: DuplicatePolicy,
    ) -> DuplicateDecision:
        if policy in (DuplicatePolicy.ALWAYS_UPLOAD, DuplicatePolicy.KEEP_BOTH):
            return DuplicateDecision(should_skip=False)

        existing = await self.repo.find_verified_backup(item.gdrive_file_id, destination_id)
        if not existing:
            return DuplicateDecision(should_skip=False)

        if policy == DuplicatePolicy.SKIP_VERIFIED:
            return DuplicateDecision(
                should_skip=True,
                reason="Verified backup already exists in destination.",
                existing_backup=existing,
            )

        if policy == DuplicatePolicy.UPLOAD_CHANGED:
            same_size = int(existing.get("file_size", -1)) == item.size_bytes
            same_mtime = (
                bool(item.modified_time)
                and str(existing.get("source_modified_time", "")) == item.modified_time
            )
            same_checksum = (
                bool(item.sha256_checksum)
                and str(existing.get("source_checksum", "")) == item.sha256_checksum
            )
            if same_checksum or (same_size and same_mtime):
                return DuplicateDecision(
                    should_skip=True,
                    reason="File unchanged since last verified backup.",
                    existing_backup=existing,
                )
            return DuplicateDecision(should_skip=False, existing_backup=existing)

        if policy == DuplicatePolicy.REPLACE_PREVIOUS:
            return DuplicateDecision(should_skip=False, existing_backup=existing)

        return DuplicateDecision(should_skip=False)
