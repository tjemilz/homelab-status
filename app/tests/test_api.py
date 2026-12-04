"""Tests for FastAPI endpoints, HTML escaping, and security headers."""

from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from src.config import Settings
from src.main import create_app


def _make_settings(tmp_path: Path, targets_yaml: str) -> Settings:
    targets_file = tmp_path / "targets.yaml"
    targets_file.write_text(targets_yaml, encoding="utf-8")
    return Settings(
        targets_file=targets_file,
        db_path=tmp_path / "status.db",
        check_interval_seconds=60,
        check_timeout_seconds=2.0,
        retention_days=7,
    )


def test_healthz_ok_and_db_failure(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, "targets: []\n")
    app = create_app(settings=settings, start_worker=False)

    with TestClient(app) as client:
        resp = client.get("/healthz")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}

    # After lifespan exits, DB connection is closed -> ping() returns False -> 503
    client_closed = TestClient(app)
    resp_down = client_closed.get("/healthz")
    assert resp_down.status_code == 503
    assert resp_down.json() == {"status": "error"}


def test_api_status_dashboard_and_security_headers(tmp_path: Path) -> None:
    settings = _make_settings(
        tmp_path,
        """
targets:
  - name: "<script>alert(1)</script>"
    url: "https://proxmox.local:8006"
    expected_status: 200
  - name: "wazuh"
    url: "https://wazuh.local"
""",
    )
    app = create_app(settings=settings, start_worker=False)

    with TestClient(app) as client:
        now = datetime.now(UTC)
        app.state.db.record_check("<script>alert(1)</script>", now, True, 200, 18)
        app.state.db.record_check("wazuh", now, False, None, 5000, "timeout")

        api_resp = client.get("/api/status")
        assert api_resp.status_code == 200
        data = api_resp.json()
        assert data["summary"] == {"total": 2, "up": 1, "down": 1, "unknown": 0}
        assert len(data["targets"]) == 2
        assert data["targets"][0]["status"] == "UP"
        assert data["targets"][1]["status"] == "DOWN"
        assert data["targets"][1]["error"] == "timeout"

        html_resp = client.get("/")
        assert html_resp.status_code == 200
        assert "text/html" in html_resp.headers["content-type"]
        assert "<script>alert(1)</script>" not in html_resp.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_resp.text
        assert "proxmox.local:8006" in html_resp.text
        assert "18 ms" in html_resp.text

        # Security headers (SEC-05)
        assert html_resp.headers["x-content-type-options"] == "nosniff"
        assert html_resp.headers["x-frame-options"] == "DENY"
        assert "strict-transport-security" in html_resp.headers
        assert "content-security-policy" in html_resp.headers
        assert "server" not in html_resp.headers

        # Static assets served cleanly
        css_resp = client.get("/static/style.css")
        assert css_resp.status_code == 200
        js_resp = client.get("/static/app.js")
        assert js_resp.status_code == 200
