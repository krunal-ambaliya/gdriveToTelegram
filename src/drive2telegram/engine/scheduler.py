"""Overlapping async download/upload pipeline scheduler with bounded queues."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import psutil

from drive2telegram.backup.manifest import ManifestManager
from drive2telegram.backup.verifier import IntegrityVerifier
from drive2telegram.core.config import AppConfig
from drive2telegram.core.constants import TransferState, VerificationLevel
from drive2telegram.core.exceptions import DatabaseError
from drive2telegram.core.logging import get_logger
from drive2telegram.engine.concurrency import AdaptiveConcurrencyController
from drive2telegram.engine.download_worker import DownloadWorker
from drive2telegram.engine.pipeline import PipelineControl, PipelineMetrics
from drive2telegram.engine.rate_limiter import RateLimitCoordinator
from drive2telegram.engine.retry_manager import RetryManager
from drive2telegram.engine.upload_worker import UploadWorker
from drive2telegram.google_drive.downloader import DownloadResult, GoogleDriveDownloader
from drive2telegram.storage.repositories import SettingsRepository, TransferRepository
from drive2telegram.storage.temp_manager import TempStorageManager
from drive2telegram.telegram.client import ManagedTelegramClient
from drive2telegram.telegram.downloader import TelegramDownloader
from drive2telegram.telegram.fast_uploader import FastTelegramUploader

logger = get_logger("engine.scheduler")


class TransferScheduler:
    """Runs concurrent downloads and uploads with backpressure and single-instance locking."""

    def __init__(
        self,
        *,
        config: AppConfig,
        transfer_repo: TransferRepository,
        settings_repo: SettingsRepository,
        temp_manager: TempStorageManager,
        manifest_manager: ManifestManager,
        drive_downloader: GoogleDriveDownloader,
        tg_client: ManagedTelegramClient,
        destination: dict[str, Any],
        control: PipelineControl | None = None,
        on_metrics: Callable[[PipelineMetrics], None] | None = None,
    ) -> None:
        self.config = config
        self.transfer_repo = transfer_repo
        self.settings_repo = settings_repo
        self.temp_manager = temp_manager
        self.manifest_manager = manifest_manager
        self.drive_downloader = drive_downloader
        self.tg_client = tg_client
        self.destination = destination
        self.control = control or PipelineControl()
        self.on_metrics = on_metrics

        self.rate_limiter = RateLimitCoordinator(
            circuit_threshold=config.network.circuit_breaker_threshold
        )
        self.retry_manager = RetryManager(config.network, transfer_repo)
        self.concurrency = AdaptiveConcurrencyController(config.transfer)
        self.metrics = PipelineMetrics(temp_limit_bytes=temp_manager.max_storage_bytes)

    async def run_job(self, job_id: str) -> PipelineMetrics:
        lock_token = await self.settings_repo.acquire_scheduler_lock()
        if not lock_token:
            raise DatabaseError(
                "Another TransferScheduler instance currently owns this transfer queue.",
                code="D2T-6005",
                recovery="Wait for the running transfer to finish or stop the other process.",
            )

        try:
            return await self._run_job_locked(job_id)
        finally:
            await self.settings_repo.release_scheduler_lock(lock_token)

    async def _run_job_locked(self, job_id: str) -> PipelineMetrics:
        job = await self.transfer_repo.get_job(job_id)
        if not job:
            raise DatabaseError(f"Transfer job not found: {job_id}", code="D2T-6006")

        verification_mode = VerificationLevel(job.get("verification_mode") or "standard")
        all_files = await self.transfer_repo.list_files(job_id=job_id)
        pending_files = [
            f
            for f in all_files
            if f["transfer_status"]
            not in (
                TransferState.COMPLETED.value,
                TransferState.SKIPPED.value,
                TransferState.CANCELLED.value,
            )
        ]

        self.metrics.job_id = job_id
        self.metrics.total_files = len(all_files)
        self.metrics.completed_files = sum(
            1 for f in all_files if f["transfer_status"] == TransferState.COMPLETED.value
        )
        self.metrics.skipped_files = sum(
            1 for f in all_files if f["transfer_status"] == TransferState.SKIPPED.value
        )
        self.metrics.total_bytes = sum(int(f.get("file_size", 0) or 0) for f in all_files)
        self.metrics.transferred_bytes = sum(
            int(f.get("file_size", 0) or 0)
            for f in all_files
            if f["transfer_status"] in (TransferState.COMPLETED.value, TransferState.SKIPPED.value)
        )
        self.metrics.pending_count = len(pending_files)

        await self.transfer_repo.update_job_status(job_id, "RUNNING")

        uploader = FastTelegramUploader(
            self.tg_client,
            parts_in_flight=self.concurrency.upload_parts_in_flight,
            standard_fallback=self.config.telegram.standard_upload_fallback,
        )
        verifier = IntegrityVerifier(TelegramDownloader(self.tg_client))

        dl_worker = DownloadWorker(
            downloader=self.drive_downloader,
            repo=self.transfer_repo,
            temp_manager=self.temp_manager,
            rate_limiter=self.rate_limiter,
            retry_manager=self.retry_manager,
            concurrency=self.concurrency,
            metrics=self.metrics,
            control=self.control,
        )
        ul_worker = UploadWorker(
            config=self.config,
            tg_client=self.tg_client,
            uploader=uploader,
            verifier=verifier,
            repo=self.transfer_repo,
            temp_manager=self.temp_manager,
            rate_limiter=self.rate_limiter,
            retry_manager=self.retry_manager,
            concurrency=self.concurrency,
            metrics=self.metrics,
            control=self.control,
            destination=self.destination,
            verification_mode=verification_mode,
        )

        dl_queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        ul_queue: asyncio.Queue[tuple[dict[str, Any], DownloadResult, float] | None] = asyncio.Queue(
            maxsize=max(2, self.config.transfer.download_workers * 2)
        )

        for item in pending_files:
            await dl_queue.put(item)

        dl_count = max(1, self.config.transfer.download_workers)
        ul_count = max(1, self.config.transfer.upload_workers)

        async def _downloader_loop() -> None:
            while not self.control.should_stop:
                try:
                    row = dl_queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                if row is None:
                    return
                try:
                    res = await dl_worker.process_file(row)
                    if res is not None:
                        dl_res, elapsed = res
                        await ul_queue.put((row, dl_res, elapsed))
                except asyncio.CancelledError:
                    return
                finally:
                    dl_queue.task_done()

        async def _uploader_loop() -> None:
            while True:
                item = await ul_queue.get()
                if item is None:
                    ul_queue.task_done()
                    return
                row, dl_res, elapsed = item
                try:
                    if not self.control.should_stop:
                        await ul_worker.process_file(row, dl_res, elapsed)
                except asyncio.CancelledError:
                    return
                finally:
                    ul_queue.task_done()

        async def _monitor_loop(stop_monitor: asyncio.Event) -> None:
            proc = psutil.Process()
            while not stop_monitor.is_set():
                snap = self.concurrency.tick()
                self.metrics.download_workers = snap.download_workers
                self.metrics.upload_workers = snap.upload_workers
                self.metrics.cpu_percent = snap.cpu_percent
                try:
                    self.metrics.ram_used_bytes = int(proc.memory_info().rss)
                except psutil.Error:
                    pass
                self.metrics.temp_used_bytes = self.temp_manager.current_usage_bytes()
                self.metrics.telegram_cooldown_remaining = self.rate_limiter.remaining_cooldown("telegram")
                self.metrics.google_cooldown_remaining = self.rate_limiter.remaining_cooldown("google")
                self.metrics.pending_count = max(
                    0,
                    self.metrics.total_files
                    - self.metrics.completed_files
                    - self.metrics.skipped_files
                    - self.metrics.failed_files
                    - self.metrics.downloading_count
                    - self.metrics.uploading_count,
                )
                if self.on_metrics is not None:
                    self.on_metrics(self.metrics)
                try:
                    await asyncio.wait_for(stop_monitor.wait(), timeout=0.5)
                except TimeoutError:
                    continue

        stop_monitor = asyncio.Event()
        monitor_task = asyncio.create_task(_monitor_loop(stop_monitor))
        dl_tasks = [asyncio.create_task(_downloader_loop()) for _ in range(dl_count)]
        ul_tasks = [asyncio.create_task(_uploader_loop()) for _ in range(ul_count)]

        try:
            await asyncio.gather(*dl_tasks)
            for _ in range(ul_count):
                await ul_queue.put(None)
            await asyncio.gather(*ul_tasks)
        finally:
            stop_monitor.set()
            await monitor_task
            await self.transfer_repo.refresh_job_totals(job_id)

        final_status = (
            "PAUSED"
            if self.control.should_stop
            else ("COMPLETED_WITH_ERRORS" if self.metrics.failed_files > 0 else "COMPLETED")
        )
        await self.transfer_repo.update_job_status(job_id, final_status)
        try:
            await self.manifest_manager.save_for_job(job_id)
        except Exception as exc:
            logger.warning("Failed to save job manifest for %s: %s", job_id, exc)
        return self.metrics
