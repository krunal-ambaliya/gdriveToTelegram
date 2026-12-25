"""Tests for state machine, adaptive concurrency, rate limiter, and workspace exports."""

from __future__ import annotations

from pathlib import Path

from drive2telegram.core.config import TransferConfig
from drive2telegram.core.constants import TransferState
from drive2telegram.engine.concurrency import AdaptiveConcurrencyController
from drive2telegram.engine.rate_limiter import CircuitBreaker, compute_backoff_delay
from drive2telegram.engine.state_machine import can_transition
from drive2telegram.google_drive.exporter import is_workspace_file, resolve_export_target
from drive2telegram.storage.temp_manager import TempStorageManager


def test_state_machine_transitions() -> None:
    assert can_transition(TransferState.QUEUED, TransferState.DOWNLOADING)
    assert can_transition(TransferState.DOWNLOADING, TransferState.DOWNLOADED)
    assert can_transition(TransferState.UPLOADED, TransferState.VERIFYING)
    assert can_transition(TransferState.VERIFYING, TransferState.VERIFIED)
    assert can_transition(TransferState.VERIFIED, TransferState.COMPLETED)
    assert not can_transition(TransferState.COMPLETED, TransferState.DOWNLOADING)
    assert not can_transition(TransferState.SKIPPED, TransferState.UPLOADING)


def test_adaptive_concurrency_and_backoff() -> None:
    cfg = TransferConfig(download_workers=4, upload_workers=2, download_segments=2, upload_parts_in_flight=4)
    ctrl = AdaptiveConcurrencyController(cfg)
    ctrl.record_error(is_rate_limit=True)
    assert ctrl.download_workers == 3
    assert ctrl.upload_workers == 1

    delay = compute_backoff_delay(2, initial_delay=1.0, max_delay=10.0)
    assert 4.0 <= delay <= 5.0

    ra_delay = compute_backoff_delay(0, retry_after=12.0, max_delay=300.0)
    assert 12.5 <= ra_delay <= 14.0

    cb = CircuitBreaker(threshold=2, reset_timeout=10.0)
    assert not cb.record_failure()
    assert cb.record_failure()
    assert cb.remaining_open_seconds() > 0
    cb.record_success()
    assert cb.remaining_open_seconds() == 0.0


def test_workspace_export_mapping() -> None:
    doc_mime = "application/vnd.google-apps.document"
    assert is_workspace_file(doc_mime)
    target = resolve_export_target("Quarterly Report", doc_mime)
    assert target is not None
    assert target.suggested_filename == "Quarterly Report.docx"

    pdf_target = resolve_export_target("Slides Deck", "application/vnd.google-apps.presentation", "pdf")
    assert pdf_target is not None
    assert pdf_target.suggested_filename == "Slides Deck.pdf"
    assert not is_workspace_file("application/pdf")


async def test_temp_storage_manager_reserve_release(tmp_path: Path) -> None:
    mgr = TempStorageManager(tmp_path / "temp", max_storage_gb=1.0, safety_reserve_bytes=0)
    await mgr.reserve("file1", 1024)
    assert mgr.reserved_bytes() == 1024
    await mgr.release("file1")
    assert mgr.reserved_bytes() == 0
