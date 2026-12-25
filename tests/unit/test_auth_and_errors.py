"""Tests for credential store, auth error handling, and Telegram error translation."""

from __future__ import annotations

from pathlib import Path

import pytest
from telethon.errors import AuthKeyUnregisteredError, FloodWaitError, PeerFloodError

from drive2telegram.auth.credential_store import CredentialStore
from drive2telegram.auth.google_auth import GoogleAuthManager
from drive2telegram.core.exceptions import GoogleAuthError, TelegramAuthError, TelegramRateLimitError
from drive2telegram.storage.database import Database
from drive2telegram.storage.repositories import AccountRepository
from drive2telegram.telegram.client import translate_telegram_error


def test_credential_store_fallback_file(tmp_path: Path) -> None:
    store = CredentialStore(tmp_path / "creds")
    store._keyring_available = False  # simulate headless VPS without keyring
    ref = store.set_json("tok_test", {"access_token": "secret123"})
    assert ref.startswith("file://")
    assert store.get_json(ref) == {"access_token": "secret123"}
    store.delete_secret(ref)
    assert store.get_json(ref) is None


async def test_google_auth_invalid_credentials_json(tmp_path: Path) -> None:
    db = Database(tmp_path / "db.sqlite")
    await db.connect()
    try:
        store = CredentialStore(tmp_path / "creds")
        store._keyring_available = False
        mgr = GoogleAuthManager(AccountRepository(db), store, tmp_path / "creds")

        bad_json = tmp_path / "bad.json"
        bad_json.write_text('{"wrong": 1}', encoding="utf-8")
        with pytest.raises(GoogleAuthError):
            mgr.import_client_secrets(bad_json)

        with pytest.raises(GoogleAuthError):
            mgr.import_client_secrets(tmp_path / "missing.json")
    finally:
        await db.close()


def test_translate_telegram_errors() -> None:
    fw = FloodWaitError(request=None, capture=45)
    err = translate_telegram_error(fw, affected="movie.mp4")
    assert isinstance(err, TelegramRateLimitError)
    assert err.code == "D2T-3201"
    assert err.details.retry_after == 45.0
    assert err.temporary is True

    pf = PeerFloodError(request=None)
    err_pf = translate_telegram_error(pf)
    assert isinstance(err_pf, TelegramRateLimitError)
    assert err_pf.code == "D2T-3203"
    assert err_pf.temporary is False

    ak = AuthKeyUnregisteredError(request=None)
    err_ak = translate_telegram_error(ak)
    assert isinstance(err_ak, TelegramAuthError)
    assert err_ak.code == "D2T-3007"
