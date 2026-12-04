"""Tests for SQLite persistence, retention purge, and 24h timeline aggregation."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from src.db import StatusDatabase


def test_db_record_latest_and_ping(tmp_path: Path) -> None:
    db = StatusDatabase(tmp_path / "status.db")
    try:
        assert db.ping() is True
        now = datetime(2026, 12, 4, 10, 0, 0, tzinfo=UTC)
        db.record_check("wazuh", now - timedelta(minutes=1), True, 200, 15)
        db.record_check("wazuh", now, False, 502, 120, "unexpected_status_502")

        latest = db.get_latest_by_target(["wazuh", "missing"])
        assert "wazuh" in latest
        assert "missing" not in latest
        assert latest["wazuh"]["is_up"] is False
        assert latest["wazuh"]["status_code"] == 502
        assert latest["wazuh"]["error"] == "unexpected_status_502"
    finally:
        db.close()


def test_db_purge_old_checks(tmp_path: Path) -> None:
    db = StatusDatabase(tmp_path / "status.db")
    try:
        now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
        db.record_check("svc", now - timedelta(days=8), True, 200, 10)
        db.record_check("svc", now - timedelta(days=7, seconds=1), True, 200, 10)
        db.record_check("svc", now - timedelta(days=6), True, 200, 10)
        db.record_check("svc", now, True, 200, 10)

        deleted = db.purge_old_checks(retention_days=7, now=now)
        assert deleted == 2

        latest = db.get_latest_by_target(["svc"])
        assert latest["svc"]["checked_at"] == "2026-12-10T12:00:00Z"
    finally:
        db.close()


def test_db_24h_summaries_builds_48_timeline_slots(tmp_path: Path) -> None:
    db = StatusDatabase(tmp_path / "status.db")
    try:
        now = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)
        # Slot 47 (most recent 30m): mixed up and down -> degraded
        db.record_check("proxmox", now - timedelta(minutes=10), True, 200, 20)
        db.record_check("proxmox", now - timedelta(minutes=5), False, None, 5000, "timeout")
        # Slot 46: all up -> up
        db.record_check("proxmox", now - timedelta(minutes=40), True, 200, 30)
        # Slot 45: all down -> down
        db.record_check("proxmox", now - timedelta(minutes=70), False, 500, 10, "err")

        summaries = db.get_24h_summaries(["proxmox", "empty_svc"], now=now)
        proxmox = summaries["proxmox"]
        assert proxmox["uptime_24h_pct"] == 50.0
        assert len(proxmox["timeline_24h"]) == 48
        assert proxmox["timeline_24h"][47]["status"] == "degraded"
        assert proxmox["timeline_24h"][46]["status"] == "up"
        assert proxmox["timeline_24h"][45]["status"] == "down"
        assert proxmox["timeline_24h"][0]["status"] == "empty"

        assert summaries["empty_svc"]["uptime_24h_pct"] is None
        assert len(summaries["empty_svc"]["timeline_24h"]) == 48
    finally:
        db.close()
