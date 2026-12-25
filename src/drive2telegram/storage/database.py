"""Async SQLite database wrapper with WAL mode, retries, and integrity checks."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiosqlite

from drive2telegram.core.exceptions import DatabaseError
from drive2telegram.core.logging import get_logger
from drive2telegram.storage.migrations import apply_migrations

logger = get_logger("storage.database")


class Database:
    """Manages a single async SQLite connection configured for reliability."""

    def __init__(self, db_path: Path, busy_timeout_ms: int = 30000) -> None:
        self.db_path = Path(db_path)
        self.busy_timeout_ms = busy_timeout_ms
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    @property
    def is_connected(self) -> bool:
        return self._conn is not None

    async def connect(self) -> None:
        if self._conn is not None:
            return
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = await aiosqlite.connect(str(self.db_path), timeout=self.busy_timeout_ms / 1000.0)
            conn.row_factory = aiosqlite.Row
            await conn.execute("PRAGMA journal_mode=WAL;")
            await conn.execute("PRAGMA synchronous=NORMAL;")
            await conn.execute("PRAGMA foreign_keys=ON;")
            await conn.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms};")
            await apply_migrations(conn)
            self._conn = conn
            logger.info("Connected to SQLite database at %s", self.db_path)
        except Exception as exc:
            raise DatabaseError(
                f"Failed to initialize SQLite database: {self.db_path}",
                code="D2T-6001",
                reason=str(exc),
                affected=str(self.db_path),
                recovery="Check disk permissions and ensure the database file is not corrupted.",
                cause=exc,
            ) from exc

    async def close(self) -> None:
        if self._conn is not None:
            try:
                await self._conn.commit()
                await self._conn.close()
            finally:
                self._conn = None

    def _require_conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise DatabaseError(
                "Database connection is not open.",
                code="D2T-6002",
                recovery="Restart the operation to reconnect to the database.",
            )
        return self._conn

    async def execute(self, sql: str, params: tuple[Any, ...] = ()) -> aiosqlite.Cursor:
        async with self._lock:
            conn = self._require_conn()
            try:
                cursor = await conn.execute(sql, params)
                await conn.commit()
                return cursor
            except aiosqlite.OperationalError as exc:
                raise self._wrap_error(exc, sql) from exc
            except aiosqlite.Error as exc:
                raise self._wrap_error(exc, sql) from exc

    async def executemany(self, sql: str, seq_params: list[tuple[Any, ...]]) -> None:
        async with self._lock:
            conn = self._require_conn()
            try:
                await conn.executemany(sql, seq_params)
                await conn.commit()
            except aiosqlite.Error as exc:
                raise self._wrap_error(exc, sql) from exc

    async def fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        conn = self._require_conn()
        try:
            async with conn.execute(sql, params) as cursor:
                row = await cursor.fetchone()
                return dict(row) if row is not None else None
        except aiosqlite.Error as exc:
            raise self._wrap_error(exc, sql) from exc

    async def fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        conn = self._require_conn()
        try:
            async with conn.execute(sql, params) as cursor:
                rows = await cursor.fetchall()
                return [dict(r) for r in rows]
        except aiosqlite.Error as exc:
            raise self._wrap_error(exc, sql) from exc

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        async with self._lock:
            conn = self._require_conn()
            try:
                await conn.execute("BEGIN")
                yield conn
                await conn.commit()
            except BaseException:
                await conn.rollback()
                raise

    async def integrity_check(self) -> bool:
        row = await self.fetchone("PRAGMA integrity_check;")
        if not row:
            return False
        first_val = next(iter(row.values()), "")
        return str(first_val).lower() == "ok"

    def _wrap_error(self, exc: Exception, sql: str) -> DatabaseError:
        msg = str(exc)
        if "locked" in msg.lower():
            return DatabaseError(
                "Database is temporarily locked by another process.",
                code="D2T-6003",
                reason=msg,
                temporary=True,
                recovery="Close other running Drive2Telegram instances and retry.",
                cause=exc,
            )
        if "malformed" in msg.lower() or "corrupt" in msg.lower():
            return DatabaseError(
                "SQLite database corruption detected.",
                code="D2T-6004",
                reason=msg,
                temporary=False,
                data_safe=False,
                user_action_required=True,
                recovery="Restore from backup or reinitialize the database using an exported manifest.",
                cause=exc,
            )
        return DatabaseError(
            "Database operation failed.",
            code="D2T-6000",
            reason=f"{msg} (query: {sql[:80]})",
            cause=exc,
        )
