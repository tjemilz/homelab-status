"""Tests for structured JSON logging and secret redaction (EF-09, ENF-09, SEC-07)."""

import io
import json
from datetime import UTC, datetime

import pytest

from src.logging import format_json_event, log_event, redact_string


def test_format_json_event_single_line_with_required_fields() -> None:
    ts = datetime(2026, 12, 3, 14, 22, 1, tzinfo=UTC)
    line = format_json_event(
        "INFO",
        "check_ok",
        ts=ts,
        target="wazuh",
        status_code=200,
        latency_ms=42,
    )
    assert "\n" not in line
    parsed = json.loads(line)
    assert parsed == {
        "ts": "2026-12-03T14:22:01Z",
        "level": "info",
        "event": "check_ok",
        "target": "wazuh",
        "status_code": 200,
        "latency_ms": 42,
    }


def test_redact_string_masks_secrets_and_env_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLOUDFLARE_TUNNEL_TOKEN", "supersecret-cf-token-12345")
    raw = (
        "Failed connecting https://admin:mySecretPass@host.local "
        "with Bearer abcdef123456 and token=my_tok_999 "
        "using supersecret-cf-token-12345"
    )
    cleaned = redact_string(raw)
    assert "mySecretPass" not in cleaned
    assert "abcdef123456" not in cleaned
    assert "my_tok_999" not in cleaned
    assert "supersecret-cf-token-12345" not in cleaned
    assert "***REDACTED***" in cleaned


def test_log_event_writes_json_line_to_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WAZUH_TOKEN", "wazuh-secret-value")
    buf = io.StringIO()
    log_event(
        "warn",
        "check_failed",
        stream=buf,
        target="proxmox",
        error="auth failed with wazuh-secret-value",
    )
    output = buf.getvalue()
    assert output.endswith("\n")
    assert len(output.strip().splitlines()) == 1
    parsed = json.loads(output)
    assert parsed["level"] == "warn"
    assert parsed["event"] == "check_failed"
    assert "wazuh-secret-value" not in parsed["error"]
    assert "***REDACTED***" in parsed["error"]
