"""TOML configuration schema, validation, loading, and saving."""

from __future__ import annotations

import shutil
import tomllib
from pathlib import Path
from typing import Literal

import tomli_w
from pydantic import BaseModel, Field, ValidationError, field_validator

from drive2telegram.core.constants import (
    APP_NAME,
    DEFAULT_CONFIG_PATH,
    DEFAULT_CREDENTIALS_DIR,
    DEFAULT_DB_PATH,
    DEFAULT_LOGS_DIR,
    DEFAULT_MANIFESTS_DIR,
    DEFAULT_SESSIONS_DIR,
    DEFAULT_TEMP_DIR,
    MAX_DOWNLOAD_SEGMENTS,
    MAX_DOWNLOAD_WORKERS,
    MAX_UPLOAD_PARTS_IN_FLIGHT,
    MAX_UPLOAD_WORKERS,
    TELEGRAM_DEFAULT_PART_BYTES,
    TELEGRAM_PREMIUM_MAX_BYTES,
    TELEGRAM_STANDARD_MAX_BYTES,
    TRANSFER_PROFILES,
    TransferProfileName,
)
from drive2telegram.core.exceptions import ConfigurationError


class ApplicationConfig(BaseModel):
    name: str = APP_NAME
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    auto_resume: bool = True
    setup_completed: bool = False


class TransferConfig(BaseModel):
    profile: TransferProfileName = TransferProfileName.BALANCED
    adaptive_concurrency: bool = True
    download_workers: int = Field(default=3, ge=1, le=MAX_DOWNLOAD_WORKERS)
    upload_workers: int = Field(default=2, ge=1, le=MAX_UPLOAD_WORKERS)
    download_segments: int = Field(default=2, ge=1, le=MAX_DOWNLOAD_SEGMENTS)
    upload_parts_in_flight: int = Field(default=4, ge=1, le=MAX_UPLOAD_PARTS_IN_FLIGHT)
    download_chunk_mb: int = Field(default=8, ge=1, le=64)
    max_temp_storage_gb: float = Field(default=10.0, ge=0.5, le=10000.0)
    max_memory_buffer_mb: int = Field(default=128, ge=16, le=2048)
    experimental_streaming_mode: bool = False
    acknowledge_abuse: bool = False
    duplicate_policy: Literal[
        "skip_verified",
        "upload_changed",
        "replace_previous",
        "keep_both",
        "always_upload",
    ] = "skip_verified"

    def apply_profile(self, profile: TransferProfileName) -> None:
        self.profile = profile
        preset = TRANSFER_PROFILES.get(profile)
        if preset:
            self.download_workers = int(preset["download_workers"])
            self.upload_workers = int(preset["upload_workers"])
            self.download_segments = int(preset["download_segments"])
            self.upload_parts_in_flight = int(preset["upload_parts_in_flight"])
            self.adaptive_concurrency = bool(preset["adaptive_concurrency"])


class NetworkConfig(BaseModel):
    connect_timeout_seconds: int = Field(default=30, ge=5, le=300)
    read_timeout_seconds: int = Field(default=120, ge=10, le=900)
    max_retries: int = Field(default=8, ge=1, le=30)
    initial_retry_delay: float = Field(default=2.0, ge=0.1, le=60.0)
    max_retry_delay: float = Field(default=300.0, ge=1.0, le=3600.0)
    circuit_breaker_threshold: int = Field(default=5, ge=2, le=50)


class TelegramConfig(BaseModel):
    upload_as_document: bool = True
    send_videos_as_media: bool = True
    send_images_as_media: bool = False
    preserve_filename: bool = True
    auto_split_large_files: bool = True
    standard_upload_fallback: bool = True
    include_caption_metadata: bool = True
    standard_max_file_bytes: int = Field(default=TELEGRAM_STANDARD_MAX_BYTES, ge=1024 * 1024)
    premium_max_file_bytes: int = Field(default=TELEGRAM_PREMIUM_MAX_BYTES, ge=1024 * 1024)
    default_split_part_bytes: int = Field(default=TELEGRAM_DEFAULT_PART_BYTES, ge=1024 * 1024)
    upload_manifest_periodically: bool = True
    manifest_upload_interval: int = Field(default=25, ge=1, le=500)


class VerificationConfig(BaseModel):
    default_mode: Literal["standard", "full", "restore"] = "standard"
    cleanup_requires_full_verification: bool = True


class CleanupConfig(BaseModel):
    enabled: bool = False
    default_mode: Literal["copy_only", "move_to_trash", "permanent_delete"] = "copy_only"
    require_confirmation: bool = True


class InterfaceConfig(BaseModel):
    refresh_rate: float = Field(default=4.0, ge=0.5, le=20.0)
    show_live_dashboard: bool = True
    plain_text_fallback: bool = False


class StorageConfig(BaseModel):
    temp_directory: str = str(DEFAULT_TEMP_DIR).replace("\\", "/")
    database_path: str = str(DEFAULT_DB_PATH).replace("\\", "/")
    sessions_directory: str = str(DEFAULT_SESSIONS_DIR).replace("\\", "/")
    credentials_directory: str = str(DEFAULT_CREDENTIALS_DIR).replace("\\", "/")
    manifests_directory: str = str(DEFAULT_MANIFESTS_DIR).replace("\\", "/")
    logs_directory: str = str(DEFAULT_LOGS_DIR).replace("\\", "/")

    @field_validator("temp_directory", "database_path", "sessions_directory", "credentials_directory", "manifests_directory", "logs_directory")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("Storage path must not be empty")
        return value.strip()


class AppConfig(BaseModel):
    application: ApplicationConfig = Field(default_factory=ApplicationConfig)
    transfer: TransferConfig = Field(default_factory=TransferConfig)
    network: NetworkConfig = Field(default_factory=NetworkConfig)
    telegram: TelegramConfig = Field(default_factory=TelegramConfig)
    verification: VerificationConfig = Field(default_factory=VerificationConfig)
    cleanup: CleanupConfig = Field(default_factory=CleanupConfig)
    interface: InterfaceConfig = Field(default_factory=InterfaceConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)

    def ensure_directories(self) -> None:
        """Create all configured runtime directories."""
        for path in (
            Path(self.storage.temp_directory),
            Path(self.storage.database_path).parent,
            Path(self.storage.sessions_directory),
            Path(self.storage.credentials_directory),
            Path(self.storage.manifests_directory),
            Path(self.storage.logs_directory),
        ):
            path.mkdir(parents=True, exist_ok=True)


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> AppConfig:
    """Load and validate configuration from TOML; returns defaults if missing."""
    path = Path(path)
    if not path.exists():
        return AppConfig()
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigurationError(
            f"Configuration file could not be parsed: {path}",
            code="D2T-1001",
            reason=str(exc),
            affected=str(path),
            recovery="Fix the TOML syntax or reset config to defaults.",
            cause=exc,
        ) from exc
    try:
        return AppConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigurationError(
            f"Configuration file contains invalid values: {path}",
            code="D2T-1002",
            reason=str(exc),
            affected=str(path),
            recovery="Run `d2t config edit` or restore default settings.",
            cause=exc,
        ) from exc


def save_config(config: AppConfig, path: Path = DEFAULT_CONFIG_PATH) -> Path:
    """Write validated configuration as TOML atomically."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = config.model_dump(mode="json")
    # Convert enums cleanly (model_dump(mode="json") already does this)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(tomli_w.dumps(data), encoding="utf-8")
    tmp_path.replace(path)
    return path


def backup_and_reset_config(path: Path = DEFAULT_CONFIG_PATH) -> tuple[AppConfig, Path | None]:
    """Back up an invalid config file and restore defaults."""
    path = Path(path)
    backup_path: Path | None = None
    if path.exists():
        backup_path = path.with_suffix(path.suffix + ".bak")
        shutil.copy2(path, backup_path)
    default_cfg = AppConfig()
    save_config(default_cfg, path)
    return default_cfg, backup_path
