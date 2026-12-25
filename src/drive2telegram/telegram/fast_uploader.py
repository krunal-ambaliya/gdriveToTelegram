"""Optimized parallel-part MTProto uploader with standard fallback."""

from __future__ import annotations

import asyncio
import hashlib
import math
import random
from pathlib import Path

import aiofiles
from telethon import functions
from telethon.tl.types import InputFile, InputFileBig

from drive2telegram.core.constants import (
    TELEGRAM_BIG_FILE_THRESHOLD,
    TELEGRAM_MAX_UPLOAD_PART_BYTES,
)
from drive2telegram.core.logging import get_logger
from drive2telegram.telegram.client import ManagedTelegramClient, translate_telegram_error
from drive2telegram.telegram.uploader import (
    StandardTelegramUploader,
    UploadProgressCallback,
    UploadResult,
)

logger = get_logger("telegram.fast_uploader")


class FastTelegramUploader:
    """Uploads file parts concurrently using protocol-compliant MTProto requests.

    Uses bounded in-flight parts and falls back cleanly to StandardTelegramUploader
    if enabled and parallel uploading encounters an unsupported condition.
    """

    def __init__(
        self,
        tg_client: ManagedTelegramClient,
        *,
        parts_in_flight: int = 4,
        part_size: int = TELEGRAM_MAX_UPLOAD_PART_BYTES,
        standard_fallback: bool = True,
    ) -> None:
        self.tg_client = tg_client
        self.parts_in_flight = max(1, min(16, parts_in_flight))
        # Ensure protocol-compliant part size (divisor of 1024*1024, max 512 KiB)
        self.part_size = max(1024, min(TELEGRAM_MAX_UPLOAD_PART_BYTES, part_size))
        self.standard_fallback = standard_fallback
        self._standard = StandardTelegramUploader(tg_client)

    async def upload_file(
        self,
        *,
        peer_id: int,
        file_path: Path,
        filename: str | None = None,
        caption: str = "",
        topic_id: int | None = None,
        force_document: bool = True,
        progress_cb: UploadProgressCallback | None = None,
        parts_in_flight: int | None = None,
        stop_event: asyncio.Event | None = None,
    ) -> UploadResult:
        file_size = file_path.stat().st_size
        target_name = filename or file_path.name
        concurrency = max(1, min(16, parts_in_flight or self.parts_in_flight))

        if file_size == 0 or concurrency <= 1:
            return await self._standard.upload_file(
                peer_id=peer_id,
                file_path=file_path,
                filename=target_name,
                caption=caption,
                topic_id=topic_id,
                force_document=force_document,
                progress_cb=progress_cb,
            )

        try:
            input_file = await self._upload_parts_parallel(
                file_path=file_path,
                filename=target_name,
                file_size=file_size,
                concurrency=concurrency,
                progress_cb=progress_cb,
                stop_event=stop_event,
            )
            result = await self._standard.upload_file(
                peer_id=peer_id,
                file_path=file_path,
                filename=target_name,
                caption=caption,
                topic_id=topic_id,
                force_document=force_document,
                input_file=input_file,
            )
            result.used_fast_uploader = True
            return result
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if not self.standard_fallback:
                raise translate_telegram_error(exc, affected=target_name) from exc
            logger.warning(
                "Fast MTProto uploader failed for %s (%s); falling back to standard uploader.",
                target_name,
                exc,
            )
            return await self._standard.upload_file(
                peer_id=peer_id,
                file_path=file_path,
                filename=target_name,
                caption=caption,
                topic_id=topic_id,
                force_document=force_document,
                progress_cb=progress_cb,
            )

    async def _upload_parts_parallel(
        self,
        *,
        file_path: Path,
        filename: str,
        file_size: int,
        concurrency: int,
        progress_cb: UploadProgressCallback | None,
        stop_event: asyncio.Event | None,
    ) -> InputFile | InputFileBig:
        client = await self.tg_client.ensure_connected()
        is_big = file_size > TELEGRAM_BIG_FILE_THRESHOLD
        part_count = max(1, math.ceil(file_size / self.part_size))
        file_id = random.getrandbits(63)
        sem = asyncio.Semaphore(concurrency)
        progress_lock = asyncio.Lock()
        uploaded_bytes = 0
        md5_hash = None if is_big else hashlib.md5()

        if not is_big and md5_hash is not None:
            async with aiofiles.open(file_path, "rb") as handle:
                while chunk := await handle.read(1024 * 1024):
                    md5_hash.update(chunk)

        async def _send_part(part_index: int) -> None:
            nonlocal uploaded_bytes
            async with sem:
                if stop_event is not None and stop_event.is_set():
                    raise asyncio.CancelledError("Upload paused for shutdown.")
                offset = part_index * self.part_size
                async with aiofiles.open(file_path, "rb") as handle:
                    await handle.seek(offset)
                    data = await handle.read(self.part_size)

                attempts = 0
                while True:
                    try:
                        if is_big:
                            await client(
                                functions.upload.SaveBigFilePartRequest(
                                    file_id=file_id,
                                    file_part=part_index,
                                    file_total_parts=part_count,
                                    bytes=data,
                                )
                            )
                        else:
                            await client(
                                functions.upload.SaveFilePartRequest(
                                    file_id=file_id,
                                    file_part=part_index,
                                    bytes=data,
                                )
                            )
                        break
                    except Exception as exc:
                        attempts += 1
                        translated = translate_telegram_error(exc, affected=filename)
                        if not translated.temporary or attempts >= 4:
                            raise translated from exc
                        delay = translated.details.retry_after or min(30.0, 1.5**attempts)
                        await asyncio.sleep(delay)

                async with progress_lock:
                    uploaded_bytes += len(data)
                    if progress_cb is not None:
                        progress_cb(min(uploaded_bytes, file_size), file_size)

        await asyncio.gather(*(_send_part(idx) for idx in range(part_count)))

        if is_big:
            return InputFileBig(id=file_id, parts=part_count, name=filename)
        assert md5_hash is not None
        return InputFile(id=file_id, parts=part_count, name=filename, md5_checksum=md5_hash.hexdigest())
