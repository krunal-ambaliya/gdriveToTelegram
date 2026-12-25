"""Async upload worker handling splitting, verification, mapping, and cleanup."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from drive2telegram.backup.splitter import split_file
from drive2telegram.backup.verifier import IntegrityVerifier
from drive2telegram.core.config import AppConfig
from drive2telegram.core.constants import TransferState, VerificationLevel
from drive2telegram.core.logging import get_logger
from drive2telegram.engine.concurrency import AdaptiveConcurrencyController
from drive2telegram.engine.pipeline import ActiveFileStatus, PipelineControl, PipelineMetrics
from drive2telegram.engine.rate_limiter import RateLimitCoordinator
from drive2telegram.engine.retry_manager import RetryManager
from drive2telegram.google_drive.downloader import DownloadResult
from drive2telegram.storage.repositories import TransferRepository
from drive2telegram.storage.temp_manager import TempStorageManager
from drive2telegram.telegram.client import ManagedTelegramClient
from drive2telegram.telegram.fast_uploader import FastTelegramUploader
from drive2telegram.telegram.uploader import build_backup_caption, should_upload_as_document
from drive2telegram.utils.formatting import format_bytes

logger = get_logger("engine.upload_worker")


class UploadWorker:
    """Uploads downloaded files (splitting if needed), verifies, and records mappings."""

    def __init__(
        self,
        *,
        config: AppConfig,
        tg_client: ManagedTelegramClient,
        uploader: FastTelegramUploader,
        verifier: IntegrityVerifier,
        repo: TransferRepository,
        temp_manager: TempStorageManager,
        rate_limiter: RateLimitCoordinator,
        retry_manager: RetryManager,
        concurrency: AdaptiveConcurrencyController,
        metrics: PipelineMetrics,
        control: PipelineControl,
        destination: dict[str, Any],
        verification_mode: VerificationLevel = VerificationLevel.STANDARD,
    ) -> None:
        self.config = config
        self.tg_client = tg_client
        self.uploader = uploader
        self.verifier = verifier
        self.repo = repo
        self.temp_manager = temp_manager
        self.rate_limiter = rate_limiter
        self.retry_manager = retry_manager
        self.concurrency = concurrency
        self.metrics = metrics
        self.control = control
        self.destination = destination
        self.verification_mode = verification_mode

    async def process_file(
        self,
        file_row: dict[str, Any],
        dl_result: DownloadResult,
        dl_elapsed: float,
    ) -> bool:
        file_id = str(file_row["file_id"])
        job_id = str(file_row["job_id"])
        filename = str(file_row["original_filename"])
        peer_id = int(self.destination["peer_id"])
        topic_id = self.destination.get("topic_id")
        dest_id = str(self.destination["id"])

        max_bytes = self.tg_client.max_file_bytes(
            standard_limit=self.config.telegram.standard_max_file_bytes,
            premium_limit=self.config.telegram.premium_max_file_bytes,
        )
        upload_items: list[tuple[Path, str, str, int]] = []  # (path, name, part_info, idx)
        split_dir: Path | None = None
        is_split = False

        if dl_result.size_bytes > max_bytes:
            if not self.config.telegram.auto_split_large_files:
                await self.repo.update_file(
                    file_id,
                    transfer_status=TransferState.SKIPPED,
                    last_error="File exceeds Telegram upload limit and auto-split is disabled.",
                )
                await self.temp_manager.cleanup_file(dl_result.path, key=file_id)
                self.metrics.skipped_files += 1
                self.metrics.active_files.pop(file_id, None)
                return False

            await self.repo.update_file(file_id, transfer_status=TransferState.SPLITTING, is_split=1)
            part_bytes = min(
                self.config.telegram.default_split_part_bytes,
                self.tg_client.recommended_split_bytes(),
            )
            split_dir = dl_result.path.parent / "parts"
            part_paths, split_manifest = await split_file(
                dl_result.path,
                split_dir,
                part_bytes,
                destination_id=dest_id,
            )
            is_split = True
            for info, ppath in zip(split_manifest.parts, part_paths, strict=True):
                await self.repo.upsert_part(
                    file_id=file_id,
                    part_index=info.part_index,
                    part_type="split_file",
                    size_bytes=info.size_bytes,
                    checksum=info.sha256,
                    temp_path=str(ppath),
                    status="READY",
                )
                upload_items.append(
                    (ppath, info.filename, f"{info.part_index}/{split_manifest.part_count}", info.part_index)
                )
        else:
            upload_items.append((dl_result.path, filename, "", 1))

        await self.repo.update_file(file_id, transfer_status=TransferState.UPLOAD_QUEUED)
        started = time.monotonic()
        attempt = 0
        uploaded_msg_ids: list[int] = []
        total_parts = len(upload_items)
        last_seen_bytes = 0
        uploaded_bytes_offset = 0

        try:
            for item_path, item_name, part_info, part_idx in upload_items:
                caption = ""
                if self.config.telegram.include_caption_metadata:
                    caption = build_backup_caption(
                        filename=filename,
                        original_path=str(file_row.get("original_path") or ""),
                        size_label=format_bytes(item_path.stat().st_size),
                        backup_id=str(file_row.get("backup_id") or ""),
                        part_info=part_info,
                    )

                def _progress(
                    current: int,
                    _total: int,
                    _offset: int = uploaded_bytes_offset,
                    _name: str = item_name,
                ) -> None:
                    nonlocal last_seen_bytes
                    global_cur = _offset + current
                    delta = max(0, global_cur - last_seen_bytes)
                    last_seen_bytes = global_cur
                    self.metrics.upload_meter.add(delta)
                    self.metrics.active_files[file_id] = ActiveFileStatus(
                        file_id=file_id,
                        filename=_name,
                        stage="Uploading",
                        current_bytes=global_cur,
                        total_bytes=dl_result.size_bytes,
                        speed_bps=self.metrics.upload_speed(),
                    )

                while True:
                    await self.control.wait_if_paused()
                    if self.control.should_stop:
                        await self.repo.update_file(file_id, transfer_status=TransferState.PAUSED)
                        return False
                    await self.rate_limiter.wait_if_limited("telegram", self.control.stop_event)
                    await self.repo.update_file(file_id, transfer_status=TransferState.UPLOADING)
                    self.metrics.uploading_count += 1
                    try:
                        force_doc = should_upload_as_document(
                            item_name,
                            is_split=is_split,
                            default_as_document=self.config.telegram.upload_as_document,
                            send_videos_as_media=self.config.telegram.send_videos_as_media,
                            send_images_as_media=self.config.telegram.send_images_as_media,
                        )
                        res = await self.uploader.upload_file(
                            peer_id=peer_id,
                            file_path=item_path,
                            filename=item_name,
                            caption=caption,
                            topic_id=topic_id,
                            force_document=force_doc,
                            progress_cb=_progress,
                            parts_in_flight=self.concurrency.upload_parts_in_flight,
                            stop_event=self.control.stop_event,
                        )
                        self.rate_limiter.record_success("telegram")
                        self.concurrency.record_success()
                        self.verifier.verify_standard(
                            expected_size=int(file_row.get("file_size", 0) or 0) if not is_split else item_path.stat().st_size,
                            downloaded_size=item_path.stat().st_size,
                            uploaded_document_size=res.document_size,
                            source_md5=str(file_row.get("source_md5") or "") if not is_split else "",
                            local_md5=dl_result.md5 if not is_split else "",
                            source_sha256=str(file_row.get("source_checksum") or "") if not is_split else "",
                            local_sha256=dl_result.sha256 if not is_split else "",
                            is_workspace_doc=bool(file_row.get("is_workspace_doc")),
                            message_id=res.message_id,
                        )
                        await self.repo.record_telegram_message(
                            file_id=file_id,
                            job_id=job_id,
                            gdrive_file_id=str(file_row["gdrive_file_id"]),
                            destination_id=dest_id,
                            peer_id=res.peer_id,
                            message_id=res.message_id,
                            topic_id=topic_id,
                            part_index=part_idx - 1,
                            part_count=total_parts,
                            document_size=res.document_size,
                            sha256=dl_result.sha256,
                            verified=True,
                            verification_level="standard",
                        )
                        if is_split:
                            await self.repo.upsert_part(
                                file_id=file_id,
                                part_index=part_idx,
                                part_type="split_file",
                                size_bytes=item_path.stat().st_size,
                                temp_path=str(item_path),
                                status="UPLOADED",
                                telegram_message_id=res.message_id,
                            )
                        uploaded_msg_ids.append(res.message_id)
                        uploaded_bytes_offset += item_path.stat().st_size
                        break
                    except asyncio.CancelledError:
                        await self.repo.update_file(file_id, transfer_status=TransferState.PAUSED)
                        raise
                    except Exception as exc:
                        decision = await self.retry_manager.evaluate(
                            file_id=file_id,
                            scope="telegram",
                            exc=exc,
                            attempt=attempt,
                        )
                        is_rl = decision.error.code in ("D2T-3201", "D2T-3202")
                        self.rate_limiter.record_failure("telegram")
                        self.concurrency.record_error(is_rate_limit=is_rl)
                        self.metrics.retry_count += 1
                        err_reason = decision.error.details.reason
                        err_text = (
                            f"{decision.error.code}: {decision.error.details.problem} ({err_reason})"
                            if err_reason
                            else f"{decision.error.code}: {decision.error.details.problem}"
                        )
                        self.metrics.last_error = err_text
                        if not decision.should_retry:
                            logger.error("Upload failed for '%s': %s", item_name, err_text)
                            await self.repo.update_file(
                                file_id,
                                transfer_status=TransferState.FAILED,
                                retry_count=attempt,
                                last_error=err_text,
                            )
                            self.metrics.failed_files += 1
                            self.metrics.active_files.pop(file_id, None)
                            return False
                        attempt += 1
                        logger.warning("Upload retry #%d for '%s': %s", attempt, item_name, err_text)
                        await self.repo.update_file(
                            file_id,
                            transfer_status=TransferState.RATE_LIMITED if is_rl else TransferState.RETRY_WAIT,
                            retry_count=attempt,
                            last_error=err_text,
                        )
                        if is_rl:
                            await self.rate_limiter.set_cooldown("telegram", decision.delay_seconds)
                        else:
                            await asyncio.sleep(min(decision.delay_seconds, 15.0))
                    finally:
                        self.metrics.uploading_count = max(0, self.metrics.uploading_count - 1)

            # Verification stage
            await self.repo.update_file(file_id, transfer_status=TransferState.VERIFYING)
            self.metrics.active_files[file_id] = ActiveFileStatus(
                file_id=file_id,
                filename=filename,
                stage="Verifying",
                current_bytes=dl_result.size_bytes,
                total_bytes=dl_result.size_bytes,
            )
            verified_level = "STANDARD"
            if self.verification_mode in (VerificationLevel.FULL, VerificationLevel.RESTORE):
                full_res = await self.verifier.verify_full(
                    peer_id=peer_id,
                    message_ids=uploaded_msg_ids,
                    expected_sha256=dl_result.sha256,
                    temp_dir=self.temp_manager.temp_dir / f"verify_{file_id}",
                    filename=filename,
                )
                verified_level = full_res.level.value.upper()
                for msg_id in uploaded_msg_ids:
                    await self.repo.record_telegram_message(
                        file_id=file_id,
                        job_id=job_id,
                        gdrive_file_id=str(file_row["gdrive_file_id"]),
                        destination_id=dest_id,
                        peer_id=peer_id,
                        message_id=msg_id,
                        topic_id=topic_id,
                        part_index=0,
                        part_count=total_parts,
                        document_size=dl_result.size_bytes if not is_split else 0,
                        sha256=full_res.sha256,
                        verified=True,
                        verification_level=full_res.level.value,
                    )

            ul_elapsed = max(0.001, time.monotonic() - started)
            avg_speed = dl_result.size_bytes / max(0.001, dl_elapsed + ul_elapsed)

            await self.repo.update_file(
                file_id,
                transfer_status=TransferState.COMPLETED,
                verification_status=verified_level,
                uploaded_bytes=dl_result.size_bytes,
                temp_file_path="",
                last_error="",
            )
            await self.repo.record_history(
                job_id=job_id,
                file_id=file_id,
                gdrive_file_id=str(file_row["gdrive_file_id"]),
                filename=filename,
                original_path=str(file_row.get("original_path") or ""),
                file_size=dl_result.size_bytes,
                sha256=dl_result.sha256,
                destination_id=dest_id,
                download_seconds=dl_elapsed,
                upload_seconds=ul_elapsed,
                average_speed_bps=avg_speed,
                verification_level=verified_level.lower(),
                status="COMPLETED",
            )
            self.metrics.completed_files += 1
            self.metrics.transferred_bytes += dl_result.size_bytes
            self.metrics.verified_bytes += dl_result.size_bytes
            self.metrics.active_files.pop(file_id, None)

            # Remove temporary files only after successful verification
            await self.temp_manager.cleanup_file(dl_result.path, key=file_id)
            if split_dir is not None:
                await self.temp_manager.cleanup_dir(split_dir)
            return True
        except Exception as exc:
            await self.repo.update_file(
                file_id,
                transfer_status=TransferState.FAILED,
                last_error=str(exc),
            )
            self.metrics.failed_files += 1
            self.metrics.active_files.pop(file_id, None)
            return False
