"""Optimized parallel multi-connection MTProto uploader with standard fallback."""

from __future__ import annotations

import asyncio
import hashlib
import math
import random
from pathlib import Path
from typing import Any

from telethon import TelegramClient, functions
from telethon.network import MTProtoSender
from telethon.tl.alltlobjects import LAYER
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

MAX_PARALLEL_SENDERS = 8


async def _create_parallel_sender(client: TelegramClient, dc_id: int) -> MTProtoSender:
    """Open an additional MTProto TCP sender sharing the session's auth key."""
    dc = await client._get_dc(dc_id)
    sender = MTProtoSender(client.session.auth_key, loggers=client._log)
    await sender.connect(
        client._connection(
            dc.ip_address,
            dc.port,
            dc.id,
            loggers=client._log,
            proxy=client._proxy,
            local_addr=client._local_addr,
        )
    )
    init_req = functions.InitConnectionRequest(
        api_id=client._init_request.api_id,
        device_model=client._init_request.device_model,
        system_version=client._init_request.system_version,
        app_version=client._init_request.app_version,
        lang_code=client._init_request.lang_code,
        system_lang_code=client._init_request.system_lang_code,
        lang_pack=client._init_request.lang_pack,
        query=functions.help.GetConfigRequest(),
    )
    await sender.send(functions.InvokeWithLayerRequest(LAYER, init_req))
    return sender


async def _close_senders(senders: list[MTProtoSender]) -> None:
    for sender in senders:
        try:
            await sender.disconnect()
        except Exception as exc:
            logger.debug("Ignoring sender disconnect error: %s", exc)


class FastTelegramUploader:
    """Uploads file parts concurrently across multiple MTProto TCP connections.

    Reads sequentially from a single file handle into a bounded queue and sends
    512 KiB protocol-compliant parts across a pool of MTProtoSender connections.
    Falls back cleanly to the main client connection or StandardTelegramUploader.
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

    async def _build_sender_pool(
        self,
        client: TelegramClient,
        part_count: int,
        concurrency: int,
    ) -> tuple[list[Any], list[MTProtoSender]]:
        """Create dedicated TCP senders for parallel upload; returns (callables, owned_senders)."""
        target_count = max(1, min(MAX_PARALLEL_SENDERS, concurrency, part_count))
        if target_count <= 1 or not hasattr(client, "_get_dc") or not hasattr(client, "_init_request"):
            return [client for _ in range(min(concurrency, part_count))], []

        dc_id = int(client.session.dc_id)
        owned: list[MTProtoSender] = []
        try:
            created = await asyncio.gather(
                *(_create_parallel_sender(client, dc_id) for _ in range(target_count)),
                return_exceptions=True,
            )
            for item in created:
                if isinstance(item, MTProtoSender):
                    owned.append(item)
                else:
                    logger.debug("Parallel MTProto sender init failed: %s", item)
        except Exception as exc:
            logger.debug("Failed to build parallel sender pool: %s", exc)

        if not owned:
            return [client for _ in range(min(concurrency, part_count))], []

        logger.info("FastTelegramUploader using %d parallel MTProto connections (DC %d)", len(owned), dc_id)
        return [sender.send for sender in owned], owned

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
        md5_hash = None if is_big else hashlib.md5()

        senders, owned_senders = await self._build_sender_pool(client, part_count, concurrency)
        worker_count = len(senders)
        # Bound memory to at most 2 parts buffered per sender (~1 MiB per worker)
        part_queue: asyncio.Queue[tuple[int, bytes] | None] = asyncio.Queue(
            maxsize=max(2, worker_count * 2)
        )
        progress_lock = asyncio.Lock()
        uploaded_bytes = 0
        first_error: BaseException | None = None
        abort_event = asyncio.Event()

        async def _reader() -> None:
            nonlocal first_error
            try:
                with open(file_path, "rb") as handle:
                    for part_index in range(part_count):
                        if abort_event.is_set():
                            return
                        if stop_event is not None and stop_event.is_set():
                            raise asyncio.CancelledError("Upload paused for shutdown.")
                        data = await asyncio.to_thread(handle.read, self.part_size)
                        if not data:
                            break
                        if md5_hash is not None:
                            md5_hash.update(data)
                        await part_queue.put((part_index, data))
            except BaseException as exc:
                first_error = exc
                abort_event.set()
            finally:
                for _ in range(worker_count):
                    await part_queue.put(None)

        async def _worker(send_fn: Any) -> None:
            nonlocal uploaded_bytes, first_error
            while True:
                item = await part_queue.get()
                if item is None:
                    part_queue.task_done()
                    return
                part_index, data = item
                try:
                    if abort_event.is_set():
                        continue
                    if stop_event is not None and stop_event.is_set():
                        raise asyncio.CancelledError("Upload paused for shutdown.")

                    req = (
                        functions.upload.SaveBigFilePartRequest(
                            file_id=file_id,
                            file_part=part_index,
                            file_total_parts=part_count,
                            bytes=data,
                        )
                        if is_big
                        else functions.upload.SaveFilePartRequest(
                            file_id=file_id,
                            file_part=part_index,
                            bytes=data,
                        )
                    )
                    attempts = 0
                    while True:
                        try:
                            await send_fn(req)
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
                except BaseException as exc:
                    if first_error is None:
                        first_error = exc
                    abort_event.set()
                finally:
                    part_queue.task_done()

        try:
            reader_task = asyncio.create_task(_reader())
            worker_tasks = [asyncio.create_task(_worker(s)) for s in senders]
            await asyncio.gather(reader_task, *worker_tasks)
        finally:
            if owned_senders:
                await _close_senders(owned_senders)

        if first_error is not None:
            raise first_error

        if is_big:
            return InputFileBig(id=file_id, parts=part_count, name=filename)
        assert md5_hash is not None
        return InputFile(id=file_id, parts=part_count, name=filename, md5_checksum=md5_hash.hexdigest())
