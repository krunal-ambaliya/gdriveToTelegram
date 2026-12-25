"""Async Google Drive API v3 client using aiohttp with connection pooling."""

from __future__ import annotations

import json
import ssl
from dataclasses import dataclass
from typing import Any

import aiohttp

from drive2telegram.auth.google_auth import GoogleAuthManager
from drive2telegram.core.config import NetworkConfig
from drive2telegram.core.constants import GDRIVE_API_BASE
from drive2telegram.core.exceptions import (
    GoogleDriveAPIError,
    GoogleNotFoundError,
    GooglePermissionError,
    GoogleRateLimitError,
    NetworkError,
)
from drive2telegram.core.logging import get_logger

logger = get_logger("google_drive.client")

FILE_FIELDS = (
    "id,name,mimeType,size,md5Checksum,sha256Checksum,modifiedTime,"
    "parents,trashed,ownedByMe,resourceKey,shortcutDetails,capabilities"
)


@dataclass
class DriveQuota:
    limit_bytes: int | None
    usage_bytes: int
    usage_in_drive_bytes: int
    usage_in_trash_bytes: int
    user_name: str
    user_email: str


class GoogleDriveClient:
    """Persistent async HTTP client for Google Drive API v3."""

    def __init__(
        self,
        auth_manager: GoogleAuthManager,
        network_config: NetworkConfig | None = None,
        account_id: str | None = None,
        acknowledge_abuse: bool = False,
    ) -> None:
        self.auth_manager = auth_manager
        self.network_config = network_config or NetworkConfig()
        self.account_id = account_id
        self.acknowledge_abuse = acknowledge_abuse
        self._session: aiohttp.ClientSession | None = None

    async def __aenter__(self) -> GoogleDriveClient:
        await self.ensure_session()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    async def ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            ssl_ctx = ssl.create_default_context()
            connector = aiohttp.TCPConnector(
                limit=32,
                limit_per_host=16,
                keepalive_timeout=60,
                ssl=ssl_ctx,
            )
            timeout = aiohttp.ClientTimeout(
                connect=self.network_config.connect_timeout_seconds,
                sock_read=self.network_config.read_timeout_seconds,
            )
            self._session = aiohttp.ClientSession(connector=connector, timeout=timeout)
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    async def _auth_headers(self, resource_key: str = "", file_id: str = "") -> dict[str, str]:
        token = await self.auth_manager.get_access_token(self.account_id)
        headers = {"Authorization": f"Bearer {token}"}
        if resource_key and file_id:
            headers["X-Goog-Drive-Resource-Keys"] = f"{file_id}/{resource_key}"
        return headers

    def _parse_retry_after(self, headers: Any) -> float | None:
        raw = headers.get("Retry-After")
        if not raw:
            return None
        try:
            return float(raw)
        except ValueError:
            return None

    async def raise_for_response(self, resp: aiohttp.ClientResponse, affected: str = "") -> None:
        if resp.status < 400:
            return
        body = await resp.text(errors="replace")
        reason = ""
        message = body[:300]
        try:
            payload = json.loads(body)
            err = payload.get("error", {})
            message = err.get("message", message)
            errors = err.get("errors", [])
            if errors and isinstance(errors, list):
                reason = str(errors[0].get("reason", ""))
        except json.JSONDecodeError:
            pass

        retry_after = self._parse_retry_after(resp.headers)
        if resp.status == 429 or (
            resp.status == 403
            and reason in {"rateLimitExceeded", "userRateLimitExceeded", "downloadQuotaExceeded"}
        ):
            raise GoogleRateLimitError(
                f"Google Drive rate limit hit ({reason or resp.status}).",
                code="D2T-2101",
                reason=message,
                affected=affected,
                retry_after=retry_after,
                recovery="Transfer will automatically slow down and retry.",
            )
        if resp.status == 403:
            if reason == "cannotDownloadAbusiveFile":
                recovery = (
                    "Google Drive flagged this file as suspicious/abusive. If you trust and own this file, "
                    "set `acknowledge_abuse = true` under [transfer] in config.toml and retry."
                )
            else:
                recovery = "Verify file ownership or sharing permissions."
            raise GooglePermissionError(
                "Permission denied by Google Drive.",
                code="D2T-2103",
                reason=f"{reason}: {message}".strip(": "),
                affected=affected,
                recovery=recovery,
            )
        if resp.status == 404:
            raise GoogleNotFoundError(
                "Google Drive file or folder was not found.",
                code="D2T-2104",
                reason=message,
                affected=affected,
                recovery="Check that the file still exists and is accessible.",
            )
        if resp.status >= 500:
            raise GoogleDriveAPIError(
                f"Temporary Google Drive server error (HTTP {resp.status}).",
                code="D2T-2105",
                reason=message,
                affected=affected,
                temporary=True,
                retry_after=retry_after,
                recovery="Retrying automatically with exponential backoff.",
            )
        raise GoogleDriveAPIError(
            f"Google Drive API request failed (HTTP {resp.status}).",
            code="D2T-2100",
            reason=message,
            affected=affected,
            temporary=False,
        )

    async def request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        resource_key: str = "",
        file_id: str = "",
    ) -> dict[str, Any]:
        session = await self.ensure_session()
        headers = await self._auth_headers(resource_key=resource_key, file_id=file_id)
        url = f"{GDRIVE_API_BASE}{path}"
        try:
            async with session.request(method, url, params=params, json=json_body, headers=headers) as resp:
                await self.raise_for_response(resp, affected=file_id or path)
                if resp.status == 204:
                    return {}
                return await resp.json()
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise NetworkError(
                "Google Drive network request failed.",
                code="D2T-4001",
                reason=str(exc),
                affected=file_id or path,
                recovery="Check internet connectivity; retrying automatically.",
                cause=exc,
            ) from exc

    async def get_about(self) -> DriveQuota:
        data = await self.request_json(
            "GET",
            "/about",
            params={"fields": "storageQuota,user(displayName,emailAddress)"},
        )
        sq = data.get("storageQuota", {})
        user = data.get("user", {})
        limit_raw = sq.get("limit")
        return DriveQuota(
            limit_bytes=int(limit_raw) if limit_raw is not None else None,
            usage_bytes=int(sq.get("usage", 0)),
            usage_in_drive_bytes=int(sq.get("usageInDrive", 0)),
            usage_in_trash_bytes=int(sq.get("usageInDriveTrash", 0)),
            user_name=str(user.get("displayName", "")),
            user_email=str(user.get("emailAddress", "")),
        )

    async def get_file_metadata(self, file_id: str, resource_key: str = "") -> dict[str, Any]:
        return await self.request_json(
            "GET",
            f"/files/{file_id}",
            params={"fields": FILE_FIELDS, "supportsAllDrives": "true"},
            resource_key=resource_key,
            file_id=file_id,
        )

    async def list_files(
        self,
        *,
        query: str,
        page_size: int = 100,
        page_token: str | None = None,
        order_by: str = "folder,name",
        corpora: str | None = None,
        drive_id: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "q": query,
            "pageSize": min(1000, max(1, page_size)),
            "fields": f"nextPageToken,files({FILE_FIELDS})",
            "orderBy": order_by,
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        if page_token:
            params["pageToken"] = page_token
        if corpora:
            params["corpora"] = corpora
        if drive_id:
            params["driveId"] = drive_id
        return await self.request_json("GET", "/files", params=params)

    async def list_shared_drives(self, page_size: int = 50) -> list[dict[str, Any]]:
        drives: list[dict[str, Any]] = []
        token: str | None = None
        while True:
            params: dict[str, Any] = {"pageSize": page_size, "fields": "nextPageToken,drives(id,name)"}
            if token:
                params["pageToken"] = token
            data = await self.request_json("GET", "/drives", params=params)
            drives.extend(data.get("drives", []))
            token = data.get("nextPageToken")
            if not token:
                break
        return drives

    async def trash_file(self, file_id: str) -> dict[str, Any]:
        return await self.request_json(
            "PATCH",
            f"/files/{file_id}",
            params={"supportsAllDrives": "true", "fields": "id,name,trashed"},
            json_body={"trashed": True},
            file_id=file_id,
        )

    async def delete_file_permanently(self, file_id: str) -> None:
        await self.request_json(
            "DELETE",
            f"/files/{file_id}",
            params={"supportsAllDrives": "true"},
            file_id=file_id,
        )

    async def upload_file_simple(
        self,
        local_path: str,
        filename: str,
        mime_type: str = "application/octet-stream",
        parent_id: str | None = None,
    ) -> dict[str, Any]:
        """Upload a restored local file back to Google Drive using multipart upload."""
        session = await self.ensure_session()
        headers = await self._auth_headers()
        metadata: dict[str, Any] = {"name": filename}
        if parent_id:
            metadata["parents"] = [parent_id]
        form = aiohttp.FormData()
        form.add_field(
            "metadata",
            json.dumps(metadata),
            content_type="application/json; charset=UTF-8",
        )
        with open(local_path, "rb") as handle:
            form.add_field("file", handle, filename=filename, content_type=mime_type)
            url = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id,name,size"
            async with session.post(url, data=form, headers=headers) as resp:
                await self.raise_for_response(resp, affected=filename)
                return await resp.json()

    async def open_download_response(
        self,
        file_id: str,
        *,
        range_header: str | None = None,
        resource_key: str = "",
        export_mime_type: str | None = None,
    ) -> aiohttp.ClientResponse:
        """Open a streaming response for binary download or Workspace export."""
        session = await self.ensure_session()
        headers = await self._auth_headers(resource_key=resource_key, file_id=file_id)
        if range_header:
            headers["Range"] = range_header
        if export_mime_type:
            url = f"{GDRIVE_API_BASE}/files/{file_id}/export"
            params: dict[str, str] = {"mimeType": export_mime_type}
        else:
            url = f"{GDRIVE_API_BASE}/files/{file_id}"
            params = {"alt": "media", "supportsAllDrives": "true"}
            if self.acknowledge_abuse:
                params["acknowledgeAbuse"] = "true"
        try:
            resp = await session.get(url, params=params, headers=headers)
            if resp.status >= 400:
                try:
                    await self.raise_for_response(resp, affected=file_id)
                finally:
                    resp.close()
            return resp
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise NetworkError(
                "Failed to open Google Drive download stream.",
                code="D2T-4001",
                reason=str(exc),
                affected=file_id,
                cause=exc,
            ) from exc
