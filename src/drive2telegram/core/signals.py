"""Graceful shutdown and signal handling across Windows and POSIX."""

from __future__ import annotations

import asyncio
import signal
from collections.abc import Callable

from drive2telegram.core.logging import get_logger

logger = get_logger("core.signals")


class ShutdownCoordinator:
    """Coordinates graceful shutdown on first Ctrl+C/SIGTERM and fast exit on second."""

    def __init__(self) -> None:
        self.stop_event = asyncio.Event()
        self.force_event = asyncio.Event()
        self._signal_count = 0
        self._callbacks: list[Callable[[], None]] = []
        self._installed = False
        self._prev_handlers: dict[int, object] = {}

    @property
    def is_stopping(self) -> bool:
        return self.stop_event.is_set()

    @property
    def is_forced(self) -> bool:
        return self.force_event.is_set()

    def register_callback(self, callback: Callable[[], None]) -> None:
        self._callbacks.append(callback)

    def request_shutdown(self, reason: str = "signal") -> None:
        self._signal_count += 1
        if self._signal_count == 1:
            logger.info("Graceful shutdown requested (%s).", reason)
            self.stop_event.set()
            for cb in list(self._callbacks):
                try:
                    cb()
                except Exception as exc:  # pragma: no cover - defensive
                    logger.warning("Shutdown callback failed: %s", exc)
        else:
            logger.warning("Forced shutdown requested (%s).", reason)
            self.force_event.set()

    def reset(self) -> None:
        self._signal_count = 0
        self.stop_event.clear()
        self.force_event.clear()

    def install(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        if self._installed:
            return
        signals_to_handle = [signal.SIGINT]
        if hasattr(signal, "SIGTERM"):
            signals_to_handle.append(signal.SIGTERM)
        if hasattr(signal, "SIGBREAK"):
            signals_to_handle.append(signal.SIGBREAK)

        def _handler(signum: int, _frame: object) -> None:
            sig_name = signal.Signals(signum).name
            if loop is not None and loop.is_running():
                loop.call_soon_threadsafe(self.request_shutdown, sig_name)
            else:
                self.request_shutdown(sig_name)

        for sig in signals_to_handle:
            try:
                self._prev_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, _handler)
            except (ValueError, OSError):
                # Not main thread or unsupported signal
                continue
        self._installed = True

    def uninstall(self) -> None:
        if not self._installed:
            return
        for sig, prev in self._prev_handlers.items():
            try:
                signal.signal(sig, prev)  # type: ignore[arg-type]
            except (ValueError, OSError):
                continue
        self._prev_handlers.clear()
        self._installed = False
