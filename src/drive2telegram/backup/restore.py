"""Restore files and folder trees from Telegram backups or standalone manifests."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from drive2telegram.backup.manifest import BackupManifest, ManifestEntry, ManifestManager
from drive2telegram.backup.merger import merge_parts
from drive2telegram.core.exceptions import IntegrityError
from drive2telegram.telegram.downloader import TelegramDownloader
from drive2telegram.utils.checksum import compute_sha256
from drive2telegram.utils.filesystem import ensure_unique_path, safe_join_relative


@dataclass
class RestoreReport:
    restored_count: int = 0
    skipped_count: int = 0
    failed_count: int = 0
    restored_paths: list[Path] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)


class RestoreManager:
    """Downloads backed-up messages, reconstructs split files, and verifies checksums."""

    def __init__(
        self,
        tg_downloader: TelegramDownloader,
        manifest_manager: ManifestManager,
    ) -> None:
        self.tg_downloader = tg_downloader
        self.manifest_manager = manifest_manager

    async def restore_from_job(
        self,
        job_id: str,
        target_dir: Path,
        *,
        temp_dir: Path,
        conflict_policy: str = "rename",
        filename_filter: str = "",
    ) -> RestoreReport:
        manifest = await self.manifest_manager.build_for_job(job_id)
        return await self.restore_from_manifest(
            manifest,
            target_dir,
            temp_dir=temp_dir,
            conflict_policy=conflict_policy,
            filename_filter=filename_filter,
        )

    async def restore_from_manifest(
        self,
        manifest: BackupManifest,
        target_dir: Path,
        *,
        temp_dir: Path,
        conflict_policy: str = "rename",
        filename_filter: str = "",
    ) -> RestoreReport:
        report = RestoreReport()
        target_dir = Path(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        temp_dir = Path(temp_dir)
        temp_dir.mkdir(parents=True, exist_ok=True)

        needle = filename_filter.lower().strip()
        for entry in manifest.entries:
            if needle and needle not in entry.filename.lower() and needle not in entry.relative_path.lower():
                continue
            try:
                out_path = await self._restore_entry(
                    entry,
                    target_dir=target_dir,
                    temp_dir=temp_dir,
                    conflict_policy=conflict_policy,
                )
                if out_path is None:
                    report.skipped_count += 1
                else:
                    report.restored_count += 1
                    report.restored_paths.append(out_path)
            except Exception as exc:
                report.failed_count += 1
                report.errors.append((entry.filename, str(exc)))
        return report

    async def _restore_entry(
        self,
        entry: ManifestEntry,
        *,
        target_dir: Path,
        temp_dir: Path,
        conflict_policy: str,
    ) -> Path | None:
        rel = entry.relative_path or entry.filename
        dest_path = safe_join_relative(target_dir, rel)
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        if dest_path.exists():
            if conflict_policy == "skip":
                return None
            if conflict_policy == "rename":
                dest_path = ensure_unique_path(dest_path)
            # 'overwrite' falls through

        if not entry.is_split or len(entry.message_ids) == 1:
            msg_id = entry.message_ids[0]
            await self.tg_downloader.download_message_document(
                peer_id=entry.peer_id,
                message_id=msg_id,
                dest_path=dest_path,
            )
            if entry.sha256:
                actual = await compute_sha256(dest_path)
                if actual.lower() != entry.sha256.lower():
                    dest_path.unlink(missing_ok=True)
                    raise IntegrityError(
                        f"Restored file checksum mismatch for {entry.filename}.",
                        code="D2T-7010",
                        affected=entry.filename,
                    )
            return dest_path

        part_paths: list[Path] = []
        try:
            for idx, msg_id in enumerate(entry.message_ids, start=1):
                part_file = temp_dir / f"restore_{msg_id}_{idx:03d}.part"
                await self.tg_downloader.download_message_document(
                    peer_id=entry.peer_id,
                    message_id=msg_id,
                    dest_path=part_file,
                )
                part_paths.append(part_file)

            _, actual_sha = await merge_parts(part_paths, dest_path)
            if entry.sha256 and actual_sha.lower() != entry.sha256.lower():
                dest_path.unlink(missing_ok=True)
                raise IntegrityError(
                    f"Reconstructed file checksum mismatch for {entry.filename}.",
                    code="D2T-7010",
                    affected=entry.filename,
                )
            return dest_path
        finally:
            for p in part_paths:
                p.unlink(missing_ok=True)
