"""Typed repository helpers over SQLite tables."""

from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any

from drive2telegram.core.constants import CleanupStatus, TransferState
from drive2telegram.storage.database import Database


class SettingsRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def get(self, key: str, default: str | None = None) -> str | None:
        row = await self.db.fetchone("SELECT value FROM settings WHERE key = ?", (key,))
        return str(row["value"]) if row else default

    async def set(self, key: str, value: str) -> None:
        await self.db.execute(
            """
            INSERT INTO settings (key, value, updated_at)
            VALUES (?, ?, datetime('now'))
            ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=datetime('now')
            """,
            (key, value),
        )

    async def delete(self, key: str) -> None:
        await self.db.execute("DELETE FROM settings WHERE key = ?", (key,))

    async def acquire_scheduler_lock(self, ttl_seconds: int = 300) -> str | None:
        """Ensure only one active scheduler owns the queue."""
        now = time.time()
        existing = await self.get("scheduler_lock")
        if existing:
            try:
                data = json.loads(existing)
                expires = float(data.get("expires_at", 0))
                pid = int(data.get("pid", -1))
                if expires > now and pid != os.getpid():
                    return None
            except (ValueError, TypeError):
                pass
        token = uuid.uuid4().hex
        payload = json.dumps({"token": token, "pid": os.getpid(), "expires_at": now + ttl_seconds})
        await self.set("scheduler_lock", payload)
        return token

    async def release_scheduler_lock(self, token: str | None) -> None:
        if not token:
            return
        existing = await self.get("scheduler_lock")
        if existing:
            try:
                data = json.loads(existing)
                if data.get("token") == token:
                    await self.delete("scheduler_lock")
            except (ValueError, TypeError):
                await self.delete("scheduler_lock")


class AccountRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def upsert(
        self,
        *,
        account_id: str,
        provider: str,
        display_name: str,
        credential_ref: str,
        email_or_username: str = "",
        masked_phone: str = "",
        is_premium: bool = False,
        is_active: bool = False,
        scopes: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        async with self.db.transaction() as conn:
            if is_active:
                await conn.execute(
                    "UPDATE accounts SET is_active = 0 WHERE provider = ?",
                    (provider,),
                )
            await conn.execute(
                """
                INSERT INTO accounts (
                    id, provider, display_name, email_or_username, masked_phone,
                    credential_ref, is_premium, is_active, scopes, metadata_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT(id) DO UPDATE SET
                    display_name=excluded.display_name,
                    email_or_username=excluded.email_or_username,
                    masked_phone=excluded.masked_phone,
                    credential_ref=excluded.credential_ref,
                    is_premium=excluded.is_premium,
                    is_active=excluded.is_active,
                    scopes=excluded.scopes,
                    metadata_json=excluded.metadata_json,
                    updated_at=datetime('now')
                """,
                (
                    account_id,
                    provider,
                    display_name,
                    email_or_username,
                    masked_phone,
                    credential_ref,
                    int(is_premium),
                    int(is_active),
                    scopes,
                    json.dumps(metadata or {}),
                ),
            )

    async def list_by_provider(self, provider: str) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            "SELECT * FROM accounts WHERE provider = ? ORDER BY is_active DESC, created_at ASC",
            (provider,),
        )

    async def get(self, account_id: str) -> dict[str, Any] | None:
        return await self.db.fetchone("SELECT * FROM accounts WHERE id = ?", (account_id,))

    async def get_active(self, provider: str) -> dict[str, Any] | None:
        row = await self.db.fetchone(
            "SELECT * FROM accounts WHERE provider = ? AND is_active = 1 LIMIT 1",
            (provider,),
        )
        if row:
            return row
        return await self.db.fetchone(
            "SELECT * FROM accounts WHERE provider = ? ORDER BY created_at ASC LIMIT 1",
            (provider,),
        )

    async def set_active(self, provider: str, account_id: str) -> None:
        async with self.db.transaction() as conn:
            await conn.execute("UPDATE accounts SET is_active = 0 WHERE provider = ?", (provider,))
            await conn.execute(
                "UPDATE accounts SET is_active = 1, updated_at = datetime('now') WHERE id = ? AND provider = ?",
                (account_id, provider),
            )

    async def delete(self, account_id: str) -> None:
        await self.db.execute("DELETE FROM accounts WHERE id = ?", (account_id,))


class DestinationRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def upsert(
        self,
        *,
        destination_id: str,
        telegram_account_id: str,
        peer_id: int,
        title: str,
        destination_type: str,
        access_hash: int | None = None,
        topic_id: int | None = None,
        is_default: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        async with self.db.transaction() as conn:
            if is_default:
                await conn.execute(
                    "UPDATE destinations SET is_default = 0 WHERE telegram_account_id = ?",
                    (telegram_account_id,),
                )
            await conn.execute(
                """
                INSERT INTO destinations (
                    id, telegram_account_id, peer_id, access_hash, title,
                    destination_type, topic_id, is_default, metadata_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT(id) DO UPDATE SET
                    peer_id=excluded.peer_id,
                    access_hash=excluded.access_hash,
                    title=excluded.title,
                    destination_type=excluded.destination_type,
                    topic_id=excluded.topic_id,
                    is_default=excluded.is_default,
                    metadata_json=excluded.metadata_json,
                    updated_at=datetime('now')
                """,
                (
                    destination_id,
                    telegram_account_id,
                    peer_id,
                    access_hash,
                    title,
                    destination_type,
                    topic_id,
                    int(is_default),
                    json.dumps(metadata or {}),
                ),
            )

    async def list_for_account(self, telegram_account_id: str) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            "SELECT * FROM destinations WHERE telegram_account_id = ? ORDER BY is_default DESC, title ASC",
            (telegram_account_id,),
        )

    async def get(self, destination_id: str) -> dict[str, Any] | None:
        return await self.db.fetchone("SELECT * FROM destinations WHERE id = ?", (destination_id,))

    async def find_by_peer(
        self,
        telegram_account_id: str,
        peer_id: int,
        topic_id: int | None = None,
    ) -> dict[str, Any] | None:
        if topic_id is None:
            return await self.db.fetchone(
                """
                SELECT * FROM destinations
                WHERE telegram_account_id = ? AND peer_id = ? AND topic_id IS NULL
                LIMIT 1
                """,
                (telegram_account_id, peer_id),
            )
        return await self.db.fetchone(
            """
            SELECT * FROM destinations
            WHERE telegram_account_id = ? AND peer_id = ? AND topic_id = ?
            LIMIT 1
            """,
            (telegram_account_id, peer_id, topic_id),
        )

    async def get_default(self, telegram_account_id: str) -> dict[str, Any] | None:
        row = await self.db.fetchone(
            "SELECT * FROM destinations WHERE telegram_account_id = ? AND is_default = 1 LIMIT 1",
            (telegram_account_id,),
        )
        if row:
            return row
        return await self.db.fetchone(
            "SELECT * FROM destinations WHERE telegram_account_id = ? ORDER BY created_at ASC LIMIT 1",
            (telegram_account_id,),
        )


class TransferRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create_job(
        self,
        *,
        job_id: str,
        job_name: str,
        source_account_id: str,
        destination_account_id: str,
        destination_id: str,
        transfer_mode: str,
        verification_mode: str = "standard",
        duplicate_policy: str = "skip_verified",
        cleanup_mode: str = "copy_only",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        await self.db.execute(
            """
            INSERT INTO transfer_jobs (
                job_id, job_name, source_account_id, destination_account_id,
                destination_id, transfer_mode, status, verification_mode,
                duplicate_policy, cleanup_mode, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, 'QUEUED', ?, ?, ?, ?)
            """,
            (
                job_id,
                job_name,
                source_account_id,
                destination_account_id,
                destination_id,
                transfer_mode,
                verification_mode,
                duplicate_policy,
                cleanup_mode,
                json.dumps(metadata or {}),
            ),
        )
        row = await self.get_job(job_id)
        assert row is not None
        return row

    async def get_job(self, job_id: str) -> dict[str, Any] | None:
        return await self.db.fetchone("SELECT * FROM transfer_jobs WHERE job_id = ?", (job_id,))

    async def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            "SELECT * FROM transfer_jobs ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )

    async def list_unfinished_jobs(self) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            """
            SELECT * FROM transfer_jobs
            WHERE status NOT IN ('COMPLETED', 'CANCELLED', 'SKIPPED')
            ORDER BY updated_at DESC
            """
        )

    async def update_job_status(self, job_id: str, status: str) -> None:
        await self.db.execute(
            "UPDATE transfer_jobs SET status = ?, updated_at = datetime('now') WHERE job_id = ?",
            (status, job_id),
        )

    async def refresh_job_totals(self, job_id: str) -> None:
        await self.db.execute(
            """
            UPDATE transfer_jobs SET
                total_files = (SELECT COUNT(*) FROM transfer_files WHERE job_id = ?),
                total_bytes = COALESCE((SELECT SUM(file_size) FROM transfer_files WHERE job_id = ?), 0),
                completed_files = (
                    SELECT COUNT(*) FROM transfer_files
                    WHERE job_id = ? AND transfer_status IN ('COMPLETED', 'SKIPPED')
                ),
                completed_bytes = COALESCE((
                    SELECT SUM(file_size) FROM transfer_files
                    WHERE job_id = ? AND transfer_status IN ('COMPLETED', 'SKIPPED')
                ), 0),
                updated_at = datetime('now')
            WHERE job_id = ?
            """,
            (job_id, job_id, job_id, job_id, job_id),
        )

    async def add_file(
        self,
        *,
        file_id: str,
        job_id: str,
        gdrive_file_id: str,
        original_filename: str,
        original_path: str = "",
        mime_type: str = "",
        file_size: int = 0,
        source_checksum: str = "",
        source_md5: str = "",
        source_modified_time: str = "",
        resource_key: str = "",
        is_workspace_doc: bool = False,
        export_mime_type: str = "",
        priority: int = 100,
        backup_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        op_id = uuid.uuid4().hex
        await self.db.execute(
            """
            INSERT INTO transfer_files (
                file_id, job_id, gdrive_file_id, original_filename, original_path,
                mime_type, file_size, source_checksum, source_md5, source_modified_time,
                resource_key, is_workspace_doc, export_mime_type, transfer_status,
                priority, operation_id, backup_id, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'QUEUED', ?, ?, ?, ?)
            """,
            (
                file_id,
                job_id,
                gdrive_file_id,
                original_filename,
                original_path,
                mime_type,
                file_size,
                source_checksum,
                source_md5,
                source_modified_time,
                resource_key,
                int(is_workspace_doc),
                export_mime_type,
                priority,
                op_id,
                backup_id or f"D2T-{uuid.uuid4().hex[:8].upper()}",
                json.dumps(metadata or {}),
            ),
        )

    async def get_file(self, file_id: str) -> dict[str, Any] | None:
        return await self.db.fetchone("SELECT * FROM transfer_files WHERE file_id = ?", (file_id,))

    async def list_files(
        self,
        job_id: str | None = None,
        statuses: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if job_id is not None:
            clauses.append("job_id = ?")
            params.append(job_id)
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            clauses.append(f"transfer_status IN ({placeholders})")
            params.extend(statuses)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return await self.db.fetchall(
            f"SELECT * FROM transfer_files {where} ORDER BY priority ASC, created_at ASC",
            tuple(params),
        )

    async def update_file(self, file_id: str, **fields: Any) -> None:
        if not fields:
            return
        allowed = {
            "transfer_status",
            "verification_status",
            "cleanup_status",
            "downloaded_bytes",
            "uploaded_bytes",
            "local_checksum",
            "retry_count",
            "last_error",
            "temp_file_path",
            "priority",
            "is_split",
            "file_size",
            "metadata_json",
        }
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in fields.items():
            if k not in allowed:
                raise ValueError(f"Disallowed column update: {k}")
            cols.append(f"{k} = ?")
            vals.append(v.value if isinstance(v, (TransferState, CleanupStatus)) else v)
        cols.append("updated_at = datetime('now')")
        vals.append(file_id)
        await self.db.execute(
            f"UPDATE transfer_files SET {', '.join(cols)} WHERE file_id = ?",
            tuple(vals),
        )

    async def remove_completed_entries(self, job_id: str | None = None) -> int:
        if job_id:
            cursor = await self.db.execute(
                "DELETE FROM transfer_files WHERE job_id = ? AND transfer_status IN ('COMPLETED', 'SKIPPED')",
                (job_id,),
            )
        else:
            cursor = await self.db.execute(
                "DELETE FROM transfer_files WHERE transfer_status IN ('COMPLETED', 'SKIPPED')"
            )
        return cursor.rowcount

    async def upsert_part(
        self,
        *,
        file_id: str,
        part_index: int,
        part_type: str,
        start_byte: int = 0,
        end_byte: int = 0,
        size_bytes: int = 0,
        checksum: str = "",
        temp_path: str = "",
        status: str = "PENDING",
        telegram_message_id: int | None = None,
    ) -> None:
        await self.db.execute(
            """
            INSERT INTO transfer_parts (
                file_id, part_index, part_type, start_byte, end_byte,
                size_bytes, checksum, temp_path, status, telegram_message_id, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
            ON CONFLICT(file_id, part_type, part_index) DO UPDATE SET
                start_byte=excluded.start_byte,
                end_byte=excluded.end_byte,
                size_bytes=excluded.size_bytes,
                checksum=excluded.checksum,
                temp_path=excluded.temp_path,
                status=excluded.status,
                telegram_message_id=excluded.telegram_message_id,
                updated_at=datetime('now')
            """,
            (
                file_id,
                part_index,
                part_type,
                start_byte,
                end_byte,
                size_bytes,
                checksum,
                temp_path,
                status,
                telegram_message_id,
            ),
        )

    async def list_parts(self, file_id: str, part_type: str | None = None) -> list[dict[str, Any]]:
        if part_type:
            return await self.db.fetchall(
                "SELECT * FROM transfer_parts WHERE file_id = ? AND part_type = ? ORDER BY part_index ASC",
                (file_id, part_type),
            )
        return await self.db.fetchall(
            "SELECT * FROM transfer_parts WHERE file_id = ? ORDER BY part_type, part_index ASC",
            (file_id,),
        )

    async def record_telegram_message(
        self,
        *,
        file_id: str,
        job_id: str,
        gdrive_file_id: str,
        destination_id: str,
        peer_id: int,
        message_id: int,
        topic_id: int | None = None,
        part_index: int = 0,
        part_count: int = 1,
        document_size: int = 0,
        sha256: str = "",
        verified: bool = False,
        verification_level: str = "none",
    ) -> None:
        await self.db.execute(
            """
            INSERT INTO telegram_messages (
                file_id, job_id, gdrive_file_id, destination_id, peer_id,
                message_id, topic_id, part_index, part_count, document_size,
                sha256, verified, verification_level
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(peer_id, message_id) DO UPDATE SET
                verified=excluded.verified,
                verification_level=excluded.verification_level,
                sha256=excluded.sha256
            """,
            (
                file_id,
                job_id,
                gdrive_file_id,
                destination_id,
                peer_id,
                message_id,
                topic_id,
                part_index,
                part_count,
                document_size,
                sha256,
                int(verified),
                verification_level,
            ),
        )

    async def get_messages_for_file(self, file_id: str) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            "SELECT * FROM telegram_messages WHERE file_id = ? ORDER BY part_index ASC",
            (file_id,),
        )

    async def find_verified_backup(
        self,
        gdrive_file_id: str,
        destination_id: str,
    ) -> dict[str, Any] | None:
        return await self.db.fetchone(
            """
            SELECT tm.*, tf.source_modified_time, tf.file_size, tf.source_checksum, tf.local_checksum
            FROM telegram_messages tm
            JOIN transfer_files tf ON tf.file_id = tm.file_id
            WHERE tm.gdrive_file_id = ? AND tm.destination_id = ? AND tm.verified = 1
            ORDER BY tm.uploaded_at DESC LIMIT 1
            """,
            (gdrive_file_id, destination_id),
        )

    async def schedule_retry(
        self,
        *,
        file_id: str | None,
        scope: str,
        error_code: str,
        reason: str,
        attempt: int,
        next_retry_at: float,
    ) -> None:
        await self.db.execute(
            """
            INSERT INTO retry_queue (file_id, scope, error_code, reason, attempt, next_retry_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (file_id, scope, error_code, reason, attempt, next_retry_at),
        )

    async def list_pending_cooldowns(self) -> list[dict[str, Any]]:
        now = time.time()
        return await self.db.fetchall(
            "SELECT * FROM retry_queue WHERE next_retry_at > ? ORDER BY next_retry_at ASC",
            (now,),
        )

    async def clear_expired_cooldowns(self) -> None:
        await self.db.execute("DELETE FROM retry_queue WHERE next_retry_at <= ?", (time.time(),))

    async def record_history(
        self,
        *,
        job_id: str,
        file_id: str,
        gdrive_file_id: str,
        filename: str,
        original_path: str,
        file_size: int,
        sha256: str,
        destination_id: str,
        download_seconds: float,
        upload_seconds: float,
        average_speed_bps: float,
        verification_level: str,
        status: str,
    ) -> None:
        await self.db.execute(
            """
            INSERT INTO transfer_history (
                job_id, file_id, gdrive_file_id, filename, original_path,
                file_size, sha256, destination_id, download_seconds,
                upload_seconds, average_speed_bps, verification_level, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job_id,
                file_id,
                gdrive_file_id,
                filename,
                original_path,
                file_size,
                sha256,
                destination_id,
                download_seconds,
                upload_seconds,
                average_speed_bps,
                verification_level,
                status,
            ),
        )

    async def list_history(self, limit: int = 100, query: str = "") -> list[dict[str, Any]]:
        if query:
            like = f"%{query}%"
            return await self.db.fetchall(
                "SELECT * FROM transfer_history WHERE filename LIKE ? OR original_path LIKE ? ORDER BY completed_at DESC LIMIT ?",
                (like, like, limit),
            )
        return await self.db.fetchall(
            "SELECT * FROM transfer_history ORDER BY completed_at DESC LIMIT ?",
            (limit,),
        )

    async def record_cleanup(
        self,
        *,
        job_id: str,
        file_id: str,
        gdrive_file_id: str,
        filename: str,
        file_size: int,
        action: str,
        result: str,
        detail: str = "",
    ) -> None:
        await self.db.execute(
            """
            INSERT INTO cleanup_history (
                job_id, file_id, gdrive_file_id, filename, file_size, action, result, detail
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (job_id, file_id, gdrive_file_id, filename, file_size, action, result, detail),
        )

    async def list_cleanup_history(self, limit: int = 100) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            "SELECT * FROM cleanup_history ORDER BY executed_at DESC LIMIT ?",
            (limit,),
        )
