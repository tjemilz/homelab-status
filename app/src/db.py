"""SQLite persistence layer for check history and 24h timeline aggregation."""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

_TIMELINE_SLOTS = 48
_SLOT_MINUTES = 30


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso_utc(raw: str) -> datetime:
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(UTC)


class StatusDatabase:
    """Thread-safe SQLite wrapper storing target check history."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        if str(db_path) != ":memory:":
            db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=5.0)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS checks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    target_name TEXT NOT NULL,
                    checked_at TEXT NOT NULL,
                    is_up INTEGER NOT NULL,
                    status_code INTEGER,
                    latency_ms INTEGER NOT NULL,
                    error TEXT
                );
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_checks_target_time
                ON checks (target_name, checked_at DESC);
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_checks_time
                ON checks (checked_at);
                """
            )
            self._conn.commit()

    def close(self) -> None:
        """Close the SQLite connection cleanly."""
        with self._lock:
            self._conn.close()

    def ping(self) -> bool:
        """Verify database connectivity for /healthz."""
        try:
            with self._lock:
                row = self._conn.execute("SELECT 1").fetchone()
            return row is not None and row[0] == 1
        except sqlite3.Error:
            return False

    def record_check(
        self,
        target_name: str,
        checked_at: datetime,
        is_up: bool,
        status_code: int | None,
        latency_ms: int,
        error: str | None = None,
    ) -> None:
        """Insert a single check result into SQLite."""
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO checks (target_name, checked_at, is_up, status_code, latency_ms, error)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (target_name, _iso_utc(checked_at), int(is_up), status_code, latency_ms, error),
            )
            self._conn.commit()

    def purge_old_checks(self, retention_days: int, now: datetime | None = None) -> int:
        """Delete check records older than retention_days and return deleted row count."""
        reference = (now or datetime.now(UTC)).astimezone(UTC)
        cutoff = _iso_utc(reference - timedelta(days=retention_days))
        with self._lock:
            cursor = self._conn.execute("DELETE FROM checks WHERE checked_at < ?", (cutoff,))
            self._conn.commit()
            return cursor.rowcount

    def get_latest_by_target(self, target_names: list[str]) -> dict[str, dict[str, Any]]:
        """Return the most recent check record keyed by target name."""
        if not target_names:
            return {}
        placeholders = ",".join("?" for _ in target_names)
        query = f"""
            SELECT c.target_name, c.checked_at, c.is_up, c.status_code, c.latency_ms, c.error
            FROM checks c
            INNER JOIN (
                SELECT target_name, MAX(id) AS max_id
                FROM checks
                WHERE target_name IN ({placeholders})
                GROUP BY target_name
            ) latest ON c.id = latest.max_id
        """  # noqa: S608
        with self._lock:
            rows = self._conn.execute(query, target_names).fetchall()

        return {
            row["target_name"]: {
                "checked_at": row["checked_at"],
                "is_up": bool(row["is_up"]),
                "status_code": row["status_code"],
                "latency_ms": row["latency_ms"],
                "error": row["error"],
            }
            for row in rows
        }

    def get_24h_summaries(
        self,
        target_names: list[str],
        now: datetime | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Compute 24h uptime percentage and 48x30min timeline slots per target."""
        reference = (now or datetime.now(UTC)).astimezone(UTC)
        window_start = reference - timedelta(hours=24)
        since_iso = _iso_utc(window_start)

        grouped: dict[str, list[sqlite3.Row]] = {name: [] for name in target_names}
        if target_names:
            placeholders = ",".join("?" for _ in target_names)
            query = f"""
                SELECT target_name, checked_at, is_up, status_code, latency_ms, error
                FROM checks
                WHERE target_name IN ({placeholders}) AND checked_at >= ?
                ORDER BY checked_at ASC, id ASC
            """  # noqa: S608
            with self._lock:
                rows = self._conn.execute(query, [*target_names, since_iso]).fetchall()
            for row in rows:
                grouped[row["target_name"]].append(row)

        summaries: dict[str, dict[str, Any]] = {}
        for name in target_names:
            summaries[name] = _build_target_timeline(grouped[name], window_start)
        return summaries


def _build_target_timeline(rows: list[sqlite3.Row], window_start: datetime) -> dict[str, Any]:
    """Aggregate raw 24h check rows into uptime percentage and 48 fixed timeline buckets."""
    slots: list[list[sqlite3.Row]] = [[] for _ in range(_TIMELINE_SLOTS)]
    total = len(rows)
    up_count = 0

    for row in rows:
        if row["is_up"]:
            up_count += 1
        checked_dt = _parse_iso_utc(row["checked_at"])
        elapsed_minutes = (checked_dt - window_start).total_seconds() / 60.0
        slot_index = int(elapsed_minutes // _SLOT_MINUTES)
        if 0 <= slot_index < _TIMELINE_SLOTS:
            slots[slot_index].append(row)

    timeline: list[dict[str, Any]] = []
    for idx, bucket_rows in enumerate(slots):
        bucket_start = window_start + timedelta(minutes=idx * _SLOT_MINUTES)
        if not bucket_rows:
            timeline.append(
                {
                    "bucket_start": _iso_utc(bucket_start),
                    "status": "empty",
                    "checks_count": 0,
                    "ok_count": 0,
                    "avg_latency_ms": None,
                }
            )
            continue

        bucket_ok = sum(1 for r in bucket_rows if r["is_up"])
        bucket_total = len(bucket_rows)
        avg_latency = round(sum(r["latency_ms"] for r in bucket_rows) / bucket_total)
        if bucket_ok == bucket_total:
            bucket_status = "up"
        elif bucket_ok == 0:
            bucket_status = "down"
        else:
            bucket_status = "degraded"

        timeline.append(
            {
                "bucket_start": _iso_utc(bucket_start),
                "status": bucket_status,
                "checks_count": bucket_total,
                "ok_count": bucket_ok,
                "avg_latency_ms": avg_latency,
            }
        )

    uptime_pct = round((up_count / total) * 100.0, 2) if total > 0 else None
    return {
        "uptime_24h_pct": uptime_pct,
        "timeline_24h": timeline,
    }
