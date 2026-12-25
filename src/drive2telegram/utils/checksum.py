"""Streaming checksum utilities (SHA-256 and MD5) without loading files into RAM."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

_HASH_CHUNK_BYTES = 4 * 1024 * 1024


def compute_sha256_sync(path: Path, chunk_size: int = _HASH_CHUNK_BYTES) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def compute_md5_sync(path: Path, chunk_size: int = _HASH_CHUNK_BYTES) -> str:
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def compute_hashes_sync(path: Path, chunk_size: int = _HASH_CHUNK_BYTES) -> tuple[str, str]:
    """Compute (sha256, md5) in a single streaming pass."""
    sha = hashlib.sha256()
    md5 = hashlib.md5()
    with open(path, "rb") as handle:
        while chunk := handle.read(chunk_size):
            sha.update(chunk)
            md5.update(chunk)
    return sha.hexdigest(), md5.hexdigest()


async def compute_sha256(path: Path, chunk_size: int = _HASH_CHUNK_BYTES) -> str:
    return await asyncio.to_thread(compute_sha256_sync, path, chunk_size)


async def compute_md5(path: Path, chunk_size: int = _HASH_CHUNK_BYTES) -> str:
    return await asyncio.to_thread(compute_md5_sync, path, chunk_size)


async def compute_hashes(path: Path, chunk_size: int = _HASH_CHUNK_BYTES) -> tuple[str, str]:
    return await asyncio.to_thread(compute_hashes_sync, path, chunk_size)
