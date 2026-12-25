"""Multi-account management for Google Drive and Telegram profiles."""

from __future__ import annotations

from typing import Any

from drive2telegram.auth.credential_store import CredentialStore
from drive2telegram.storage.repositories import AccountRepository


class AccountManager:
    """Coordinates saved account records and their secure credential references."""

    def __init__(self, repo: AccountRepository, store: CredentialStore) -> None:
        self.repo = repo
        self.store = store

    async def list_google_accounts(self) -> list[dict[str, Any]]:
        return await self.repo.list_by_provider("google")

    async def list_telegram_accounts(self) -> list[dict[str, Any]]:
        return await self.repo.list_by_provider("telegram")

    async def get_active_google(self) -> dict[str, Any] | None:
        return await self.repo.get_active("google")

    async def get_active_telegram(self) -> dict[str, Any] | None:
        return await self.repo.get_active("telegram")

    async def switch_account(self, provider: str, account_id: str) -> None:
        await self.repo.set_active(provider, account_id)

    async def remove_account(self, account_id: str) -> bool:
        account = await self.repo.get(account_id)
        if not account:
            return False
        cred_ref = account.get("credential_ref") or ""
        if cred_ref:
            self.store.delete_secret(cred_ref)
        await self.repo.delete(account_id)
        return True
