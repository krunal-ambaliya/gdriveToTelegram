"""Versioned SQLite schema migrations for Drive2Telegram."""

from __future__ import annotations

import aiosqlite

from drive2telegram.core.logging import get_logger

logger = get_logger("storage.migrations")

MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        CREATE TABLE IF NOT EXISTS schema_version (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS accounts (
            id TEXT PRIMARY KEY,
            provider TEXT NOT NULL CHECK (provider IN ('google', 'telegram')),
            display_name TEXT NOT NULL,
            email_or_username TEXT DEFAULT '',
            masked_phone TEXT DEFAULT '',
            credential_ref TEXT NOT NULL,
            is_premium INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 0,
            scopes TEXT DEFAULT '',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_accounts_provider ON accounts(provider);

        CREATE TABLE IF NOT EXISTS destinations (
            id TEXT PRIMARY KEY,
            telegram_account_id TEXT NOT NULL,
            peer_id INTEGER NOT NULL,
            access_hash INTEGER,
            title TEXT NOT NULL,
            destination_type TEXT NOT NULL,
            topic_id INTEGER,
            is_default INTEGER NOT NULL DEFAULT 0,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(telegram_account_id, peer_id, topic_id),
            FOREIGN KEY (telegram_account_id) REFERENCES accounts(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_destinations_account ON destinations(telegram_account_id);

        CREATE TABLE IF NOT EXISTS transfer_jobs (
            job_id TEXT PRIMARY KEY,
            job_name TEXT NOT NULL,
            source_account_id TEXT NOT NULL,
            destination_account_id TEXT NOT NULL,
            destination_id TEXT NOT NULL,
            transfer_mode TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'DISCOVERED',
            total_files INTEGER NOT NULL DEFAULT 0,
            total_bytes INTEGER NOT NULL DEFAULT 0,
            completed_files INTEGER NOT NULL DEFAULT 0,
            completed_bytes INTEGER NOT NULL DEFAULT 0,
            verification_mode TEXT NOT NULL DEFAULT 'standard',
            duplicate_policy TEXT NOT NULL DEFAULT 'skip_verified',
            cleanup_mode TEXT NOT NULL DEFAULT 'copy_only',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_jobs_status ON transfer_jobs(status);

        CREATE TABLE IF NOT EXISTS transfer_files (
            file_id TEXT PRIMARY KEY,
            job_id TEXT NOT NULL,
            gdrive_file_id TEXT NOT NULL,
            original_filename TEXT NOT NULL,
            original_path TEXT NOT NULL DEFAULT '',
            mime_type TEXT NOT NULL DEFAULT '',
            file_size INTEGER NOT NULL DEFAULT 0,
            source_checksum TEXT DEFAULT '',
            local_checksum TEXT DEFAULT '',
            source_md5 TEXT DEFAULT '',
            source_modified_time TEXT DEFAULT '',
            resource_key TEXT DEFAULT '',
            is_workspace_doc INTEGER NOT NULL DEFAULT 0,
            export_mime_type TEXT DEFAULT '',
            downloaded_bytes INTEGER NOT NULL DEFAULT 0,
            uploaded_bytes INTEGER NOT NULL DEFAULT 0,
            transfer_status TEXT NOT NULL DEFAULT 'DISCOVERED',
            verification_status TEXT NOT NULL DEFAULT 'NONE',
            cleanup_status TEXT NOT NULL DEFAULT 'NONE',
            priority INTEGER NOT NULL DEFAULT 100,
            retry_count INTEGER NOT NULL DEFAULT 0,
            last_error TEXT DEFAULT '',
            temp_file_path TEXT DEFAULT '',
            operation_id TEXT UNIQUE,
            backup_id TEXT DEFAULT '',
            is_split INTEGER NOT NULL DEFAULT 0,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (job_id) REFERENCES transfer_jobs(job_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_files_job_status ON transfer_files(job_id, transfer_status);
        CREATE INDEX IF NOT EXISTS idx_files_gdrive_id ON transfer_files(gdrive_file_id);
        CREATE INDEX IF NOT EXISTS idx_files_priority ON transfer_files(priority, created_at);

        CREATE TABLE IF NOT EXISTS transfer_parts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file_id TEXT NOT NULL,
            part_index INTEGER NOT NULL,
            part_type TEXT NOT NULL CHECK (part_type IN ('download_range', 'split_file', 'upload_part')),
            start_byte INTEGER NOT NULL DEFAULT 0,
            end_byte INTEGER NOT NULL DEFAULT 0,
            size_bytes INTEGER NOT NULL DEFAULT 0,
            checksum TEXT DEFAULT '',
            temp_path TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'PENDING',
            telegram_message_id INTEGER,
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(file_id, part_type, part_index),
            FOREIGN KEY (file_id) REFERENCES transfer_files(file_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_parts_file ON transfer_parts(file_id, part_type);

        CREATE TABLE IF NOT EXISTS telegram_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file_id TEXT NOT NULL,
            job_id TEXT NOT NULL,
            gdrive_file_id TEXT NOT NULL,
            destination_id TEXT NOT NULL,
            peer_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL,
            topic_id INTEGER,
            part_index INTEGER NOT NULL DEFAULT 0,
            part_count INTEGER NOT NULL DEFAULT 1,
            document_size INTEGER NOT NULL DEFAULT 0,
            sha256 TEXT DEFAULT '',
            verified INTEGER NOT NULL DEFAULT 0,
            verification_level TEXT NOT NULL DEFAULT 'none',
            uploaded_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(peer_id, message_id),
            FOREIGN KEY (file_id) REFERENCES transfer_files(file_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_tg_msg_gdrive ON telegram_messages(gdrive_file_id, destination_id);
        CREATE INDEX IF NOT EXISTS idx_tg_msg_file ON telegram_messages(file_id);

        CREATE TABLE IF NOT EXISTS retry_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file_id TEXT,
            scope TEXT NOT NULL DEFAULT 'file',
            error_code TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            attempt INTEGER NOT NULL DEFAULT 0,
            next_retry_at REAL NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (file_id) REFERENCES transfer_files(file_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_retry_next ON retry_queue(next_retry_at);

        CREATE TABLE IF NOT EXISTS transfer_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL,
            file_id TEXT NOT NULL,
            gdrive_file_id TEXT NOT NULL,
            filename TEXT NOT NULL,
            original_path TEXT NOT NULL DEFAULT '',
            file_size INTEGER NOT NULL DEFAULT 0,
            sha256 TEXT DEFAULT '',
            destination_id TEXT NOT NULL,
            download_seconds REAL NOT NULL DEFAULT 0,
            upload_seconds REAL NOT NULL DEFAULT 0,
            average_speed_bps REAL NOT NULL DEFAULT 0,
            verification_level TEXT NOT NULL DEFAULT 'none',
            status TEXT NOT NULL,
            completed_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_history_job ON transfer_history(job_id);
        CREATE INDEX IF NOT EXISTS idx_history_gdrive ON transfer_history(gdrive_file_id);

        CREATE TABLE IF NOT EXISTS cleanup_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL,
            file_id TEXT NOT NULL,
            gdrive_file_id TEXT NOT NULL,
            filename TEXT NOT NULL,
            file_size INTEGER NOT NULL DEFAULT 0,
            action TEXT NOT NULL CHECK (action IN ('move_to_trash', 'permanent_delete')),
            result TEXT NOT NULL,
            detail TEXT DEFAULT '',
            executed_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_cleanup_job ON cleanup_history(job_id);

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        """,
    ),
]


async def get_schema_version(conn: aiosqlite.Connection) -> int:
    cursor = await conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'"
    )
    row = await cursor.fetchone()
    if not row:
        return 0
    cursor = await conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_version")
    version_row = await cursor.fetchone()
    return int(version_row[0]) if version_row else 0


async def apply_migrations(conn: aiosqlite.Connection) -> int:
    current = await get_schema_version(conn)
    for version, sql in MIGRATIONS:
        if version <= current:
            continue
        logger.info("Applying SQLite schema migration v%d", version)
        await conn.executescript(sql)
        await conn.execute(
            "INSERT INTO schema_version (version) VALUES (?)",
            (version,),
        )
        await conn.commit()
        current = version
    return current
