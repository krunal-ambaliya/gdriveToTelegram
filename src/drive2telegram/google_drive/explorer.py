"""Google Drive explorer supporting browsing, search, filtering, and pagination."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from drive2telegram.core.constants import GDRIVE_FOLDER_MIME, GDRIVE_SHORTCUT_MIME
from drive2telegram.google_drive.client import GoogleDriveClient


def _escape_query(text: str) -> str:
    return text.replace("\\", "\\\\").replace("'", "\\'")


@dataclass
class ExplorerPage:
    items: list[dict[str, Any]]
    next_page_token: str | None


class GoogleDriveExplorer:
    """Interactive and programmatic browsing over Google Drive API v3."""

    def __init__(self, client: GoogleDriveClient) -> None:
        self.client = client

    async def list_folder(
        self,
        folder_id: str = "root",
        *,
        page_size: int = 100,
        page_token: str | None = None,
        order_by: str = "folder,name",
        include_trashed: bool = False,
    ) -> ExplorerPage:
        trashed_clause = "" if include_trashed else " and trashed = false"
        query = f"'{_escape_query(folder_id)}' in parents{trashed_clause}"
        data = await self.client.list_files(
            query=query,
            page_size=page_size,
            page_token=page_token,
            order_by=order_by,
        )
        return ExplorerPage(
            items=list(data.get("files", [])),
            next_page_token=data.get("nextPageToken"),
        )

    async def list_shared_with_me(
        self,
        *,
        page_size: int = 100,
        page_token: str | None = None,
        order_by: str = "folder,name",
    ) -> ExplorerPage:
        data = await self.client.list_files(
            query="sharedWithMe = true and trashed = false",
            page_size=page_size,
            page_token=page_token,
            order_by=order_by,
        )
        return ExplorerPage(
            items=list(data.get("files", [])),
            next_page_token=data.get("nextPageToken"),
        )

    async def list_shared_drives(self) -> list[dict[str, Any]]:
        return await self.client.list_shared_drives()

    async def search(
        self,
        *,
        name_contains: str = "",
        extension: str = "",
        min_size_bytes: int | None = None,
        modified_after: str | None = None,
        order_by: str = "folder,name",
        page_size: int = 100,
        page_token: str | None = None,
    ) -> ExplorerPage:
        clauses = ["trashed = false"]
        if name_contains:
            clauses.append(f"name contains '{_escape_query(name_contains)}'")
        if extension:
            ext = extension.lstrip(".")
            clauses.append(f"name contains '.{_escape_query(ext)}'")
        if modified_after:
            clauses.append(f"modifiedTime >= '{_escape_query(modified_after)}'")

        data = await self.client.list_files(
            query=" and ".join(clauses),
            page_size=page_size,
            page_token=page_token,
            order_by=order_by,
        )
        items = list(data.get("files", []))
        if extension:
            dot_ext = "." + extension.lower().lstrip(".")
            items = [
                it
                for it in items
                if it.get("mimeType") == GDRIVE_FOLDER_MIME
                or str(it.get("name", "")).lower().endswith(dot_ext)
            ]
        if min_size_bytes is not None:
            items = [
                it
                for it in items
                if int(it.get("size", 0) or 0) >= min_size_bytes
            ]
        return ExplorerPage(items=items, next_page_token=data.get("nextPageToken"))

    @staticmethod
    def is_folder(item: dict[str, Any]) -> bool:
        return item.get("mimeType") == GDRIVE_FOLDER_MIME

    @staticmethod
    def is_shortcut(item: dict[str, Any]) -> bool:
        return item.get("mimeType") == GDRIVE_SHORTCUT_MIME

    @staticmethod
    def can_download(item: dict[str, Any]) -> bool:
        caps = item.get("capabilities")
        if isinstance(caps, dict) and "canDownload" in caps:
            return bool(caps["canDownload"])
        return True
