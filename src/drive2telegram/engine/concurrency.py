"""Adaptive concurrency controller bounded by resource and API safety limits."""

from __future__ import annotations

import time
from dataclasses import dataclass

import psutil

from drive2telegram.core.config import TransferConfig
from drive2telegram.core.constants import (
    MAX_DOWNLOAD_SEGMENTS,
    MAX_DOWNLOAD_WORKERS,
    MAX_UPLOAD_PARTS_IN_FLIGHT,
    MAX_UPLOAD_WORKERS,
)
from drive2telegram.core.logging import get_logger

logger = get_logger("engine.concurrency")


@dataclass
class ConcurrencySnapshot:
    download_workers: int
    upload_workers: int
    download_segments: int
    upload_parts_in_flight: int
    cpu_percent: float = 0.0
    memory_percent: float = 0.0


class AdaptiveConcurrencyController:
    """Gradually scales workers up when stable and backs off under pressure."""

    def __init__(self, config: TransferConfig) -> None:
        self.enabled = config.adaptive_concurrency
        self.min_dl = 1
        self.min_ul = 1
        self.max_dl = min(MAX_DOWNLOAD_WORKERS, max(1, config.download_workers * 2))
        self.max_ul = min(MAX_UPLOAD_WORKERS, max(1, config.upload_workers * 2))
        self.max_seg = min(MAX_DOWNLOAD_SEGMENTS, max(1, config.download_segments * 2))
        self.max_parts = min(MAX_UPLOAD_PARTS_IN_FLIGHT, max(1, config.upload_parts_in_flight * 2))

        self.download_workers = max(1, min(config.download_workers, MAX_DOWNLOAD_WORKERS))
        self.upload_workers = max(1, min(config.upload_workers, MAX_UPLOAD_WORKERS))
        self.download_segments = max(1, min(config.download_segments, MAX_DOWNLOAD_SEGMENTS))
        self.upload_parts_in_flight = max(1, min(config.upload_parts_in_flight, MAX_UPLOAD_PARTS_IN_FLIGHT))

        self._last_adjust = time.monotonic()
        self._last_rate_limit = 0.0
        self._consecutive_ok = 0
        self._recent_errors = 0

    def record_success(self) -> None:
        self._consecutive_ok += 1
        self._recent_errors = max(0, self._recent_errors - 1)

    def record_error(self, *, is_rate_limit: bool = False) -> None:
        self._consecutive_ok = 0
        self._recent_errors += 1
        if is_rate_limit:
            self._last_rate_limit = time.monotonic()
            self.scale_down(reason="rate_limit")

    def scale_down(self, reason: str = "pressure") -> None:
        if not self.enabled:
            return
        prev = (self.download_workers, self.upload_workers)
        if reason in ("rate_limit", "memory"):
            self.download_workers = max(self.min_dl, self.download_workers - 1)
            self.upload_workers = max(self.min_ul, self.upload_workers - 1)
            self.download_segments = max(1, self.download_segments - 1)
            self.upload_parts_in_flight = max(1, self.upload_parts_in_flight - 1)
        else:
            self.download_workers = max(self.min_dl, self.download_workers - 1)
        if (self.download_workers, self.upload_workers) != prev:
            logger.info(
                "Adaptive concurrency scaled down (%s): dl=%d ul=%d seg=%d parts=%d",
                reason,
                self.download_workers,
                self.upload_workers,
                self.download_segments,
                self.upload_parts_in_flight,
            )

    def tick(self) -> ConcurrencySnapshot:
        cpu = psutil.cpu_percent(interval=None)
        mem = psutil.virtual_memory().percent
        now = time.monotonic()

        if self.enabled and (now - self._last_adjust) >= 10.0:
            self._last_adjust = now
            if mem >= 85.0:
                self.scale_down(reason="memory")
            elif self._recent_errors >= 3:
                self.scale_down(reason="errors")
                self._recent_errors = 0
            elif (
                self._consecutive_ok >= 5
                and mem < 75.0
                and cpu < 85.0
                and (now - self._last_rate_limit) > 60.0
            ):
                if self.download_workers < self.max_dl:
                    self.download_workers += 1
                if self.upload_workers < self.max_ul:
                    self.upload_workers += 1
                self._consecutive_ok = 0

        return ConcurrencySnapshot(
            download_workers=self.download_workers,
            upload_workers=self.upload_workers,
            download_segments=self.download_segments,
            upload_parts_in_flight=self.upload_parts_in_flight,
            cpu_percent=cpu,
            memory_percent=mem,
        )
