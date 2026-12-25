"""Human-readable formatting and parsing utilities."""

from __future__ import annotations

import re

_UNITS = ("B", "KB", "MB", "GB", "TB", "PB")
_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([KMGTP]?I?B|B)?\s*$", re.IGNORECASE)
_UNIT_MULTIPLIERS = {
    "": 1,
    "B": 1,
    "KB": 1000,
    "KIB": 1024,
    "MB": 1000**2,
    "MIB": 1024**2,
    "GB": 1000**3,
    "GIB": 1024**3,
    "TB": 1000**4,
    "TIB": 1024**4,
    "PB": 1000**5,
    "PIB": 1024**5,
}


def format_bytes(num_bytes: int | float | None) -> str:
    """Format a byte count using binary IEC scale with familiar labels."""
    if num_bytes is None:
        return "-"
    value = float(max(0, num_bytes))
    for unit in _UNITS:
        if value < 1024.0 or unit == _UNITS[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} PB"


def format_speed(bytes_per_sec: float | None) -> str:
    if not bytes_per_sec or bytes_per_sec <= 0:
        return "-"
    return f"{format_bytes(bytes_per_sec)}/s"


def format_duration(seconds: float | None) -> str:
    if seconds is None or seconds < 0 or seconds == float("inf"):
        return "-"
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes}m {secs}s"
    if minutes > 0:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def parse_size(text: str) -> int:
    """Parse a human-readable size such as '500MB', '2 GiB', or '1024' into bytes."""
    match = _SIZE_RE.match(text)
    if not match:
        raise ValueError(f"Invalid size specification: {text!r}")
    amount = float(match.group(1))
    unit = (match.group(2) or "B").upper()
    # Support short SI letters too
    if unit not in _UNIT_MULTIPLIERS:
        raise ValueError(f"Unknown size unit: {unit!r}")
    return int(amount * _UNIT_MULTIPLIERS[unit])


def mask_phone(phone: str) -> str:
    """Mask all but the country prefix and last 2 digits of a phone number."""
    digits = phone.strip()
    if len(digits) <= 4:
        return "*" * len(digits)
    return digits[:3] + "*" * max(3, len(digits) - 5) + digits[-2:]


def mask_secret(value: str, visible: int = 2) -> str:
    if not value:
        return ""
    if len(value) <= visible * 2:
        return "*" * len(value)
    return value[:visible] + "*" * (len(value) - visible * 2) + value[-visible:]


def render_progress_bar(fraction: float, width: int = 20) -> str:
    clamped = max(0.0, min(1.0, fraction))
    filled = int(round(clamped * width))
    return "█" * filled + "░" * (width - filled)
