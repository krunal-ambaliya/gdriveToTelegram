"""Incremental recursive Google Drive scanner with cycle protection and filters."""

from __future__ import annotations

from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from drive2telegram.core.constants import (
    FILE_TYPE_EXTENSIONS,
    GDRIVE_FOLDER_MIME,
    GDRIVE_SHORTCUT_MIME,
)
from drive2telegram.core.logging import get_logger
from drive2telegram.google_drive.client import GoogleDriveClient
from drive2telegram.google_drive.exporter import is_workspace_file, resolve_export_target

logger = get_logger("google_drive.scanner")


@dataclass
class ScannedFile:
    gdrive_file_id: str
    filename: str
    relative_path: str
    mime_type: str
    size_bytes: int
    md5_checksum: str = ""
    sha256_checksum: str = ""
    modified_time: str = ""
    resource_key: str = ""
    is_workspace_doc: bool = False
    export_mime_type: str = ""
    can_download: bool = True
    skip_reason: str = ""


@dataclass
class ScanFilter:
    min_size_bytes: int | None = None
    extensions: set[str] | None = None
    file_type: str | None = None
    modified_after: str | None = None

    def matches(self, item: ScannedFile) -> bool:
        if self.min_size_bytes is not None and not item.is_workspace_doc:
            if item.size_bytes < self.min_size_bytes:
                return False
        ext = Path(item.filename).suffix.lower()
        if self.extensions:
            allowed = {e.lower() if e.startswith(".") else f".{e.lower()}" for e in self.extensions}
            if ext not in allowed:
                return False
        if self.file_type and self.file_type.lower() != "all":
            allowed_type = FILE_TYPE_EXTENSIONS.get(self.file_type.lower())
            if allowed_type and ext not in allowed_type:
                return False
        if self.modified_after and item.modified_time and item.modified_time < self.modified_after:
            return False
        return True


class GoogleDriveScanner:
    """Walks folders incrementally without loading the entire Drive into memory."""

    def __init__(self, client: GoogleDriveClient) -> None:
        self.client = client

    def _to_scanned_file(self, raw: dict[str, Any], folder_path: str) -> ScannedFile:
        mime = str(raw.get("mimeType", ""))
        name = str(raw.get("name", "unnamed"))
        caps = raw.get("capabilities") or {}
        can_dl = bool(caps.get("canDownload", True)) if isinstance(caps, dict) else True
        skip_reason = "" if can_dl else "File does not grant download permission."
        export_mime = ""
        is_ws = is_workspace_file(mime)
        if is_ws:
            target = resolve_export_target(name, mime)
            if target:
                name = target.suggested_filename
                export_mime = target.export_mime_type

        rel = f"{folder_path.rstrip('/')}/{name}" if folder_path else name
        return ScannedFile(
            gdrive_file_id=str(raw["id"]),
            filename=name,
            relative_path=rel.lstrip("/"),
            mime_type=mime,
            size_bytes=int(raw.get("size", 0) or 0),
            md5_checksum=str(raw.get("md5Checksum", "") or ""),
            sha256_checksum=str(raw.get("sha256Checksum", "") or ""),
            modified_time=str(raw.get("modifiedTime", "") or ""),
            resource_key=str(raw.get("resourceKey", "") or ""),
            is_workspace_doc=is_ws,
            export_mime_type=export_mime,
            can_download=can_dl,
            skip_reason=skip_reason,
        )

    async def scan_file(self, file_id: str, resource_key: str = "", folder_path: str = "My Drive") -> ScannedFile:
        meta = await self.client.get_file_metadata(file_id, resource_key=resource_key)
        return self._to_scanned_file(meta, folder_path)

    async def scan_folder(
        self,
        folder_id: str = "root",
        *,
        base_path: str = "My Drive",
        scan_filter: ScanFilter | None = None,
        follow_shortcuts: bool = False,
    ) -> AsyncIterator[ScannedFile]:
        """Yield eligible files recursively using BFS and cycle detection."""
        visited_folders: set[str] = {folder_id}
        seen_files: set[str] = set()
        queue: deque[tuple[str, str]] = deque([(folder_id, base_path)])

        while queue:
            current_id, current_path = queue.popleft()
            page_token: str | None = None
            while True:
                data = await self.client.list_files(
                    query=f"'{current_id}' in parents and trashed = false",
                    page_size=200,
                    page_token=page_token,
                    order_by="folder,name",
                )
                for raw in data.get("files", []):
                    item_id = str(raw["id"])
                    mime = str(raw.get("mimeType", ""))
                    name = str(raw.get("name", "unnamed"))

                    if mime == GDRIVE_SHORTCUT_MIME:
                        details = raw.get("shortcutDetails") or {}
                        target_id = str(details.get("targetId", ""))
                        target_mime = str(details.get("targetMimeType", ""))
                        if not follow_shortcuts or not target_id:
                            continue
                        if target_mime == GDRIVE_FOLDER_MIME:
                            if target_id not in visited_folders:
                                visited_folders.add(target_id)
                                queue.append((target_id, f"{current_path}/{name}"))
                            else:
                                logger.warning("Shortcut cycle detected for folder %s", target_id)
                        continue

                    if mime == GDRIVE_FOLDER_MIME:
                        if item_id not in visited_folders:
                            visited_folders.add(item_id)
                            queue.append((item_id, f"{current_path}/{name}"))
                        continue

                    if item_id in seen_files:
                        continue
                    seen_files.add(item_id)
                    sf = self._to_scanned_file(raw, current_path)
                    if scan_filter is not None and not scan_filter.matches(sf):
                        continue
                    yield sf

                page_token = data.get("nextPageToken")
                if not page_token:
                    break

    async def scan_entire_drive(
        self,
        *,
        scan_filter: ScanFilter | None = None,
    ) -> AsyncIterator[ScannedFile]:
        async for item in self.scan_folder("root", base_path="My Drive", scan_filter=scan_filter):
            yield item
