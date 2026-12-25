"""Google Drive OAuth 2.0 authentication, token refresh, and account profiles."""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from drive2telegram.auth.credential_store import CredentialStore
from drive2telegram.core.constants import GDRIVE_SCOPE_FULL, GDRIVE_SCOPE_READONLY
from drive2telegram.core.exceptions import GoogleAuthError
from drive2telegram.core.logging import get_logger
from drive2telegram.storage.repositories import AccountRepository

logger = get_logger("auth.google_auth")

GOOGLE_OAUTH_SETUP_GUIDE = """\
How to obtain Google OAuth Desktop credentials:
  1. Open https://console.cloud.google.com/ and create or select a project.
  2. Enable the "Google Drive API" under APIs & Services > Library.
  3. Configure the OAuth consent screen (External or Internal; add your email as a test user).
  4. Go to APIs & Services > Credentials > Create Credentials > OAuth client ID.
  5. Select "Desktop app" and download the credentials JSON file.
  6. Import that JSON file into Drive2Telegram when prompted.

For headless VPS environments:
  Use SSH port forwarding (e.g., ssh -L 8080:localhost:8080 user@vps) and open the
  printed authorization URL in your local browser. Deprecated OOB flows are not used.
"""


class GoogleAuthManager:
    """Manages Google OAuth 2.0 client secrets, tokens, refresh, and profiles."""

    def __init__(
        self,
        accounts_repo: AccountRepository,
        credential_store: CredentialStore,
        credentials_dir: Path,
    ) -> None:
        self.accounts_repo = accounts_repo
        self.credential_store = credential_store
        self.credentials_dir = Path(credentials_dir)
        self.credentials_dir.mkdir(parents=True, exist_ok=True)
        self._client_secret_ref = "google_oauth_client_secret"

    def import_client_secrets(self, json_path: Path) -> Path:
        """Validate and securely store an OAuth client credentials JSON file."""
        src = Path(json_path)
        if not src.exists():
            raise GoogleAuthError(
                f"OAuth credentials file not found: {src}",
                code="D2T-2001",
                affected=str(src),
                recovery="Check the file path and try importing again.",
            )
        try:
            data = json.loads(src.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise GoogleAuthError(
                "Invalid Google OAuth credentials JSON file.",
                code="D2T-2002",
                reason=str(exc),
                affected=str(src),
                recovery="Download a fresh Desktop App OAuth client JSON from Google Cloud Console.",
                cause=exc,
            ) from exc

        if "installed" not in data and "web" not in data:
            raise GoogleAuthError(
                "JSON file is not a Google OAuth client configuration.",
                code="D2T-2002",
                reason="Missing 'installed' or 'web' section.",
                affected=str(src),
                recovery="Create a 'Desktop app' OAuth client ID in Google Cloud Console.",
            )

        self.credential_store.set_json(self._client_secret_ref, data)
        logger.info("Imported Google OAuth client configuration from %s", src.name)
        return src

    def has_client_secrets(self) -> bool:
        return self.credential_store.get_json(self._client_secret_ref) is not None

    def _get_client_config(self) -> dict[str, Any]:
        cfg = self.credential_store.get_json(self._client_secret_ref)
        if not cfg:
            raise GoogleAuthError(
                "Google OAuth client credentials are not configured.",
                code="D2T-2001",
                recovery="Import your Google OAuth client credentials JSON file first.",
            )
        return cfg

    async def login_interactive(
        self,
        *,
        include_cleanup_scope: bool = False,
        open_browser: bool = True,
        port: int = 0,
        display_name: str = "",
        set_active: bool = True,
    ) -> dict[str, Any]:
        """Run OAuth 2.0 loopback browser login and save the authenticated profile."""
        scopes = [GDRIVE_SCOPE_FULL if include_cleanup_scope else GDRIVE_SCOPE_READONLY]
        client_config = self._get_client_config()

        def _run_flow() -> Credentials:
            flow = InstalledAppFlow.from_client_config(client_config, scopes=scopes)
            creds = flow.run_local_server(
                host="127.0.0.1",
                port=port,
                open_browser=open_browser,
                authorization_prompt_message=(
                    "\nOpen this URL in your browser to authorize Google Drive:\n{url}\n"
                ),
                success_message="Drive2Telegram authorization complete. You may close this tab.",
                access_type="offline",
                prompt="consent",
            )
            return creds

        try:
            creds = await asyncio.to_thread(_run_flow)
        except Exception as exc:
            raise GoogleAuthError(
                "Google OAuth authorization failed or was cancelled.",
                code="D2T-2003",
                reason=str(exc),
                recovery="Ensure your Google Cloud test user is configured and retry login.",
                cause=exc,
            ) from exc

        return await self._persist_credentials(
            creds,
            scopes=scopes,
            display_name=display_name,
            set_active=set_active,
        )

    async def _persist_credentials(
        self,
        creds: Credentials,
        *,
        scopes: list[str],
        display_name: str = "",
        email: str = "",
        set_active: bool = True,
    ) -> dict[str, Any]:
        account_id = f"gdrive_{uuid.uuid4().hex[:10]}"
        token_payload = json.loads(creds.to_json())
        cred_ref = self.credential_store.set_json(f"google_token_{account_id}", token_payload)

        label = display_name or email or f"Google Account ({account_id[-4:]})"
        await self.accounts_repo.upsert(
            account_id=account_id,
            provider="google",
            display_name=label,
            email_or_username=email,
            credential_ref=cred_ref,
            is_active=set_active,
            scopes=" ".join(scopes),
        )
        logger.info("Saved Google account profile %s", account_id)
        account = await self.accounts_repo.get(account_id)
        assert account is not None
        return account

    async def get_credentials(self, account_id: str | None = None) -> Credentials:
        """Load and automatically refresh valid OAuth credentials for an account."""
        account = (
            await self.accounts_repo.get(account_id)
            if account_id
            else await self.accounts_repo.get_active("google")
        )
        if not account:
            raise GoogleAuthError(
                "No Google Drive account is configured.",
                code="D2T-2004",
                recovery="Run `d2t login google` to authenticate.",
            )

        token_data = self.credential_store.get_json(account["credential_ref"])
        if not token_data:
            raise GoogleAuthError(
                "Stored Google OAuth token is missing.",
                code="D2T-2005",
                affected=account["display_name"],
                recovery="Run `d2t login google` to re-authenticate.",
            )

        try:
            creds = Credentials.from_authorized_user_info(token_data)
        except Exception as exc:
            raise GoogleAuthError(
                "Stored Google OAuth token could not be loaded.",
                code="D2T-2005",
                reason=str(exc),
                affected=account["display_name"],
                recovery="Run `d2t login google` to re-authenticate.",
                cause=exc,
            ) from exc

        if creds.expired or not creds.valid:
            if not creds.refresh_token:
                raise GoogleAuthError(
                    "Google access token expired and no refresh token is available.",
                    code="D2T-2006",
                    affected=account["display_name"],
                    recovery="Run `d2t login google` to obtain a fresh offline token.",
                )
            try:
                await asyncio.to_thread(creds.refresh, Request())
                self.credential_store.set_json(
                    account["credential_ref"].removeprefix("keyring://").removeprefix("file://")
                    if account["credential_ref"].startswith("keyring://")
                    else f"google_token_{account['id']}",
                    json.loads(creds.to_json()),
                )
                logger.info("Refreshed Google OAuth token for %s", account["id"])
            except RefreshError as exc:
                raise GoogleAuthError(
                    "Google OAuth refresh token has expired or been revoked.",
                    code="D2T-2007",
                    reason=str(exc),
                    affected=account["display_name"],
                    recovery="Run `d2t login google` to re-authorize access.",
                    cause=exc,
                ) from exc
            except Exception as exc:
                raise GoogleAuthError(
                    "Failed to refresh Google OAuth access token.",
                    code="D2T-2006",
                    reason=str(exc),
                    affected=account["display_name"],
                    temporary=True,
                    recovery="Check internet connectivity and retry.",
                    cause=exc,
                ) from exc

        return creds

    async def get_access_token(self, account_id: str | None = None) -> str:
        creds = await self.get_credentials(account_id)
        if not creds.token:
            raise GoogleAuthError(
                "Google OAuth access token is empty.",
                code="D2T-2005",
                recovery="Run `d2t login google` to re-authenticate.",
            )
        return str(creds.token)

    async def has_cleanup_scope(self, account_id: str | None = None) -> bool:
        account = (
            await self.accounts_repo.get(account_id)
            if account_id
            else await self.accounts_repo.get_active("google")
        )
        if not account:
            return False
        scopes = str(account.get("scopes") or "")
        return GDRIVE_SCOPE_FULL in scopes.split()
