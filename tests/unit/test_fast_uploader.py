"""Tests for parallel multi-sender FastTelegramUploader."""

from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from telethon import functions
from telethon.network import MTProtoSender
from telethon.tl.types import InputFile, InputFileBig

from drive2telegram.telegram.fast_uploader import FastTelegramUploader


async def test_fast_uploader_small_file_single_pass_md5(tmp_path: Path) -> None:
    payload = b"ABCD" * 300_000  # ~1.2 MB (> 512 KiB -> 3 parts, <= 10 MB -> InputFile)
    fpath = tmp_path / "small.bin"
    fpath.write_bytes(payload)

    received: dict[int, bytes] = {}
    fake_sender = MagicMock(spec=MTProtoSender)

    async def _send(req):
        assert isinstance(req, functions.upload.SaveFilePartRequest)
        received[req.file_part] = req.bytes
        return True

    fake_sender.send = AsyncMock(side_effect=_send)
    fake_sender.disconnect = AsyncMock()

    fake_tg = MagicMock()
    fake_client = MagicMock()
    fake_client.session.dc_id = 5
    fake_tg.ensure_connected = AsyncMock(return_value=fake_client)

    uploader = FastTelegramUploader(fake_tg, parts_in_flight=2, standard_fallback=False)
    progress_calls: list[tuple[int, int]] = []

    with patch("drive2telegram.telegram.fast_uploader._create_parallel_sender", new=AsyncMock(return_value=fake_sender)):
        result = await uploader._upload_parts_parallel(
            file_path=fpath,
            filename="small.bin",
            file_size=len(payload),
            concurrency=2,
            progress_cb=lambda cur, tot: progress_calls.append((cur, tot)),
            stop_event=None,
        )

    assert isinstance(result, InputFile)
    assert result.parts == 3
    assert result.md5_checksum == hashlib.md5(payload).hexdigest()
    assert b"".join(received[i] for i in sorted(received)) == payload
    assert progress_calls[-1] == (len(payload), len(payload))


async def test_fast_uploader_big_file_uses_big_part_request(tmp_path: Path) -> None:
    size = 11 * 1024 * 1024  # 11 MiB -> InputFileBig
    fpath = tmp_path / "big.bin"
    fpath.write_bytes(b"\x01" * size)

    received_parts: set[int] = set()

    async def _fake_client(req):
        assert isinstance(req, functions.upload.SaveBigFilePartRequest)
        received_parts.add(req.file_part)
        return True

    fake_tg = MagicMock()
    # Simple callable without _get_dc falls back to main client callable
    fake_tg.ensure_connected = AsyncMock(return_value=_fake_client)

    uploader = FastTelegramUploader(fake_tg, parts_in_flight=4, standard_fallback=False)
    result = await uploader._upload_parts_parallel(
        file_path=fpath,
        filename="big.bin",
        file_size=size,
        concurrency=4,
        progress_cb=None,
        stop_event=None,
    )
    assert isinstance(result, InputFileBig)
    assert result.parts == 22
    assert len(received_parts) == 22
