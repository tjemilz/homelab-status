"""Structured JSON logging with secret redaction for homelab-status."""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import UTC, datetime
from typing import Any, TextIO

_REDACTED = "***REDACTED***"

_SECRET_ENV_KEYS = (
    "CLOUDFLARE_TUNNEL_TOKEN",
    "TUNNEL_TOKEN",
    "WAZUH_TOKEN",
    "PROXMOX_TOKEN",
    "API_TOKEN",
    "SECRET_KEY",
)

_URL_CREDENTIALS_RE = re.compile(r"(https?://)([^:@/\s]+):([^@/\s]+)@", re.IGNORECASE)
_BEARER_RE = re.compile(r"\b(Bearer)\s+[A-Za-z0-9._\-+/=]{6,}", re.IGNORECASE)
_KV_SECRET_RE = re.compile(
    r"\b(token|secret|password|passwd|api[_-]?key)\s*([=:])\s*([^\s,;\"']+)",
    re.IGNORECASE,
)


def _collect_env_secrets() -> list[str]:
    """Return non-empty secret values from known environment variables."""
    secrets: list[str] = []
    for key in _SECRET_ENV_KEYS:
        val = os.environ.get(key, "").strip()
        if len(val) >= 6:
            secrets.append(val)
    extra = os.environ.get("REDACT_VALUES", "")
    for item in extra.split(","):
        cleaned = item.strip()
        if len(cleaned) >= 6:
            secrets.append(cleaned)
    return secrets


def redact_string(value: str, extra_secrets: list[str] | None = None) -> str:
    """Redact credentials, bearer tokens, and configured secret values from text."""
    redacted = _URL_CREDENTIALS_RE.sub(rf"\1{_REDACTED}:{_REDACTED}@", value)
    redacted = _BEARER_RE.sub(rf"\1 {_REDACTED}", redacted)
    redacted = _KV_SECRET_RE.sub(rf"\1\2{_REDACTED}", redacted)
    for secret in extra_secrets if extra_secrets is not None else _collect_env_secrets():
        if secret in redacted:
            redacted = redacted.replace(secret, _REDACTED)
    return redacted


def sanitize_value(value: Any, extra_secrets: list[str] | None = None) -> Any:
    """Recursively redact sensitive strings inside dicts, lists, and scalars."""
    secrets = extra_secrets if extra_secrets is not None else _collect_env_secrets()
    if isinstance(value, str):
        return redact_string(value, secrets)
    if isinstance(value, dict):
        return {str(k): sanitize_value(v, secrets) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [sanitize_value(item, secrets) for item in value]
    return value


def format_json_event(
    level: str,
    event: str,
    ts: datetime | None = None,
    **fields: Any,
) -> str:
    """Build a single-line JSON log record matching Wazuh ingestion format."""
    timestamp = (ts or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    secrets = _collect_env_secrets()
    payload: dict[str, Any] = {
        "ts": timestamp,
        "level": level.lower(),
        "event": event,
    }
    for key, val in fields.items():
        if val is not None:
            payload[key] = sanitize_value(val, secrets)
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def log_event(
    level: str,
    event: str,
    stream: TextIO | None = None,
    **fields: Any,
) -> None:
    """Write a single-line structured JSON event to stdout (or provided stream)."""
    target_stream = stream if stream is not None else sys.stdout
    line = format_json_event(level=level, event=event, **fields)
    target_stream.write(f"{line}\n")
    target_stream.flush()
