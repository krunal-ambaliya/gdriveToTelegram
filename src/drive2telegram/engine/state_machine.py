"""Validated transfer state machine matching PRD Section 18."""

from __future__ import annotations

from drive2telegram.core.constants import TransferState

VALID_TRANSITIONS: dict[TransferState, frozenset[TransferState]] = {
    TransferState.DISCOVERED: frozenset(
        {TransferState.QUEUED, TransferState.SKIPPED, TransferState.CANCELLED}
    ),
    TransferState.QUEUED: frozenset(
        {
            TransferState.DOWNLOADING,
            TransferState.PAUSED,
            TransferState.SKIPPED,
            TransferState.CANCELLED,
            TransferState.AUTH_REQUIRED,
        }
    ),
    TransferState.DOWNLOADING: frozenset(
        {
            TransferState.DOWNLOADED,
            TransferState.PAUSED,
            TransferState.RETRY_WAIT,
            TransferState.RATE_LIMITED,
            TransferState.AUTH_REQUIRED,
            TransferState.FAILED,
            TransferState.CANCELLED,
        }
    ),
    TransferState.DOWNLOADED: frozenset(
        {
            TransferState.SPLITTING,
            TransferState.UPLOAD_QUEUED,
            TransferState.PAUSED,
            TransferState.CANCELLED,
        }
    ),
    TransferState.SPLITTING: frozenset(
        {
            TransferState.UPLOAD_QUEUED,
            TransferState.FAILED,
            TransferState.CANCELLED,
        }
    ),
    TransferState.UPLOAD_QUEUED: frozenset(
        {
            TransferState.UPLOADING,
            TransferState.PAUSED,
            TransferState.RATE_LIMITED,
            TransferState.AUTH_REQUIRED,
            TransferState.CANCELLED,
        }
    ),
    TransferState.UPLOADING: frozenset(
        {
            TransferState.UPLOADED,
            TransferState.PAUSED,
            TransferState.RETRY_WAIT,
            TransferState.RATE_LIMITED,
            TransferState.AUTH_REQUIRED,
            TransferState.FAILED,
            TransferState.CANCELLED,
        }
    ),
    TransferState.UPLOADED: frozenset(
        {TransferState.VERIFYING, TransferState.COMPLETED, TransferState.FAILED}
    ),
    TransferState.VERIFYING: frozenset(
        {TransferState.VERIFIED, TransferState.FAILED, TransferState.RETRY_WAIT}
    ),
    TransferState.VERIFIED: frozenset({TransferState.COMPLETED}),
    TransferState.COMPLETED: frozenset(),
    TransferState.PAUSED: frozenset(
        {TransferState.QUEUED, TransferState.UPLOAD_QUEUED, TransferState.CANCELLED}
    ),
    TransferState.RETRY_WAIT: frozenset(
        {
            TransferState.QUEUED,
            TransferState.DOWNLOADING,
            TransferState.UPLOAD_QUEUED,
            TransferState.UPLOADING,
            TransferState.PAUSED,
            TransferState.FAILED,
            TransferState.CANCELLED,
        }
    ),
    TransferState.RATE_LIMITED: frozenset(
        {
            TransferState.QUEUED,
            TransferState.DOWNLOADING,
            TransferState.UPLOAD_QUEUED,
            TransferState.UPLOADING,
            TransferState.PAUSED,
            TransferState.CANCELLED,
        }
    ),
    TransferState.AUTH_REQUIRED: frozenset(
        {TransferState.QUEUED, TransferState.UPLOAD_QUEUED, TransferState.CANCELLED}
    ),
    TransferState.FAILED: frozenset(
        {TransferState.QUEUED, TransferState.UPLOAD_QUEUED, TransferState.CANCELLED}
    ),
    TransferState.CANCELLED: frozenset({TransferState.QUEUED}),
    TransferState.SKIPPED: frozenset(),
}


def can_transition(current: TransferState, target: TransferState) -> bool:
    if current == target:
        return True
    return target in VALID_TRANSITIONS.get(current, frozenset())


def assert_transition(current: TransferState, target: TransferState) -> None:
    if not can_transition(current, target):
        raise ValueError(f"Invalid transfer state transition: {current.value} -> {target.value}")
