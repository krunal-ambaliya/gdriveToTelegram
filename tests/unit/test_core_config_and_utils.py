"""Tests for config, formatting, filesystem safety, link parsing, and redaction."""

from __future__ import annotations

from pathlib import Path

import pytest

from drive2telegram.core.config import (
    AppConfig,
    backup_and_reset_config,
    load_config,
    save_config,
)
from drive2telegram.core.constants import TransferProfileName
from drive2telegram.core.exceptions import ConfigurationError, DiskError
from drive2telegram.core.logging import redact_secrets
from drive2telegram.utils.filesystem import safe_join_relative, sanitize_filename
from drive2telegram.utils.formatting import format_bytes, format_duration, mask_phone, parse_size
from drive2telegram.utils.network import RollingSpeedMeter, parse_google_drive_link


def test_config_roundtrip_and_invalid_recovery(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.toml"
    cfg = AppConfig()
    cfg.transfer.apply_profile(TransferProfileName.TURBO)
    save_config(cfg, cfg_path)

    loaded = load_config(cfg_path)
    assert loaded.transfer.profile == TransferProfileName.TURBO
    assert loaded.transfer.download_workers == 6

    cfg_path.write_text("[transfer\nbroken = true", encoding="utf-8")
    with pytest.raises(ConfigurationError) as exc_info:
        load_config(cfg_path)
    assert exc_info.value.code == "D2T-1001"

    reset_cfg, bak = backup_and_reset_config(cfg_path)
    assert bak is not None and bak.exists()
    assert reset_cfg.transfer.profile == TransferProfileName.BALANCED


def test_formatting_and_size_parsing() -> None:
    assert format_bytes(0) == "0 B"
    assert format_bytes(1024) == "1.0 KB"
    assert format_duration(3665) == "1h 1m 5s"
    assert parse_size("500MB") == 500_000_000
    assert parse_size("2 GiB") == 2 * 1024**3
    assert mask_phone("+15551234567").startswith("+15")
    assert mask_phone("+15551234567").endswith("67")
    assert "123456" not in mask_phone("+15551234567")


def test_filename_sanitization_and_path_traversal(tmp_path: Path) -> None:
    assert sanitize_filename("CON.txt").startswith("_CON")
    assert sanitize_filename('bad<>:"/\\|?*name.pdf') == "bad_________name.pdf"
    assert sanitize_filename("  ...  ") == "unnamed_file"

    safe = safe_join_relative(tmp_path, "My Drive/Projects/report.pdf")
    assert safe.is_relative_to(tmp_path.resolve())

    with pytest.raises(DiskError):
        safe_join_relative(tmp_path, "../../etc/passwd")

    with pytest.raises(DiskError):
        safe_join_relative(tmp_path, "C:/Windows/System32/cmd.exe")


def test_google_drive_link_parsing() -> None:
    f_link = parse_google_drive_link(
        "https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrSt/view?usp=sharing&resourcekey=0-XYZ"
    )
    assert f_link.resource_id == "1AbCdEfGhIjKlMnOpQrSt"
    assert not f_link.is_folder
    assert f_link.resource_key == "0-XYZ"

    d_link = parse_google_drive_link("https://drive.google.com/drive/folders/1FolderId123456789")
    assert d_link.is_folder
    assert d_link.resource_id == "1FolderId123456789"

    open_link = parse_google_drive_link("https://drive.google.com/open?id=1OpenId1234567890")
    assert open_link.resource_id == "1OpenId1234567890"

    with pytest.raises(ValueError):
        parse_google_drive_link("https://example.com/not-drive")


def test_secret_redaction() -> None:
    raw = 'Authorization: Bearer ya29.secret_tok_12345 api_hash="abcdef123456" password=mysecret'
    redacted = redact_secrets(raw)
    assert "ya29.secret_tok_12345" not in redacted
    assert "abcdef123456" not in redacted
    assert "mysecret" not in redacted


def test_rolling_speed_meter() -> None:
    meter = RollingSpeedMeter(window_seconds=5.0)
    meter.add(1024, now=1.0)
    meter.add(1024, now=2.0)
    assert meter.total_bytes == 2048
    assert meter.current_speed(now=2.0) > 0
