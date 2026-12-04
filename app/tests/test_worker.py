"""Tests for HTTP check worker, error handling, and hot reload (EF-04, EF-10)."""

from pathlib import Path

import httpx
import pytest

from src.config import Settings, TargetConfig
from src.db import StatusDatabase
from src.worker import CheckWorker, TargetRegistry, check_target


@pytest.mark.asyncio
async def test_check_target_ok_mismatch_and_exceptions() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "ok.local":
            return httpx.Response(200)
        if request.url.host == "bad-code.local":
            return httpx.Response(503)
        if request.url.host == "slow.local":
            raise httpx.ReadTimeout("timed out")
        raise httpx.ConnectError("connection refused")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        res_ok = await check_target(client, TargetConfig("ok", "https://ok.local"), 2.0)
        assert res_ok.is_up is True
        assert res_ok.status_code == 200
        assert res_ok.error is None

        res_bad = await check_target(client, TargetConfig("bad", "https://bad-code.local"), 2.0)
        assert res_bad.is_up is False
        assert res_bad.status_code == 503
        assert res_bad.error == "unexpected_status_503"

        res_timeout = await check_target(client, TargetConfig("slow", "https://slow.local"), 2.0)
        assert res_timeout.is_up is False
        assert res_timeout.status_code is None
        assert res_timeout.error == "timeout"

        res_conn = await check_target(client, TargetConfig("down", "https://down.local"), 2.0)
        assert res_conn.is_up is False
        assert res_conn.status_code is None
        assert res_conn.error == "ConnectError"


@pytest.mark.asyncio
async def test_worker_run_once_and_hot_reload(tmp_path: Path) -> None:
    targets_file = tmp_path / "targets.yaml"
    targets_file.write_text(
        """
targets:
  - name: service-a
    url: http://service-a.local/health
""",
        encoding="utf-8",
    )
    settings = Settings(
        targets_file=targets_file,
        db_path=tmp_path / "status.db",
        check_interval_seconds=60,
        check_timeout_seconds=2.0,
        retention_days=7,
    )
    db = StatusDatabase(settings.db_path)
    registry = TargetRegistry(settings)
    registry.load_initial()

    transport = httpx.MockTransport(lambda _req: httpx.Response(200))
    try:
        async with httpx.AsyncClient(transport=transport) as client:
            worker = CheckWorker(settings=settings, registry=registry, db=db, http_client=client)
            results = await worker.run_once()
            assert len(results) == 1
            assert results[0].target_name == "service-a"
            assert results[0].is_up is True

            # Invalid reload must preserve previous valid targets
            targets_file.write_text("targets: [invalid_string]", encoding="utf-8")
            assert registry.reload() is False
            assert len(registry.get_targets()) == 1

            # Valid update adds a second target and is picked up by mtime check
            targets_file.write_text(
                """
targets:
  - name: service-a
    url: http://service-a.local/health
  - name: service-b
    url: http://service-b.local/
""",
                encoding="utf-8",
            )
            results_after = await worker.run_once()
            assert {r.target_name for r in results_after} == {"service-a", "service-b"}
    finally:
        db.close()
