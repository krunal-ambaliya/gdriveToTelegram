"""Structured rotating logging with automatic secret redaction."""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

from drive2telegram.core.constants import DEFAULT_LOGS_DIR

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r'("?(?:access_token|refresh_token|client_secret|api_hash|session_string|password|code|authorization)"?\s*[:=]\s*"?)([^",\s}]+)', re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(ya29\.[A-Za-z0-9._\-]+)"), "[REDACTED_TOKEN]"),
    (re.compile(r"(1//[A-Za-z0-9._\-]+)"), "[REDACTED_REFRESH_TOKEN]"),
]


def redact_secrets(text: str) -> str:
    """Redact sensitive tokens, passwords, OTP codes, and headers from text."""
    result = text
    for pattern, replacement in _SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


class RedactingFormatter(logging.Formatter):
    """Logging formatter that strips sensitive credentials from messages."""

    def __init__(self, fmt: str, datefmt: str | None = None, include_traceback: bool = True) -> None:
        super().__init__(fmt=fmt, datefmt=datefmt)
        self.include_traceback = include_traceback

    def format(self, record: logging.LogRecord) -> str:
        original_exc = record.exc_info
        if not self.include_traceback:
            record.exc_info = None
        try:
            rendered = super().format(record)
        finally:
            record.exc_info = original_exc
        return redact_secrets(rendered)


class CategoryFilter(logging.Filter):
    def __init__(self, allowed_prefixes: tuple[str, ...] | None = None, min_level: int = logging.DEBUG) -> None:
        super().__init__()
        self.allowed_prefixes = allowed_prefixes
        self.min_level = min_level

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno < self.min_level:
            return False
        if self.allowed_prefixes is None:
            return True
        return record.name.startswith(self.allowed_prefixes)


_CONFIGURED = False
_CURRENT_LOG_DIR: Path = DEFAULT_LOGS_DIR


def setup_logging(
    log_dir: Path = DEFAULT_LOGS_DIR,
    log_level: str = "INFO",
    debug: bool = False,
) -> Path:
    """Configure rotating structured log files."""
    global _CONFIGURED, _CURRENT_LOG_DIR
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    _CURRENT_LOG_DIR = log_dir

    root = logging.getLogger("drive2telegram")
    root.setLevel(logging.DEBUG)
    root.handlers.clear()
    root.propagate = False

    level = logging.DEBUG if debug else getattr(logging, log_level.upper(), logging.INFO)
    base_fmt = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
    date_fmt = "%Y-%m-%d %H:%M:%S"
    plain_fmt = RedactingFormatter(base_fmt, datefmt=date_fmt, include_traceback=False)
    debug_fmt = RedactingFormatter(base_fmt, datefmt=date_fmt, include_traceback=True)

    max_bytes = 5 * 1024 * 1024
    backup_count = 5

    # application.log
    app_handler = RotatingFileHandler(
        log_dir / "application.log", maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    app_handler.setLevel(level)
    app_handler.setFormatter(plain_fmt)
    root.addHandler(app_handler)

    # transfer.log
    transfer_handler = RotatingFileHandler(
        log_dir / "transfer.log", maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    transfer_handler.setLevel(logging.INFO)
    transfer_handler.setFormatter(plain_fmt)
    transfer_handler.addFilter(
        CategoryFilter(
            (
                "drive2telegram.engine",
                "drive2telegram.google_drive",
                "drive2telegram.telegram",
                "drive2telegram.backup",
            )
        )
    )
    root.addHandler(transfer_handler)

    # errors.log
    err_handler = RotatingFileHandler(
        log_dir / "errors.log", maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    err_handler.setLevel(logging.WARNING)
    err_handler.setFormatter(debug_fmt)
    root.addHandler(err_handler)

    # authentication.log
    auth_handler = RotatingFileHandler(
        log_dir / "authentication.log", maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    auth_handler.setLevel(logging.INFO)
    auth_handler.setFormatter(plain_fmt)
    auth_handler.addFilter(CategoryFilter(("drive2telegram.auth",)))
    root.addHandler(auth_handler)

    # debug.log
    dbg_handler = RotatingFileHandler(
        log_dir / "debug.log", maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    dbg_handler.setLevel(logging.DEBUG)
    dbg_handler.setFormatter(debug_fmt)
    root.addHandler(dbg_handler)

    # Silence noisy third-party loggers from leaking secrets
    for noisy in ("telethon", "aiohttp", "googleapiclient", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    _CONFIGURED = True
    return log_dir


def get_logger(name: str) -> logging.Logger:
    if not name.startswith("drive2telegram"):
        name = f"drive2telegram.{name}"
    return logging.getLogger(name)


def get_log_dir() -> Path:
    return _CURRENT_LOG_DIR


def export_sanitized_diagnostics(output_path: Path, max_lines_per_file: int = 200) -> Path:
    """Export a sanitized diagnostic bundle of recent log tails."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    sections: list[str] = []
    for filename in ("application.log", "transfer.log", "errors.log", "authentication.log"):
        path = _CURRENT_LOG_DIR / filename
        if not path.exists():
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        tail = lines[-max_lines_per_file:]
        sections.append(f"=== {filename} (last {len(tail)} lines) ===\n" + redact_secrets("\n".join(tail)))
    output_path.write_text("\n\n".join(sections), encoding="utf-8")
    return output_path
