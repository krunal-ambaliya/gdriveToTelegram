"""Lossless reconstruction and verification of split backup files."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

from drive2telegram.backup.splitter import SplitManifest
from drive2telegram.core.exceptions import IntegrityError


def merge_parts_sync(
    part_paths: list[Path],
    output_path: Path,
    *,
    manifest: SplitManifest | None = None,
    chunk_bytes: int = 4 * 1024 * 1024,
) -> tuple[Path, str]:
    """Reconstruct an original file from ordered parts and verify SHA-256 checksums."""
    if not part_paths:
        raise IntegrityError(
            "No split parts provided for reconstruction.",
            code="D2T-7003",
            affected=output_path.name,
        )
    if manifest is not None and len(part_paths) != manifest.part_count:
        raise IntegrityError(
            "Split part count does not match manifest.",
            code="D2T-7003",
            reason=f"Expected {manifest.part_count} parts, got {len(part_paths)}",
            affected=output_path.name,
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    full_sha = hashlib.sha256()
    total_written = 0

    try:
        with open(output_path, "wb") as dst:
            for idx, ppath in enumerate(part_paths):
                if not ppath.exists():
                    raise IntegrityError(
                        f"Missing split part: {ppath.name}",
                        code="D2T-7003",
                        affected=ppath.name,
                    )
                part_sha = hashlib.sha256()
                part_len = 0
                with open(ppath, "rb") as src:
                    while chunk := src.read(chunk_bytes):
                        dst.write(chunk)
                        part_sha.update(chunk)
                        full_sha.update(chunk)
                        part_len += len(chunk)
                total_written += part_len

                if manifest is not None:
                    expected_part = manifest.parts[idx]
                    if part_len != expected_part.size_bytes:
                        raise IntegrityError(
                            f"Split part {expected_part.filename} size mismatch.",
                            code="D2T-7004",
                            reason=f"Expected {expected_part.size_bytes}, got {part_len}",
                            affected=expected_part.filename,
                        )
                    if expected_part.sha256 and part_sha.hexdigest() != expected_part.sha256:
                        raise IntegrityError(
                            f"Split part {expected_part.filename} checksum mismatch.",
                            code="D2T-7004",
                            affected=expected_part.filename,
                        )

        digest = full_sha.hexdigest()
        if manifest is not None:
            if total_written != manifest.original_size:
                raise IntegrityError(
                    "Reconstructed file size does not match manifest.",
                    code="D2T-7005",
                    reason=f"Expected {manifest.original_size}, got {total_written}",
                    affected=output_path.name,
                )
            if manifest.original_sha256 and digest != manifest.original_sha256:
                raise IntegrityError(
                    "Reconstructed file SHA-256 checksum does not match manifest.",
                    code="D2T-7005",
                    affected=output_path.name,
                )
    except Exception:
        output_path.unlink(missing_ok=True)
        raise
    return output_path, digest


async def merge_parts(
    part_paths: list[Path],
    output_path: Path,
    *,
    manifest: SplitManifest | None = None,
) -> tuple[Path, str]:
    return await asyncio.to_thread(merge_parts_sync, part_paths, output_path, manifest=manifest)
