"""Secure credential store using OS keyring with protected file fallback."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import keyring
from keyring.errors import KeyringError, NoKeyringError

from drive2telegram.core.exceptions import ConfigurationError
from drive2telegram.core.logging import get_logger
from drive2telegram.utils.filesystem import restrict_file_permissions

logger = get_logger("auth.credential_store")

SERVICE_NAME = "Drive2Telegram"


class CredentialStore:
    """Stores sensitive OAuth tokens and Telegram secrets outside config.toml."""

    def __init__(self, credentials_dir: Path, service_name: str = SERVICE_NAME) -> None:
        self.credentials_dir = Path(credentials_dir)
        self.credentials_dir.mkdir(parents=True, exist_ok=True)
        self.service_name = service_name
        self._keyring_available = self._detect_keyring()

    @property
    def using_keyring(self) -> bool:
        return self._keyring_available

    def _detect_keyring(self) -> bool:
        try:
            backend = keyring.get_keyring()
            name = backend.__class__.__name__.lower()
            if "fail" in name or "null" in name:
                return False
            return True
        except Exception:
            return False

    def _fallback_path(self, key: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in key)
        return self.credentials_dir / f"{safe}.json"

    def set_secret(self, key: str, value: str) -> str:
        """Persist a string secret and return its credential reference URI."""
        if self._keyring_available:
            try:
                keyring.set_password(self.service_name, key, value)
                return f"keyring://{key}"
            except (KeyringError, NoKeyringError, Exception) as exc:
                logger.warning("Keyring write failed (%s); falling back to protected file.", exc)
                self._keyring_available = False

        path = self._fallback_path(key)
        path.write_text(json.dumps({"key": key, "value": value}), encoding="utf-8")
        restrict_file_permissions(path)
        logger.warning(
            "Stored credential '%s' in protected file %s (OS keyring unavailable).",
            key,
            path.name,
        )
        return f"file://{path.name}"

    def get_secret(self, ref_or_key: str) -> str | None:
        """Retrieve a secret by reference URI or plain key."""
        if ref_or_key.startswith("keyring://"):
            key = ref_or_key.removeprefix("keyring://")
            try:
                return keyring.get_password(self.service_name, key)
            except (KeyringError, NoKeyringError, Exception) as exc:
                logger.warning("Keyring read failed for '%s': %s", key, exc)
                return None

        if ref_or_key.startswith("file://"):
            filename = ref_or_key.removeprefix("file://")
            path = self.credentials_dir / filename
            return self._read_fallback_file(path)

        if self._keyring_available:
            try:
                val = keyring.get_password(self.service_name, ref_or_key)
                if val is not None:
                    return val
            except (KeyringError, NoKeyringError, Exception):
                pass
        return self._read_fallback_file(self._fallback_path(ref_or_key))

    def delete_secret(self, ref_or_key: str) -> None:
        if ref_or_key.startswith("keyring://"):
            key = ref_or_key.removeprefix("keyring://")
            try:
                keyring.delete_password(self.service_name, key)
            except Exception:
                pass
            return
        if ref_or_key.startswith("file://"):
            path = self.credentials_dir / ref_or_key.removeprefix("file://")
            path.unlink(missing_ok=True)
            return
        if self._keyring_available:
            try:
                keyring.delete_password(self.service_name, ref_or_key)
            except Exception:
                pass
        self._fallback_path(ref_or_key).unlink(missing_ok=True)

    def set_json(self, key: str, payload: dict[str, Any]) -> str:
        return self.set_secret(key, json.dumps(payload))

    def get_json(self, ref_or_key: str) -> dict[str, Any] | None:
        raw = self.get_secret(ref_or_key)
        if not raw:
            return None
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError as exc:
            raise ConfigurationError(
                "Stored credential payload is corrupted.",
                code="D2T-1003",
                reason=str(exc),
                affected=ref_or_key,
                recovery="Re-authenticate the affected account.",
                cause=exc,
            ) from exc

    def _read_fallback_file(self, path: Path) -> str | None:
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            val = data.get("value")
            return str(val) if val is not None else None
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to read credential file %s: %s", path.name, exc)
            return None
