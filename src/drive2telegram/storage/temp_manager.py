"""Bounded temporary-storage manager with disk-space safety and cleanup."""

from __future__ import annotations

import asyncio
from pathlib import Path

from drive2telegram.core.exceptions import DiskError
from drive2telegram.core.logging import get_logger
from drive2telegram.utils.filesystem import get_directory_size, get_disk_usage, sanitize_filename

logger = get_logger("storage.temp_manager")


class TempStorageManager:
    """Tracks disk reservations so downloads pause safely before filling the disk."""

    def __init__(self, temp_dir: Path, max_storage_gb: float = 10.0, safety_reserve_bytes: int = 256 * 1024 * 1024) -> None:
        self.temp_dir = Path(temp_dir)
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.max_storage_bytes = int(max_storage_gb * 1024**3)
        self.safety_reserve_bytes = safety_reserve_bytes
        self._reserved: dict[str, int] = {}
        self._cond = asyncio.Condition()

    def path_for(self, file_id: str, filename: str) -> Path:
        safe = sanitize_filename(filename)
        subdir = self.temp_dir / file_id
        subdir.mkdir(parents=True, exist_ok=True)
        return subdir / safe

    def current_usage_bytes(self) -> int:
        return get_directory_size(self.temp_dir)

    def reserved_bytes(self) -> int:
        return sum(self._reserved.values())

    def free_disk_bytes(self) -> int:
        _total, _used, free = get_disk_usage(self.temp_dir)
        return free

    def can_allocate(self, size_bytes: int) -> bool:
        needed = max(0, size_bytes)
        if needed > self.max_storage_bytes:
            return False
        used = self.current_usage_bytes() + self.reserved_bytes()
        if used + needed > self.max_storage_bytes:
            return False
        free = self.free_disk_bytes()
        return free - needed >= self.safety_reserve_bytes

    async def reserve(self, key: str, size_bytes: int, stop_event: asyncio.Event | None = None) -> None:
        """Reserve temporary space, waiting for uploads to free space if bounded limit is hit."""
        needed = max(0, size_bytes)
        if needed > self.max_storage_bytes:
            raise DiskError(
                "File requires more temporary storage than max_temp_storage_gb allows.",
                code="D2T-5004",
                reason=f"Required {needed} bytes > limit {self.max_storage_bytes} bytes",
                affected=key,
                recovery="Increase max_temp_storage_gb in config.toml or enable splitting.",
            )
        async with self._cond:
            while not self.can_allocate(needed):
                if stop_event is not None and stop_event.is_set():
                    raise asyncio.CancelledError("Shutdown requested while waiting for temp storage.")
                free = self.free_disk_bytes()
                if free - needed < self.safety_reserve_bytes and not self._reserved:
                    raise DiskError(
                        "Insufficient free disk space to start download safely.",
                        code="D2T-5001",
                        reason=f"Free {free} bytes, need {needed + self.safety_reserve_bytes} bytes",
                        affected=key,
                        recovery="Free disk space or choose a different temp_directory.",
                    )
                try:
                    await asyncio.wait_for(self._cond.wait(), timeout=2.0)
                except TimeoutError:
                    continue
            self._reserved[key] = needed

    async def release(self, key: str) -> None:
        async with self._cond:
            self._reserved.pop(key, None)
            self._cond.notify_all()

    async def cleanup_file(self, path: Path | None, key: str | None = None) -> None:
        if path is not None:
            try:
                if path.exists():
                    path.unlink(missing_ok=True)
                parent = path.parent
                if parent != self.temp_dir and parent.exists() and not any(parent.iterdir()):
                    parent.rmdir()
            except OSError as exc:
                logger.warning("Failed to remove temp file %s: %s", path, exc)
        if key is not None:
            await self.release(key)

    async def cleanup_dir(self, subdir: Path) -> None:
        if not subdir.exists():
            return
        for item in sorted(subdir.rglob("*"), reverse=True):
            try:
                if item.is_file():
                    item.unlink(missing_ok=True)
                elif item.is_dir():
                    item.rmdir()
            except OSError as exc:
                logger.warning("Temp cleanup error for %s: %s", item, exc)
        async with self._cond:
            self._cond.notify_all()
