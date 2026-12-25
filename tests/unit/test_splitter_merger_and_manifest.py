"""Tests for lossless file splitting, reconstruction, manifests, and restore."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from drive2telegram.backup.manifest import BackupManifest, ManifestEntry
from drive2telegram.backup.merger import merge_parts_sync
from drive2telegram.backup.restore import RestoreManager
from drive2telegram.backup.splitter import SplitManifest, split_file_sync
from drive2telegram.core.exceptions import IntegrityError
from drive2telegram.utils.checksum import compute_sha256_sync


def test_split_and_merge_roundtrip(tmp_path: Path) -> None:
    src = tmp_path / "big.bin"
    payload = os.urandom(250_000)
    src.write_bytes(payload)

    parts_dir = tmp_path / "parts"
    part_paths, manifest = split_file_sync(src, parts_dir, part_size_bytes=100_000, destination_id="dest_1")
    assert len(part_paths) == 3
    assert manifest.part_count == 3

    manifest_file = parts_dir / "big.bin.manifest.json"
    reloaded = SplitManifest.load(manifest_file)
    assert reloaded.original_sha256 == manifest.original_sha256

    rebuilt = tmp_path / "rebuilt.bin"
    _, digest = merge_parts_sync(part_paths, rebuilt, manifest=reloaded)
    assert rebuilt.read_bytes() == payload
    assert digest == manifest.original_sha256

    # Tampering a part must fail integrity check
    tampered = bytearray(part_paths[1].read_bytes())
    tampered[0] ^= 0xFF
    part_paths[1].write_bytes(bytes(tampered))
    with pytest.raises(IntegrityError):
        merge_parts_sync(part_paths, tmp_path / "bad.bin", manifest=reloaded)


async def test_restore_from_standalone_manifest_with_split_file(tmp_path: Path) -> None:
    original = tmp_path / "source.dat"
    data = b"DRIVE2TELEGRAM_TEST_DATA_" * 5000
    original.write_bytes(data)
    sha = compute_sha256_sync(original)

    mid = len(data) // 2
    chunks = {101: data[:mid], 102: data[mid:]}

    fake_dl = AsyncMock()

    async def _download(*, peer_id: int, message_id: int, dest_path: Path, progress_cb=None) -> Path:
        dest_path.write_bytes(chunks[message_id])
        return dest_path

    fake_dl.download_message_document.side_effect = _download

    manifest = BackupManifest(
        job_id="job_r1",
        job_name="RestoreTest",
        entries=[
            ManifestEntry(
                gdrive_file_id="gd_1",
                filename="source.dat",
                relative_path="My Drive/Sub/source.dat",
                mime_type="application/octet-stream",
                file_size=len(data),
                source_modified_time="",
                sha256=sha,
                destination_id="dest_1",
                peer_id=-100999,
                message_ids=[101, 102],
                uploaded_at="2026-01-01T00:00:00Z",
                is_split=True,
                verification_status="FULL",
            )
        ],
    )
    mgr = RestoreManager(fake_dl, manifest_manager=AsyncMock())
    report = await mgr.restore_from_manifest(
        manifest,
        target_dir=tmp_path / "restored",
        temp_dir=tmp_path / "tmp_restore",
    )
    assert report.restored_count == 1
    assert report.failed_count == 0
    restored_file = tmp_path / "restored" / "My Drive" / "Sub" / "source.dat"
    assert restored_file.read_bytes() == data
