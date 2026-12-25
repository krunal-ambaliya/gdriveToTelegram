"""Lossless binary file splitter for oversized Telegram uploads."""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from drive2telegram.core.exceptions import IntegrityError
from drive2telegram.utils.checksum import compute_sha256_sync


@dataclass
class SplitPartInfo:
    part_index: int
    filename: str
    path: str
    size_bytes: int
    sha256: str
    telegram_message_id: int | None = None


@dataclass
class SplitManifest:
    original_filename: str
    original_size: int
    original_sha256: str
    part_size_bytes: int
    part_count: int
    destination_id: str = ""
    parts: list[SplitPartInfo] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_json(), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: Path) -> SplitManifest:
        raw = json.loads(path.read_text(encoding="utf-8"))
        parts = [SplitPartInfo(**p) for p in raw.get("parts", [])]
        return cls(
            original_filename=raw["original_filename"],
            original_size=int(raw["original_size"]),
            original_sha256=str(raw["original_sha256"]),
            part_size_bytes=int(raw["part_size_bytes"]),
            part_count=int(raw["part_count"]),
            destination_id=str(raw.get("destination_id", "")),
            parts=parts,
        )


def split_file_sync(
    source_path: Path,
    output_dir: Path,
    part_size_bytes: int,
    *,
    destination_id: str = "",
    chunk_bytes: int = 4 * 1024 * 1024,
) -> tuple[list[Path], SplitManifest]:
    """Split a file losslessly into numbered `.partNNN` files plus a manifest JSON."""
    if part_size_bytes <= 0:
        raise ValueError("part_size_bytes must be positive")
    if not source_path.exists():
        raise FileNotFoundError(f"Source file not found: {source_path}")

    output_dir.mkdir(parents=True, exist_ok=True)
    orig_size = source_path.stat().st_size
    orig_sha = compute_sha256_sync(source_path, chunk_size=chunk_bytes)

    parts_info: list[SplitPartInfo] = []
    part_paths: list[Path] = []
    part_idx = 1

    with open(source_path, "rb") as src:
        while True:
            part_name = f"{source_path.name}.part{part_idx:03d}"
            part_path = output_dir / part_name
            part_hash = hashlib.sha256()
            written = 0
            while written < part_size_bytes:
                to_read = min(chunk_bytes, part_size_bytes - written)
                data = src.read(to_read)
                if not data:
                    break
                if written == 0:
                    dst = open(part_path, "wb")
                dst.write(data)
                part_hash.update(data)
                written += len(data)
            if written == 0:
                break
            dst.close()
            part_paths.append(part_path)
            parts_info.append(
                SplitPartInfo(
                    part_index=part_idx,
                    filename=part_name,
                    path=str(part_path),
                    size_bytes=written,
                    sha256=part_hash.hexdigest(),
                )
            )
            part_idx += 1

    manifest = SplitManifest(
        original_filename=source_path.name,
        original_size=orig_size,
        original_sha256=orig_sha,
        part_size_bytes=part_size_bytes,
        part_count=len(parts_info),
        destination_id=destination_id,
        parts=parts_info,
    )
    manifest_path = output_dir / f"{source_path.name}.manifest.json"
    manifest.save(manifest_path)

    total_parts_size = sum(p.size_bytes for p in parts_info)
    if total_parts_size != orig_size:
        raise IntegrityError(
            "Split output size does not match original file size.",
            code="D2T-7002",
            reason=f"Original {orig_size} bytes vs split total {total_parts_size} bytes",
            affected=source_path.name,
        )
    return part_paths, manifest


async def split_file(
    source_path: Path,
    output_dir: Path,
    part_size_bytes: int,
    *,
    destination_id: str = "",
) -> tuple[list[Path], SplitManifest]:
    return await asyncio.to_thread(
        split_file_sync,
        source_path,
        output_dir,
        part_size_bytes,
        destination_id=destination_id,
    )
