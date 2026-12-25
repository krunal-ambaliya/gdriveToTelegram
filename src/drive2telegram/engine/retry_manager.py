"""Bounded retry manager with persistent cooldown scheduling."""

from __future__ import annotations

import time
from dataclasses import dataclass

from drive2telegram.core.config import NetworkConfig
from drive2telegram.core.exceptions import D2TError, classify_exception
from drive2telegram.engine.rate_limiter import compute_backoff_delay
from drive2telegram.storage.repositories import TransferRepository


@dataclass
class RetryDecision:
    should_retry: bool
    delay_seconds: float
    error: D2TError


class RetryManager:
    """Decides whether failed operations should be retried and persists long cooldowns."""

    def __init__(self, network_config: NetworkConfig, repo: TransferRepository) -> None:
        self.network_config = network_config
        self.repo = repo

    async def evaluate(
        self,
        *,
        file_id: str | None,
        scope: str,
        exc: BaseException,
        attempt: int,
    ) -> RetryDecision:
        err = classify_exception(exc)
        if not err.temporary or attempt >= self.network_config.max_retries:
            return RetryDecision(should_retry=False, delay_seconds=0.0, error=err)

        delay = compute_backoff_delay(
            attempt,
            initial_delay=self.network_config.initial_retry_delay,
            max_delay=self.network_config.max_retry_delay,
            retry_after=err.details.retry_after,
        )
        if delay >= 10.0:
            await self.repo.schedule_retry(
                file_id=file_id,
                scope=scope,
                error_code=err.code,
                reason=err.details.problem,
                attempt=attempt + 1,
                next_retry_at=time.time() + delay,
            )
        return RetryDecision(should_retry=True, delay_seconds=delay, error=err)
