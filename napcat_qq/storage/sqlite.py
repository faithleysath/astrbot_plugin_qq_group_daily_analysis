"""SQLite-backed persistence for the standalone runtime."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import sqlite3
from pathlib import Path
from typing import Any

from ..analysis.incremental import IncrementalBatch
from ..core.log import logger


class SqliteStore:
    """Minimal SQLite store used by the standalone runtime."""

    def __init__(self, sqlite_path: str | Path):
        self.path = Path(sqlite_path)

    async def initialize(self) -> None:
        await asyncio.to_thread(self._initialize_sync)

    def _initialize_sync(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS analysis_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    group_id TEXT NOT NULL,
                    date_str TEXT NOT NULL,
                    time_str TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(group_id, date_str, time_str)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS incremental_batches (
                    batch_id TEXT PRIMARY KEY,
                    group_id TEXT NOT NULL,
                    timestamp REAL NOT NULL,
                    batch_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_incremental_batches_group_ts
                ON incremental_batches(group_id, timestamp)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS incremental_last_ts (
                    group_id TEXT PRIMARY KEY,
                    last_message_timestamp INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runtime_state (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                )
                """
            )
            conn.commit()

    async def save_analysis(
        self,
        group_id: str,
        analysis_result: dict[str, Any],
        date_str: str | None = None,
        time_str: str | None = None,
    ) -> bool:
        try:
            await asyncio.to_thread(
                self._save_analysis_sync,
                str(group_id),
                analysis_result,
                date_str,
                time_str,
            )
            return True
        except Exception:
            logger.exception("Failed to persist analysis summary for group %s", group_id)
            return False

    def _save_analysis_sync(
        self,
        group_id: str,
        analysis_result: dict[str, Any],
        date_str: str | None,
        time_str: str | None,
    ) -> None:
        now = dt.datetime.now()
        date_value = date_str or now.strftime("%Y-%m-%d")
        time_value = (time_str or now.strftime("%H-%M")).replace(":", "-")

        stats = analysis_result.get("statistics")
        topics = analysis_result.get("topics", [])
        user_titles = analysis_result.get("user_titles", [])
        golden_quotes = analysis_result.get("golden_quotes", [])

        summary = {
            "message_count": getattr(stats, "message_count", 0) if stats else 0,
            "participant_count": getattr(stats, "participant_count", 0) if stats else 0,
            "topics": [
                {
                    "topic": getattr(topic, "topic", ""),
                    "detail": getattr(topic, "detail", ""),
                    "contributors": getattr(topic, "contributors", []),
                }
                for topic in topics
            ],
            "user_titles_count": len(user_titles),
            "golden_quotes_count": len(golden_quotes),
            "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        }

        payload = json.dumps(summary, ensure_ascii=False)
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO analysis_history (
                    group_id, date_str, time_str, summary_json, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    group_id,
                    date_value,
                    time_value,
                    payload,
                    now.isoformat(timespec="seconds"),
                ),
            )
            conn.commit()

    async def get_history(
        self,
        group_id: str,
        date_str: str,
        time_str: str,
    ) -> dict[str, Any] | None:
        return await asyncio.to_thread(
            self._get_history_sync,
            str(group_id),
            date_str,
            time_str.replace(":", "-"),
        )

    def _get_history_sync(
        self,
        group_id: str,
        date_str: str,
        time_str: str,
    ) -> dict[str, Any] | None:
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                """
                SELECT summary_json
                FROM analysis_history
                WHERE group_id = ? AND date_str = ? AND time_str = ?
                """,
                (group_id, date_str, time_str),
            ).fetchone()
        if row is None:
            return None
        return json.loads(row[0])

    async def save_batch(self, batch: IncrementalBatch) -> bool:
        try:
            await asyncio.to_thread(self._save_batch_sync, batch)
            return True
        except Exception:
            logger.exception("Failed to persist incremental batch for group %s", batch.group_id)
            return False

    def _save_batch_sync(self, batch: IncrementalBatch) -> None:
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO incremental_batches (
                    batch_id, group_id, timestamp, batch_json
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    batch.batch_id,
                    batch.group_id,
                    batch.timestamp,
                    json.dumps(batch.to_dict(), ensure_ascii=False),
                ),
            )
            conn.commit()

    async def query_batches(
        self,
        group_id: str,
        window_start: float,
        window_end: float,
    ) -> list[IncrementalBatch]:
        return await asyncio.to_thread(
            self._query_batches_sync,
            str(group_id),
            window_start,
            window_end,
        )

    def _query_batches_sync(
        self,
        group_id: str,
        window_start: float,
        window_end: float,
    ) -> list[IncrementalBatch]:
        with sqlite3.connect(self.path) as conn:
            rows = conn.execute(
                """
                SELECT batch_json
                FROM incremental_batches
                WHERE group_id = ? AND timestamp BETWEEN ? AND ?
                ORDER BY timestamp ASC
                """,
                (group_id, window_start, window_end),
            ).fetchall()
        return [
            IncrementalBatch.from_dict(json.loads(row[0]))
            for row in rows
        ]

    async def get_last_analyzed_timestamp(self, group_id: str) -> int:
        return await asyncio.to_thread(self._get_last_analyzed_timestamp_sync, str(group_id))

    def _get_last_analyzed_timestamp_sync(self, group_id: str) -> int:
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                """
                SELECT last_message_timestamp
                FROM incremental_last_ts
                WHERE group_id = ?
                """,
                (group_id,),
            ).fetchone()
        return int(row[0]) if row else 0

    async def update_last_analyzed_timestamp(
        self,
        group_id: str,
        timestamp: int,
    ) -> None:
        await asyncio.to_thread(
            self._update_last_analyzed_timestamp_sync,
            str(group_id),
            int(timestamp),
        )

    def _update_last_analyzed_timestamp_sync(
        self,
        group_id: str,
        timestamp: int,
    ) -> None:
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                """
                INSERT INTO incremental_last_ts(group_id, last_message_timestamp)
                VALUES (?, ?)
                ON CONFLICT(group_id)
                DO UPDATE SET last_message_timestamp = excluded.last_message_timestamp
                """,
                (group_id, timestamp),
            )
            conn.commit()

    async def cleanup_old_batches(self, group_id: str, before_timestamp: float) -> int:
        return await asyncio.to_thread(
            self._cleanup_old_batches_sync,
            str(group_id),
            before_timestamp,
        )

    def _cleanup_old_batches_sync(self, group_id: str, before_timestamp: float) -> int:
        with sqlite3.connect(self.path) as conn:
            cursor = conn.execute(
                """
                DELETE FROM incremental_batches
                WHERE group_id = ? AND timestamp < ?
                """,
                (group_id, before_timestamp),
            )
            conn.commit()
            return int(cursor.rowcount or 0)

    async def get_batch_count(self, group_id: str) -> int:
        return await asyncio.to_thread(self._get_batch_count_sync, str(group_id))

    def _get_batch_count_sync(self, group_id: str) -> int:
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM incremental_batches WHERE group_id = ?",
                (group_id,),
            ).fetchone()
        return int(row[0]) if row else 0
