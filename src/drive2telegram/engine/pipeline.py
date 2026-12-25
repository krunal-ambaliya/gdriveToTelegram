"""Shared live pipeline metrics and control flags for UI dashboard."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from drive2telegram.utils.network import RollingSpeedMeter


@dataclass
class ActiveFileStatus:
    file_id: str
    filename: str
    stage: str
    current_bytes: int = 0
    total_bytes: int = 0
    speed_bps: float = 0.0

    @property
    def fraction(self) -> float:
        if self.total_bytes <= 0:
            return 1.0 if self.stage in ("Verifying", "Completed") else 0.0
        return max(0.0, min(1.0, self.current_bytes / self.total_bytes))


@dataclass
class PipelineMetrics:
    job_id: str = ""
    total_files: int = 0
    completed_files: int = 0
    skipped_files: int = 0
    failed_files: int = 0
    downloading_count: int = 0
    uploading_count: int = 0
    pending_count: int = 0
    total_bytes: int = 0
    transferred_bytes: int = 0
    verified_bytes: int = 0
    retry_count: int = 0
    download_workers: int = 0
    upload_workers: int = 0
    temp_used_bytes: int = 0
    temp_limit_bytes: int = 0
    telegram_cooldown_remaining: float = 0.0
    google_cooldown_remaining: float = 0.0
    cpu_percent: float = 0.0
    ram_used_bytes: int = 0
    active_files: dict[str, ActiveFileStatus] = field(default_factory=dict)
    download_meter: RollingSpeedMeter = field(default_factory=RollingSpeedMeter)
    upload_meter: RollingSpeedMeter = field(default_factory=RollingSpeedMeter)
    started_at: float = field(default_factory=time.monotonic)
    last_error: str = ""

    def download_speed(self) -> float:
        return self.download_meter.current_speed()

    def upload_speed(self) -> float:
        return self.upload_meter.current_speed()

    def eta_seconds(self) -> float | None:
        remaining = max(0, self.total_bytes - self.transferred_bytes)
        if remaining == 0:
            return 0.0
        speed = self.upload_speed() or self.upload_meter.average_speed()
        if speed <= 0:
            return None
        return remaining / speed

    def overall_fraction(self) -> float:
        if self.total_bytes > 0:
            return max(0.0, min(1.0, self.transferred_bytes / self.total_bytes))
        if self.total_files > 0:
            return max(0.0, min(1.0, (self.completed_files + self.skipped_files) / self.total_files))
        return 0.0


class PipelineControl:
    """Thread/task-safe pause and cancel control signals for an active job."""

    def __init__(self, stop_event: asyncio.Event | None = None) -> None:
        self.pause_event = asyncio.Event()
        self.pause_event.set()  # set == running, cleared == paused
        self.cancel_event = asyncio.Event()
        self.stop_event = stop_event or asyncio.Event()

    def pause(self) -> None:
        self.pause_event.clear()

    def resume(self) -> None:
        self.pause_event.set()

    def cancel(self) -> None:
        self.cancel_event.set()
        self.pause_event.set()

    @property
    def is_paused(self) -> bool:
        return not self.pause_event.is_set()

    @property
    def should_stop(self) -> bool:
        return self.cancel_event.is_set() or self.stop_event.is_set()

    async def wait_if_paused(self) -> None:
        while not self.pause_event.is_set():
            if self.should_stop:
                raise asyncio.CancelledError("Stopped while paused.")
            try:
                await asyncio.wait_for(self.pause_event.wait(), timeout=0.5)
            except TimeoutError:
                continue
