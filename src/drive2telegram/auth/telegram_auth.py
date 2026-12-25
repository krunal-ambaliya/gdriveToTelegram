"""Telegram MTProto authentication using Telethon (phone, QR, session import)."""

from __future__ import annotations

import shutil
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import qrcode
from telethon import TelegramClient
from telethon.errors import (
    AuthKeyUnregisteredError,
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberInvalidError,
    SessionPasswordNeededError,
)
from telethon.sessions import StringSession

from drive2telegram.auth.credential_store import CredentialStore
from drive2telegram.core.exceptions import TelegramAuthError, TelegramRateLimitError
from drive2telegram.core.logging import get_logger
from drive2telegram.storage.repositories import AccountRepository
from drive2telegram.utils.filesystem import restrict_file_permissions
from drive2telegram.utils.formatting import mask_phone

logger = get_logger("auth.telegram_auth")

TELEGRAM_API_SETUP_GUIDE = """\
How to obtain Telegram API credentials:
  1. Open https://my.telegram.org and log in with your phone number.
  2. Click "API development tools".
  3. Create a new application to obtain your API ID and API Hash.
  4. Enter them when prompted by Drive2Telegram (credentials are stored securely).
"""


def render_qr_ascii(url: str) -> str:
    """Render a Telegram login URL as a compact ASCII QR code."""
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make(fit=True)
    lines: list[str] = []
    matrix = qr.get_matrix()
    for row in matrix:
        lines.append("".join("██" if cell else "  " for cell in row))
    return "\n".join(lines)


class TelegramAuthManager:
    """Manages Telethon user-account login, session persistence, and profiles."""

    def __init__(
        self,
        accounts_repo: AccountRepository,
        credential_store: CredentialStore,
        sessions_dir: Path,
    ) -> None:
        self.accounts_repo = accounts_repo
        self.credential_store = credential_store
        self.sessions_dir = Path(sessions_dir)
        self.sessions_dir.mkdir(parents=True, exist_ok=True)

    def _session_path(self, account_id: str) -> Path:
        return self.sessions_dir / f"{account_id}.session"

    def _save_api_creds(self, account_id: str, api_id: int, api_hash: str) -> str:
        return self.credential_store.set_json(
            f"telegram_api_{account_id}",
            {"api_id": int(api_id), "api_hash": api_hash.strip()},
        )

    def load_api_creds(self, account: dict[str, Any]) -> tuple[int, str]:
        data = self.credential_store.get_json(account["credential_ref"])
        if not data or "api_id" not in data or "api_hash" not in data:
            raise TelegramAuthError(
                "Stored Telegram API credentials are missing.",
                code="D2T-3001",
                affected=account["display_name"],
                recovery="Run `d2t login telegram` to re-authenticate.",
            )
        return int(data["api_id"]), str(data["api_hash"])

    async def build_client(self, account_id: str | None = None) -> TelegramClient:
        account = (
            await self.accounts_repo.get(account_id)
            if account_id
            else await self.accounts_repo.get_active("telegram")
        )
        if not account:
            raise TelegramAuthError(
                "No Telegram account is configured.",
                code="D2T-3002",
                recovery="Run `d2t login telegram` to authenticate.",
            )
        api_id, api_hash = self.load_api_creds(account)
        meta = self.credential_store.get_json(f"telegram_meta_{account['id']}") or {}
        if meta.get("session_string"):
            return TelegramClient(StringSession(meta["session_string"]), api_id, api_hash)
        session_file = self._session_path(account["id"])
        return TelegramClient(str(session_file.with_suffix("")), api_id, api_hash)

    async def login_with_phone(
        self,
        *,
        api_id: int,
        api_hash: str,
        phone: str,
        code_callback: Callable[[], Awaitable[str]],
        password_callback: Callable[[], Awaitable[str]],
        display_name: str = "",
        set_active: bool = True,
    ) -> dict[str, Any]:
        """Authenticate a Telegram user account via phone number, OTP, and optional 2FA."""
        account_id = f"tg_{uuid.uuid4().hex[:10]}"
        session_file = self._session_path(account_id)
        client = TelegramClient(str(session_file.with_suffix("")), int(api_id), api_hash.strip())

        try:
            await client.connect()
            try:
                await client.send_code_request(phone)
            except PhoneNumberInvalidError as exc:
                raise TelegramAuthError(
                    "The phone number format is invalid.",
                    code="D2T-3003",
                    reason="Include the country code (e.g., +15551234567).",
                    recovery="Re-enter your phone number with country code.",
                    cause=exc,
                ) from exc
            except FloodWaitError as exc:
                raise TelegramRateLimitError(
                    f"Telegram requires waiting {exc.seconds} seconds before retrying login.",
                    code="D2T-3201",
                    retry_after=float(exc.seconds),
                    recovery=f"Wait {exc.seconds} seconds and try again.",
                    cause=exc,
                ) from exc

            code = (await code_callback()).strip()
            try:
                await client.sign_in(phone=phone, code=code)
            except SessionPasswordNeededError:
                password = await password_callback()
                try:
                    await client.sign_in(password=password)
                except PasswordHashInvalidError as exc:
                    raise TelegramAuthError(
                        "Incorrect two-factor authentication (2FA) password.",
                        code="D2T-3005",
                        recovery="Retry login and enter the correct 2FA password.",
                        cause=exc,
                    ) from exc
            except PhoneCodeInvalidError as exc:
                raise TelegramAuthError(
                    "Invalid Telegram verification code.",
                    code="D2T-3004",
                    recovery="Request a new code and try again.",
                    cause=exc,
                ) from exc
            except PhoneCodeExpiredError as exc:
                raise TelegramAuthError(
                    "Telegram verification code has expired.",
                    code="D2T-3004",
                    recovery="Restart login to receive a fresh verification code.",
                    cause=exc,
                ) from exc

            me = await client.get_me()
            if session_file.exists():
                restrict_file_permissions(session_file)
            return await self._save_account(
                account_id=account_id,
                api_id=api_id,
                api_hash=api_hash,
                me=me,
                phone=phone,
                display_name=display_name,
                set_active=set_active,
            )
        except (TelegramAuthError, TelegramRateLimitError):
            session_file.unlink(missing_ok=True)
            raise
        except Exception as exc:
            session_file.unlink(missing_ok=True)
            raise TelegramAuthError(
                "Telegram login failed.",
                code="D2T-3000",
                reason=str(exc),
                recovery="Check your API credentials, network connection, and try again.",
                cause=exc,
            ) from exc
        finally:
            await client.disconnect()

    async def login_with_qr(
        self,
        *,
        api_id: int,
        api_hash: str,
        display_qr_callback: Callable[[str], None],
        password_callback: Callable[[], Awaitable[str]],
        timeout: int = 120,
        display_name: str = "",
        set_active: bool = True,
    ) -> dict[str, Any]:
        """Authenticate using Telegram QR code login."""
        account_id = f"tg_{uuid.uuid4().hex[:10]}"
        session_file = self._session_path(account_id)
        client = TelegramClient(str(session_file.with_suffix("")), int(api_id), api_hash.strip())

        try:
            await client.connect()
            qr_login = await client.qr_login()
            display_qr_callback(qr_login.url)
            try:
                await qr_login.wait(timeout=timeout)
            except SessionPasswordNeededError:
                password = await password_callback()
                try:
                    await client.sign_in(password=password)
                except PasswordHashInvalidError as exc:
                    raise TelegramAuthError(
                        "Incorrect two-factor authentication (2FA) password.",
                        code="D2T-3005",
                        recovery="Retry QR login and enter the correct 2FA password.",
                        cause=exc,
                    ) from exc

            me = await client.get_me()
            if session_file.exists():
                restrict_file_permissions(session_file)
            return await self._save_account(
                account_id=account_id,
                api_id=api_id,
                api_hash=api_hash,
                me=me,
                phone=getattr(me, "phone", "") or "",
                display_name=display_name,
                set_active=set_active,
            )
        except (TelegramAuthError, TelegramRateLimitError):
            session_file.unlink(missing_ok=True)
            raise
        except Exception as exc:
            session_file.unlink(missing_ok=True)
            raise TelegramAuthError(
                "Telegram QR login failed or timed out.",
                code="D2T-3006",
                reason=str(exc),
                recovery="Try QR login again or switch to phone number login.",
                cause=exc,
            ) from exc
        finally:
            await client.disconnect()

    async def import_session(
        self,
        *,
        api_id: int,
        api_hash: str,
        session_source: Path | str,
        display_name: str = "",
        set_active: bool = True,
    ) -> dict[str, Any]:
        """Import an existing Telethon .session file or StringSession."""
        account_id = f"tg_{uuid.uuid4().hex[:10]}"
        is_file = False
        session_file = self._session_path(account_id)
        if isinstance(session_source, Path) or (
            isinstance(session_source, str) and Path(session_source).exists()
        ):
            src = Path(session_source)
            shutil.copy2(src, session_file)
            restrict_file_permissions(session_file)
            client = TelegramClient(str(session_file.with_suffix("")), int(api_id), api_hash.strip())
            is_file = True
        else:
            session_str = str(session_source).strip()
            client = TelegramClient(StringSession(session_str), int(api_id), api_hash.strip())
            self.credential_store.set_json(f"telegram_meta_{account_id}", {"session_string": session_str})

        try:
            await client.connect()
            if not await client.is_user_authorized():
                raise TelegramAuthError(
                    "Imported Telegram session is not authorized or has expired.",
                    code="D2T-3007",
                    recovery="Log in again using phone number or QR code.",
                )
            me = await client.get_me()
            return await self._save_account(
                account_id=account_id,
                api_id=api_id,
                api_hash=api_hash,
                me=me,
                phone=getattr(me, "phone", "") or "",
                display_name=display_name,
                set_active=set_active,
            )
        except TelegramAuthError:
            if is_file:
                session_file.unlink(missing_ok=True)
            raise
        except AuthKeyUnregisteredError as exc:
            if is_file:
                session_file.unlink(missing_ok=True)
            raise TelegramAuthError(
                "Telegram session has been revoked or expired.",
                code="D2T-3007",
                recovery="Log in again to create a new session.",
                cause=exc,
            ) from exc
        finally:
            await client.disconnect()

    async def _save_account(
        self,
        *,
        account_id: str,
        api_id: int,
        api_hash: str,
        me: Any,
        phone: str,
        display_name: str,
        set_active: bool,
    ) -> dict[str, Any]:
        cred_ref = self._save_api_creds(account_id, api_id, api_hash)
        first = getattr(me, "first_name", "") or ""
        last = getattr(me, "last_name", "") or ""
        username = getattr(me, "username", "") or ""
        full_name = f"{first} {last}".strip() or username or account_id
        is_premium = bool(getattr(me, "premium", False))
        masked = mask_phone(phone or getattr(me, "phone", "") or "")
        await self.accounts_repo.upsert(
            account_id=account_id,
            provider="telegram",
            display_name=display_name or full_name,
            email_or_username=f"@{username}" if username else "",
            masked_phone=masked,
            credential_ref=cred_ref,
            is_premium=is_premium,
            is_active=set_active,
            metadata={"tg_user_id": getattr(me, "id", None)},
        )
        logger.info("Saved Telegram account profile %s (premium=%s)", account_id, is_premium)
        account = await self.accounts_repo.get(account_id)
        assert account is not None
        return account
