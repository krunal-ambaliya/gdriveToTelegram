"""Shared rate-limit coordination, cooldown tracking, and circuit breaker."""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass

from drive2telegram.core.logging import get_logger

logger = get_logger("engine.rate_limiter")


def compute_backoff_delay(
    attempt: int,
    *,
    initial_delay: float = 2.0,
    max_delay: float = 300.0,
    retry_after: float | None = None,
) -> float:
    """Compute bounded exponential backoff with randomized jitter."""
    if retry_after is not None and retry_after > 0:
        return min(max_delay, retry_after) + random.uniform(0.5, 2.0)
    base = min(max_delay, initial_delay * (2 ** max(0, attempt)))
    jitter = random.uniform(0.0, base * 0.25)
    return min(max_delay, base + jitter)


@dataclass
class CircuitBreaker:
    threshold: int = 5
    reset_timeout: float = 60.0
    failure_count: int = 0
    opened_at: float | None = None

    def record_success(self) -> None:
        self.failure_count = 0
        self.opened_at = None

    def record_failure(self) -> bool:
        self.failure_count += 1
        if self.failure_count >= self.threshold:
            self.opened_at = time.monotonic()
            return True
        return False

    def remaining_open_seconds(self) -> float:
        if self.opened_at is None:
            return 0.0
        elapsed = time.monotonic() - self.opened_at
        remaining = self.reset_timeout - elapsed
        if remaining <= 0:
            self.opened_at = None
            self.failure_count = max(0, self.threshold - 1)
            return 0.0
        return remaining


class RateLimitCoordinator:
    """Coordinates shared cooldowns across all Google Drive and Telegram workers."""

    def __init__(self, circuit_threshold: int = 5) -> None:
        self._cooldown_until: dict[str, float] = {}
        self._lock = asyncio.Lock()
        self.breakers: dict[str, CircuitBreaker] = {
            "google": CircuitBreaker(threshold=circuit_threshold),
            "telegram": CircuitBreaker(threshold=circuit_threshold),
        }

    async def set_cooldown(self, service: str, seconds: float) -> float:
        target = time.time() + max(0.0, seconds)
        async with self._lock:
            existing = self._cooldown_until.get(service, 0.0)
            self._cooldown_until[service] = max(existing, target)
            logger.warning("Cooldown set for %s: %.1fs", service, max(0.0, self._cooldown_until[service] - time.time()))
            return self._cooldown_until[service]

    def remaining_cooldown(self, service: str) -> float:
        wall_wait = max(0.0, self._cooldown_until.get(service, 0.0) - time.time())
        breaker = self.breakers.get(service)
        cb_wait = breaker.remaining_open_seconds() if breaker else 0.0
        return max(wall_wait, cb_wait)

    async def wait_if_limited(self, service: str, stop_event: asyncio.Event | None = None) -> None:
        while True:
            wait = self.remaining_cooldown(service)
            if wait <= 0.05:
                return
            if stop_event is not None and stop_event.is_set():
                raise asyncio.CancelledError("Shutdown requested during rate-limit cooldown.")
            await asyncio.sleep(min(wait, 1.0))

    def record_success(self, service: str) -> None:
        breaker = self.breakers.get(service)
        if breaker:
            breaker.record_success()

    def record_failure(self, service: str) -> bool:
        breaker = self.breakers.get(service)
        if breaker:
            return breaker.record_failure()
        return False
