"""Async download worker integrating temp reservation, retries, and metrics."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from drive2telegram.core.constants import TransferState
from drive2telegram.core.logging import get_logger
from drive2telegram.engine.concurrency import AdaptiveConcurrencyController
from drive2telegram.engine.pipeline import ActiveFileStatus, PipelineControl, PipelineMetrics
from drive2telegram.engine.rate_limiter import RateLimitCoordinator
from drive2telegram.engine.retry_manager import RetryManager
from drive2telegram.google_drive.downloader import DownloadResult, GoogleDriveDownloader
from drive2telegram.storage.repositories import TransferRepository
from drive2telegram.storage.temp_manager import TempStorageManager

logger = get_logger("engine.download_worker")


class DownloadWorker:
    """Executes resilient Google Drive downloads into bounded temporary storage."""

    def __init__(
        self,
        *,
        downloader: GoogleDriveDownloader,
        repo: TransferRepository,
        temp_manager: TempStorageManager,
        rate_limiter: RateLimitCoordinator,
        retry_manager: RetryManager,
        concurrency: AdaptiveConcurrencyController,
        metrics: PipelineMetrics,
        control: PipelineControl,
    ) -> None:
        self.downloader = downloader
        self.repo = repo
        self.temp_manager = temp_manager
        self.rate_limiter = rate_limiter
        self.retry_manager = retry_manager
        self.concurrency = concurrency
        self.metrics = metrics
        self.control = control

    async def process_file(self, file_row: dict[str, Any]) -> tuple[DownloadResult, float] | None:
        file_id = str(file_row["file_id"])
        filename = str(file_row["original_filename"])
        expected_size = int(file_row.get("file_size", 0) or 0)
        export_mime = str(file_row.get("export_mime_type") or "") or None
        dest_path = (
            Path(file_row["temp_file_path"])
            if file_row.get("temp_file_path")
            else self.temp_manager.path_for(file_id, filename)
        )

        # If a verified local temp file already exists (crash recovery), skip redownloading!
        if dest_path.exists() and not export_mime and expected_size > 0 and dest_path.stat().st_size == expected_size:
            from drive2telegram.utils.checksum import compute_hashes

            sha256, md5 = await compute_hashes(dest_path)
            await self.repo.update_file(
                file_id,
                transfer_status=TransferState.DOWNLOADED,
                downloaded_bytes=expected_size,
                local_checksum=sha256,
                temp_file_path=str(dest_path),
            )
            return DownloadResult(path=dest_path, size_bytes=expected_size, sha256=sha256, md5=md5), 0.0

        await self.temp_manager.reserve(file_id, max(expected_size, 1024 * 1024), self.control.stop_event)
        attempt = int(file_row.get("retry_count", 0) or 0)
        last_seen_bytes = 0
        started = time.monotonic()

        def _progress(current: int, total: int) -> None:
            nonlocal last_seen_bytes
            delta = max(0, current - last_seen_bytes)
            last_seen_bytes = current
            self.metrics.download_meter.add(delta)
            self.metrics.active_files[file_id] = ActiveFileStatus(
                file_id=file_id,
                filename=filename,
                stage="Downloading",
                current_bytes=current,
                total_bytes=total,
                speed_bps=self.metrics.download_speed(),
            )

        while True:
            await self.control.wait_if_paused()
            if self.control.should_stop:
                await self.repo.update_file(file_id, transfer_status=TransferState.PAUSED)
                return None

            await self.rate_limiter.wait_if_limited("google", self.control.stop_event)
            await self.repo.update_file(
                file_id,
                transfer_status=TransferState.DOWNLOADING,
                temp_file_path=str(dest_path),
            )
            self.metrics.downloading_count += 1
            try:
                result = await self.downloader.download_file(
                    file_id=str(file_row["gdrive_file_id"]),
                    dest_path=dest_path,
                    expected_size=expected_size,
                    resource_key=str(file_row.get("resource_key") or ""),
                    export_mime_type=export_mime,
                    progress_cb=_progress,
                    stop_event=self.control.stop_event,
                    segments=self.concurrency.download_segments,
                )
                elapsed = max(0.001, time.monotonic() - started)
                self.rate_limiter.record_success("google")
                self.concurrency.record_success()
                await self.repo.update_file(
                    file_id,
                    transfer_status=TransferState.DOWNLOADED,
                    downloaded_bytes=result.size_bytes,
                    file_size=result.size_bytes,
                    local_checksum=result.sha256,
                    temp_file_path=str(result.path),
                    last_error="",
                )
                return result, elapsed
            except asyncio.CancelledError:
                await self.repo.update_file(
                    file_id,
                    transfer_status=TransferState.PAUSED,
                    downloaded_bytes=dest_path.stat().st_size if dest_path.exists() else 0,
                )
                raise
            except Exception as exc:
                decision = await self.retry_manager.evaluate(
                    file_id=file_id,
                    scope="google",
                    exc=exc,
                    attempt=attempt,
                )
                is_rl = decision.error.code == "D2T-2101"
                self.rate_limiter.record_failure("google")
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
                    logger.error("Download failed for '%s': %s", filename, err_text)
                    await self.temp_manager.cleanup_file(dest_path, key=file_id)
                    await self.repo.update_file(
                        file_id,
                        transfer_status=TransferState.FAILED,
                        retry_count=attempt,
                        last_error=err_text,
                    )
                    self.metrics.failed_files += 1
                    self.metrics.active_files.pop(file_id, None)
                    return None
                attempt += 1
                logger.warning("Download retry #%d for '%s': %s", attempt, filename, err_text)
                await self.repo.update_file(
                    file_id,
                    transfer_status=TransferState.RATE_LIMITED if is_rl else TransferState.RETRY_WAIT,
                    retry_count=attempt,
                    last_error=err_text,
                )
                if is_rl:
                    await self.rate_limiter.set_cooldown("google", decision.delay_seconds)
                else:
                    await asyncio.sleep(min(decision.delay_seconds, 15.0))
            finally:
                self.metrics.downloading_count = max(0, self.metrics.downloading_count - 1)
