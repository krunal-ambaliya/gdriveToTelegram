"""Network helpers: URL parsing, DNS/TLS checks, and rolling speed tracker."""

from __future__ import annotations

import asyncio
import re
import socket
import ssl
import time
from collections import deque
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

_GDRIVE_FILE_RE = re.compile(r"/file/d/([a-zA-Z0-9_-]+)")
_GDRIVE_FOLDER_RE = re.compile(r"/drive/(?:u/\d+/)?folders/([a-zA-Z0-9_-]+)")
_GDRIVE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{10,}$")


@dataclass(frozen=True)
class ParsedDriveLink:
    resource_id: str
    is_folder: bool
    resource_key: str | None = None


def parse_google_drive_link(url_or_id: str) -> ParsedDriveLink:
    """Extract file/folder ID and optional resourceKey from a Google Drive URL."""
    text = url_or_id.strip()
    if not text:
        raise ValueError("Google Drive link or ID must not be empty.")

    if _GDRIVE_ID_RE.match(text):
        return ParsedDriveLink(resource_id=text, is_folder=False)

    parsed = urlparse(text)
    if "drive.google.com" not in parsed.netloc.lower() and "docs.google.com" not in parsed.netloc.lower():
        raise ValueError(f"Not a recognized Google Drive URL: {text}")

    qs = parse_qs(parsed.query)
    resource_key = qs.get("resourcekey", [None])[0] or qs.get("resourceKey", [None])[0]

    folder_match = _GDRIVE_FOLDER_RE.search(parsed.path)
    if folder_match:
        return ParsedDriveLink(
            resource_id=folder_match.group(1),
            is_folder=True,
            resource_key=resource_key,
        )

    file_match = _GDRIVE_FILE_RE.search(parsed.path)
    if file_match:
        return ParsedDriveLink(
            resource_id=file_match.group(1),
            is_folder=False,
            resource_key=resource_key,
        )

    id_param = qs.get("id", [None])[0]
    if id_param and _GDRIVE_ID_RE.match(id_param):
        return ParsedDriveLink(
            resource_id=id_param,
            is_folder=False,
            resource_key=resource_key,
        )

    raise ValueError(f"Could not extract a Google Drive file or folder ID from: {text}")


async def check_dns(hostname: str) -> tuple[bool, str]:
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, hostname, 443, type=socket.SOCK_STREAM)
        addrs = sorted({info[4][0] for info in infos})
        return True, ", ".join(addrs[:3])
    except OSError as exc:
        return False, str(exc)


async def check_tls(hostname: str, port: int = 443, timeout: float = 10.0) -> tuple[bool, str]:
    def _probe() -> str:
        ctx = ssl.create_default_context()
        with socket.create_connection((hostname, port), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=hostname) as ssock:
                return str(ssock.version() or "TLS")

    try:
        version = await asyncio.to_thread(_probe)
        return True, version
    except Exception as exc:
        return False, str(exc)


class RollingSpeedMeter:
    """Computes smoothed throughput over a sliding time window."""

    def __init__(self, window_seconds: float = 5.0) -> None:
        self.window_seconds = window_seconds
        self._samples: deque[tuple[float, int]] = deque()
        self._total_bytes = 0
        self._started_at = time.monotonic()

    def add(self, num_bytes: int, now: float | None = None) -> None:
        if num_bytes <= 0:
            return
        ts = time.monotonic() if now is None else now
        self._samples.append((ts, num_bytes))
        self._total_bytes += num_bytes
        self._prune(ts)

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_seconds
        while self._samples and self._samples[0][0] < cutoff:
            self._samples.popleft()

    def current_speed(self, now: float | None = None) -> float:
        ts = time.monotonic() if now is None else now
        self._prune(ts)
        if not self._samples:
            return 0.0
        window_bytes = sum(b for _, b in self._samples)
        span = max(0.25, ts - self._samples[0][0])
        return window_bytes / span

    def average_speed(self, now: float | None = None) -> float:
        ts = time.monotonic() if now is None else now
        elapsed = max(0.25, ts - self._started_at)
        return self._total_bytes / elapsed

    @property
    def total_bytes(self) -> int:
        return self._total_bytes
