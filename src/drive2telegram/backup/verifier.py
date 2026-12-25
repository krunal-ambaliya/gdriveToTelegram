"""Multi-level file integrity verification (Standard, Full, Restore)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from drive2telegram.backup.merger import merge_parts
from drive2telegram.core.constants import VerificationLevel
from drive2telegram.core.exceptions import IntegrityError
from drive2telegram.telegram.downloader import TelegramDownloader
from drive2telegram.utils.checksum import compute_sha256


@dataclass
class VerificationResult:
    passed: bool
    level: VerificationLevel
    detail: str
    sha256: str = ""


class IntegrityVerifier:
    """Validates downloaded and uploaded files at Standard, Full, or Restore levels."""

    def __init__(self, tg_downloader: TelegramDownloader | None = None) -> None:
        self.tg_downloader = tg_downloader

    def verify_standard(
        self,
        *,
        expected_size: int,
        downloaded_size: int,
        uploaded_document_size: int,
        source_md5: str = "",
        local_md5: str = "",
        source_sha256: str = "",
        local_sha256: str = "",
        is_workspace_doc: bool = False,
        message_id: int | None = None,
    ) -> VerificationResult:
        if message_id is None or message_id <= 0:
            raise IntegrityError(
                "Telegram message creation could not be confirmed.",
                code="D2T-7006",
            )
        if not is_workspace_doc and expected_size > 0 and downloaded_size != expected_size:
            raise IntegrityError(
                "Downloaded file size does not match Google Drive metadata.",
                code="D2T-7001",
                reason=f"expected={expected_size}, downloaded={downloaded_size}",
            )
        if uploaded_document_size != downloaded_size:
            raise IntegrityError(
                "Uploaded Telegram document size does not match local file size.",
                code="D2T-7007",
                reason=f"local={downloaded_size}, telegram={uploaded_document_size}",
            )
        if source_sha256 and local_sha256 and source_sha256.lower() != local_sha256.lower():
            raise IntegrityError(
                "Local SHA-256 checksum does not match Google Drive checksum.",
                code="D2T-7008",
            )
        if source_md5 and local_md5 and source_md5.lower() != local_md5.lower():
            raise IntegrityError(
                "Local MD5 checksum does not match Google Drive checksum.",
                code="D2T-7008",
            )
        return VerificationResult(
            passed=True,
            level=VerificationLevel.STANDARD,
            detail="Size, checksum, and Telegram document confirmed.",
            sha256=local_sha256,
        )

    async def verify_full(
        self,
        *,
        peer_id: int,
        message_ids: list[int],
        expected_sha256: str,
        temp_dir: Path,
        filename: str,
        expected_part_checksums: list[str] | None = None,
    ) -> VerificationResult:
        """Download Telegram document(s), reconstruct if split, and compare SHA-256."""
        if self.tg_downloader is None:
            raise IntegrityError(
                "Telegram downloader is required for full verification.",
                code="D2T-7009",
            )
        if not message_ids:
            raise IntegrityError(
                "No Telegram message IDs available for verification.",
                code="D2T-7006",
            )

        temp_dir.mkdir(parents=True, exist_ok=True)
        downloaded_parts: list[Path] = []
        merged_path: Path | None = None
        try:
            for idx, msg_id in enumerate(message_ids, start=1):
                part_dest = temp_dir / f"verify_{msg_id}_{idx:03d}.bin"
                await self.tg_downloader.download_message_document(
                    peer_id=peer_id,
                    message_id=msg_id,
                    dest_path=part_dest,
                )
                downloaded_parts.append(part_dest)
                if expected_part_checksums and idx - 1 < len(expected_part_checksums):
                    expected_part = expected_part_checksums[idx - 1]
                    if expected_part:
                        actual_part = await compute_sha256(part_dest)
                        if actual_part.lower() != expected_part.lower():
                            raise IntegrityError(
                                f"Part {idx} SHA-256 mismatch during full verification.",
                                code="D2T-7004",
                                affected=filename,
                            )

            if len(downloaded_parts) == 1:
                actual_sha = await compute_sha256(downloaded_parts[0])
            else:
                merged_path = temp_dir / f"verify_merged_{filename}"
                _, actual_sha = await merge_parts(downloaded_parts, merged_path)

            if expected_sha256 and actual_sha.lower() != expected_sha256.lower():
                raise IntegrityError(
                    "Full verification failed: Telegram SHA-256 does not match original.",
                    code="D2T-7010",
                    affected=filename,
                )
            return VerificationResult(
                passed=True,
                level=VerificationLevel.FULL,
                detail="Re-downloaded from Telegram and SHA-256 verified.",
                sha256=actual_sha,
            )
        finally:
            for p in downloaded_parts:
                p.unlink(missing_ok=True)
            if merged_path is not None:
                merged_path.unlink(missing_ok=True)
