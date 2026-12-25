"""Core constants, enums, and defaults for Drive2Telegram."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path

APP_NAME = "Drive2Telegram"
CLI_COMMAND = "d2t"
VERSION = "1.0.0"

DEFAULT_DATA_DIR = Path("data")
DEFAULT_LOGS_DIR = Path("logs")
DEFAULT_CONFIG_PATH = Path("config.toml")
DEFAULT_DB_PATH = DEFAULT_DATA_DIR / "transfer.db"
DEFAULT_TEMP_DIR = DEFAULT_DATA_DIR / "temp"
DEFAULT_SESSIONS_DIR = DEFAULT_DATA_DIR / "sessions"
DEFAULT_CREDENTIALS_DIR = DEFAULT_DATA_DIR / "credentials"
DEFAULT_MANIFESTS_DIR = DEFAULT_DATA_DIR / "manifests"

# Google Drive API v3 constants
GDRIVE_API_BASE = "https://www.googleapis.com/drive/v3"
GDRIVE_UPLOAD_BASE = "https://www.googleapis.com/upload/drive/v3"
GDRIVE_SCOPE_READONLY = "https://www.googleapis.com/auth/drive.readonly"
GDRIVE_SCOPE_FULL = "https://www.googleapis.com/auth/drive"
GDRIVE_FOLDER_MIME = "application/vnd.google-apps.folder"
GDRIVE_SHORTCUT_MIME = "application/vnd.google-apps.shortcut"
GDRIVE_EXPORT_MAX_BYTES = 10 * 1024 * 1024  # 10 MiB standard export cap

GDRIVE_WORKSPACE_EXPORTS: dict[str, tuple[str, str]] = {
    "application/vnd.google-apps.document": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".docx",
    ),
    "application/vnd.google-apps.spreadsheet": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xlsx",
    ),
    "application/vnd.google-apps.presentation": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".pptx",
    ),
    "application/vnd.google-apps.drawing": ("application/pdf", ".pdf"),
}

GDRIVE_EXPORT_ALTERNATIVES: dict[str, dict[str, tuple[str, str]]] = {
    "application/vnd.google-apps.document": {
        "docx": (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".docx",
        ),
        "pdf": ("application/pdf", ".pdf"),
        "txt": ("text/plain", ".txt"),
    },
    "application/vnd.google-apps.spreadsheet": {
        "xlsx": (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ".xlsx",
        ),
        "csv": ("text/csv", ".csv"),
        "pdf": ("application/pdf", ".pdf"),
    },
    "application/vnd.google-apps.presentation": {
        "pptx": (
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            ".pptx",
        ),
        "pdf": ("application/pdf", ".pdf"),
    },
    "application/vnd.google-apps.drawing": {
        "pdf": ("application/pdf", ".pdf"),
        "png": ("image/png", ".png"),
    },
}

# Telegram upload size limits (configurable safety margins below account caps)
TELEGRAM_STANDARD_MAX_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
TELEGRAM_PREMIUM_MAX_BYTES = 4 * 1024 * 1024 * 1024  # 4 GiB
TELEGRAM_SPLIT_SAFETY_MARGIN = 64 * 1024 * 1024  # 64 MiB safety margin
TELEGRAM_DEFAULT_PART_BYTES = 1900 * 1024 * 1024  # ~1.85 GiB for standard accounts
TELEGRAM_PREMIUM_PART_BYTES = 3900 * 1024 * 1024  # ~3.81 GiB for premium accounts
TELEGRAM_MAX_UPLOAD_PART_BYTES = 512 * 1024  # 512 KiB MTProto protocol max part size
TELEGRAM_BIG_FILE_THRESHOLD = 10 * 1024 * 1024  # 10 MiB threshold for SaveBigFilePartRequest

# Bounded concurrency limits (never unlimited)
MAX_DOWNLOAD_WORKERS = 16
MAX_UPLOAD_WORKERS = 8
MAX_DOWNLOAD_SEGMENTS = 16
MAX_UPLOAD_PARTS_IN_FLIGHT = 16
MIN_RANGE_DOWNLOAD_BYTES = 8 * 1024 * 1024  # Use segmented range downloads for >= 8 MiB

FILE_TYPE_EXTENSIONS: dict[str, set[str]] = {
    "videos": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".ts"},
    "images": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tiff", ".svg", ".heic", ".raw"},
    "documents": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv", ".odt", ".md", ".rtf"},
    "archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso"},
    "audio": {".mp3", ".flac", ".wav", ".aac", ".ogg", ".m4a", ".opus", ".wma"},
    "software": {".exe", ".msi", ".dmg", ".pkg", ".deb", ".rpm", ".appimage", ".apk", ".whl"},
}

WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


class TransferState(StrEnum):
    DISCOVERED = "DISCOVERED"
    QUEUED = "QUEUED"
    DOWNLOADING = "DOWNLOADING"
    DOWNLOADED = "DOWNLOADED"
    SPLITTING = "SPLITTING"
    UPLOAD_QUEUED = "UPLOAD_QUEUED"
    UPLOADING = "UPLOADING"
    UPLOADED = "UPLOADED"
    VERIFYING = "VERIFYING"
    VERIFIED = "VERIFIED"
    COMPLETED = "COMPLETED"
    PAUSED = "PAUSED"
    RETRY_WAIT = "RETRY_WAIT"
    RATE_LIMITED = "RATE_LIMITED"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    SKIPPED = "SKIPPED"


class CleanupStatus(StrEnum):
    NONE = "NONE"
    PENDING = "PENDING"
    TRASHED = "TRASHED"
    DELETED = "DELETED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class VerificationLevel(StrEnum):
    NONE = "none"
    STANDARD = "standard"
    FULL = "full"
    RESTORE = "restore"


class CleanupMode(StrEnum):
    COPY_ONLY = "copy_only"
    MOVE_TO_TRASH = "move_to_trash"
    PERMANENT_DELETE = "permanent_delete"


class DuplicatePolicy(StrEnum):
    SKIP_VERIFIED = "skip_verified"
    UPLOAD_CHANGED = "upload_changed"
    REPLACE_PREVIOUS = "replace_previous"
    KEEP_BOTH = "keep_both"
    ALWAYS_UPLOAD = "always_upload"


class TransferProfileName(StrEnum):
    ECO = "eco"
    BALANCED = "balanced"
    TURBO = "turbo"
    CUSTOM = "custom"


TRANSFER_PROFILES: dict[TransferProfileName, dict[str, int | bool]] = {
    TransferProfileName.ECO: {
        "download_workers": 1,
        "upload_workers": 1,
        "download_segments": 1,
        "upload_parts_in_flight": 1,
        "adaptive_concurrency": True,
    },
    TransferProfileName.BALANCED: {
        "download_workers": 3,
        "upload_workers": 2,
        "download_segments": 2,
        "upload_parts_in_flight": 4,
        "adaptive_concurrency": True,
    },
    TransferProfileName.TURBO: {
        "download_workers": 6,
        "upload_workers": 3,
        "download_segments": 4,
        "upload_parts_in_flight": 8,
        "adaptive_concurrency": True,
    },
}
