"""High-speed streaming and parallel HTTP Range downloader for Google Drive."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import aiofiles

from drive2telegram.core.constants import MIN_RANGE_DOWNLOAD_BYTES
from drive2telegram.core.exceptions import GoogleDriveAPIError, IntegrityError, NetworkError
from drive2telegram.core.logging import get_logger
from drive2telegram.google_drive.client import GoogleDriveClient
from drive2telegram.utils.checksum import compute_hashes
from drive2telegram.utils.filesystem import preallocate_file

logger = get_logger("google_drive.downloader")

ProgressCallback = Callable[[int, int], None]


@dataclass
class DownloadResult:
    path: Path
    size_bytes: int
    sha256: str
    md5: str
    used_parallel_ranges: bool = False


class GoogleDriveDownloader:
    """Downloads files using parallel byte ranges when supported, with streaming fallback."""

    def __init__(
        self,
        client: GoogleDriveClient,
        *,
        chunk_bytes: int = 8 * 1024 * 1024,
        segments: int = 2,
    ) -> None:
        self.client = client
        self.chunk_bytes = max(256 * 1024, chunk_bytes)
        self.segments = max(1, segments)

    async def probe_range_support(self, file_id: str, resource_key: str = "") -> bool:
        """Verify whether the remote file supports HTTP Range requests."""
        resp = None
        try:
            resp = await self.client.open_download_response(
                file_id,
                range_header="bytes=0-0",
                resource_key=resource_key,
            )
            return resp.status == 206 or "bytes" in str(resp.headers.get("Accept-Ranges", "")).lower()
        except Exception:
            return False
        finally:
            if resp is not None:
                resp.close()

    async def download_file(
        self,
        *,
        file_id: str,
        dest_path: Path,
        expected_size: int = 0,
        resource_key: str = "",
        export_mime_type: str | None = None,
        progress_cb: ProgressCallback | None = None,
        stop_event: asyncio.Event | None = None,
        segments: int | None = None,
    ) -> DownloadResult:
        """Download a file with resume support and optional parallel range fetching."""
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        num_segments = max(1, segments if segments is not None else self.segments)
        can_use_ranges = (
            not export_mime_type
            and expected_size >= MIN_RANGE_DOWNLOAD_BYTES
            and num_segments > 1
        )
        if can_use_ranges:
            supported = await self.probe_range_support(file_id, resource_key=resource_key)
            if supported:
                try:
                    return await self._download_parallel_ranges(
                        file_id=file_id,
                        dest_path=dest_path,
                        expected_size=expected_size,
                        resource_key=resource_key,
                        num_segments=num_segments,
                        progress_cb=progress_cb,
                        stop_event=stop_event,
                    )
                except (GoogleDriveAPIError, NetworkError) as exc:
                    logger.warning("Parallel range download fallback for %s: %s", file_id, exc)

        return await self._download_streaming(
            file_id=file_id,
            dest_path=dest_path,
            expected_size=expected_size,
            resource_key=resource_key,
            export_mime_type=export_mime_type,
            progress_cb=progress_cb,
            stop_event=stop_event,
        )

    async def _download_streaming(
        self,
        *,
        file_id: str,
        dest_path: Path,
        expected_size: int,
        resource_key: str,
        export_mime_type: str | None,
        progress_cb: ProgressCallback | None,
        stop_event: asyncio.Event | None,
    ) -> DownloadResult:
        existing_size = dest_path.stat().st_size if dest_path.exists() and not export_mime_type else 0
        if expected_size > 0 and existing_size > expected_size:
            dest_path.unlink(missing_ok=True)
            existing_size = 0

        range_header = f"bytes={existing_size}-" if existing_size > 0 and not export_mime_type else None
        resp = await self.client.open_download_response(
            file_id,
            range_header=range_header,
            resource_key=resource_key,
            export_mime_type=export_mime_type,
        )
        try:
            if existing_size > 0 and resp.status == 200:
                # Server ignored Range header; restart cleanly
                existing_size = 0
                mode = "wb"
            elif existing_size > 0 and resp.status == 206:
                mode = "ab"
            else:
                existing_size = 0
                mode = "wb"

            downloaded = existing_size
            read_size = min(self.chunk_bytes, 1024 * 1024)
            async with aiofiles.open(dest_path, mode) as handle:
                async for chunk in resp.content.iter_chunked(read_size):
                    if stop_event is not None and stop_event.is_set():
                        raise asyncio.CancelledError("Download paused for shutdown.")
                    await handle.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb is not None:
                        progress_cb(downloaded, expected_size or downloaded)
        finally:
            resp.close()

        actual_size = dest_path.stat().st_size
        if expected_size > 0 and not export_mime_type and actual_size != expected_size:
            raise IntegrityError(
                "Downloaded file size does not match Google Drive metadata.",
                code="D2T-7001",
                reason=f"Expected {expected_size} bytes, got {actual_size} bytes",
                affected=dest_path.name,
                recovery="Download will be retried automatically.",
            )

        sha256, md5 = await compute_hashes(dest_path)
        return DownloadResult(
            path=dest_path,
            size_bytes=actual_size,
            sha256=sha256,
            md5=md5,
            used_parallel_ranges=False,
        )

    async def _download_parallel_ranges(
        self,
        *,
        file_id: str,
        dest_path: Path,
        expected_size: int,
        resource_key: str,
        num_segments: int,
        progress_cb: ProgressCallback | None,
        stop_event: asyncio.Event | None,
    ) -> DownloadResult:
        if not dest_path.exists() or dest_path.stat().st_size != expected_size:
            await asyncio.to_thread(preallocate_file, dest_path, expected_size)

        seg_size = (expected_size + num_segments - 1) // num_segments
        ranges: list[tuple[int, int]] = []
        for idx in range(num_segments):
            start = idx * seg_size
            if start >= expected_size:
                break
            end = min(expected_size - 1, start + seg_size - 1)
            ranges.append((start, end))

        downloaded_total = 0
        progress_lock = asyncio.Lock()

        async def _fetch_range(start: int, end: int) -> None:
            nonlocal downloaded_total
            attempts = 0
            pos = start
            while pos <= end:
                if stop_event is not None and stop_event.is_set():
                    raise asyncio.CancelledError("Download paused for shutdown.")
                resp = None
                try:
                    resp = await self.client.open_download_response(
                        file_id,
                        range_header=f"bytes={pos}-{end}",
                        resource_key=resource_key,
                    )
                    if resp.status != 206:
                        raise GoogleDriveAPIError(
                            "Server did not honor byte-range request.",
                            code="D2T-2106",
                            temporary=True,
                        )
                    async with aiofiles.open(dest_path, "r+b") as handle:
                        await handle.seek(pos)
                        async for chunk in resp.content.iter_chunked(min(self.chunk_bytes, 1024 * 1024)):
                            if stop_event is not None and stop_event.is_set():
                                raise asyncio.CancelledError("Download paused for shutdown.")
                            await handle.write(chunk)
                            pos += len(chunk)
                            async with progress_lock:
                                downloaded_total += len(chunk)
                                if progress_cb is not None:
                                    progress_cb(downloaded_total, expected_size)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    attempts += 1
                    if attempts >= 3:
                        raise
                    await asyncio.sleep(min(10.0, 1.5**attempts))
                finally:
                    if resp is not None:
                        resp.close()

        await asyncio.gather(*(_fetch_range(s, e) for s, e in ranges))

        actual_size = dest_path.stat().st_size
        if actual_size != expected_size:
            raise IntegrityError(
                "Parallel range download produced unexpected file size.",
                code="D2T-7001",
                reason=f"Expected {expected_size} bytes, got {actual_size} bytes",
                affected=dest_path.name,
            )

        sha256, md5 = await compute_hashes(dest_path)
        return DownloadResult(
            path=dest_path,
            size_bytes=actual_size,
            sha256=sha256,
            md5=md5,
            used_parallel_ranges=True,
        )
