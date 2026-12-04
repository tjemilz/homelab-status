"""Configuration loading and strict target validation for homelab-status."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import yaml


@dataclass(frozen=True)
class Settings:
    """Runtime configuration resolved from environment variables."""

    targets_file: Path
    db_path: Path
    check_interval_seconds: int = 60
    check_timeout_seconds: float = 5.0
    retention_days: int = 7

    @classmethod
    def from_env(cls) -> Settings:
        """Create settings from environment variables with safe defaults."""
        interval = max(5, int(os.environ.get("CHECK_INTERVAL_SECONDS", "60")))
        timeout = max(0.5, float(os.environ.get("CHECK_TIMEOUT_SECONDS", "5.0")))
        retention = max(1, int(os.environ.get("RETENTION_DAYS", "7")))
        return cls(
            targets_file=Path(os.environ.get("TARGETS_FILE", "/config/targets.yaml")),
            db_path=Path(os.environ.get("DB_PATH", "/data/status.db")),
            check_interval_seconds=interval,
            check_timeout_seconds=timeout,
            retention_days=retention,
        )


@dataclass(frozen=True)
class TargetConfig:
    """Validated HTTP check target entry."""

    name: str
    url: str
    expected_status: int = 200


def validate_target_url(raw_url: str) -> str:
    """Validate that a target URL uses http/https and has a non-empty host (SEC-04)."""
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise ValueError("Target URL must be a non-empty string")
    cleaned = raw_url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError(f"Unsupported URL scheme '{parsed.scheme}'; expected http or https")
    if not parsed.hostname:
        raise ValueError("Target URL must include a non-empty hostname")
    return cleaned


def load_targets(path: Path) -> list[TargetConfig]:
    """Load and validate monitoring targets from a YAML file."""
    if not path.exists():
        return []

    raw_text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw_text)
    if data is None:
        return []
    if not isinstance(data, dict):
        raise ValueError("targets.yaml root must be a mapping containing 'targets'")

    raw_targets = data.get("targets", [])
    if raw_targets is None:
        return []
    if not isinstance(raw_targets, list):
        raise ValueError("'targets' in targets.yaml must be a list")

    targets: list[TargetConfig] = []
    seen_names: set[str] = set()
    for index, entry in enumerate(raw_targets):
        if not isinstance(entry, dict):
            raise ValueError(f"Target entry #{index} must be a mapping")

        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"Target entry #{index} must have a non-empty 'name'")
        clean_name = name.strip()
        if clean_name in seen_names:
            raise ValueError(f"Duplicate target name: '{clean_name}'")
        seen_names.add(clean_name)

        url = validate_target_url(entry.get("url", ""))

        expected_raw = entry.get("expected_status", 200)
        if (
            isinstance(expected_raw, bool)
            or not isinstance(expected_raw, int)
            or not (100 <= expected_raw <= 599)
        ):
            raise ValueError(
                f"Target '{clean_name}' has invalid expected_status: {expected_raw!r}"
            )

        targets.append(TargetConfig(name=clean_name, url=url, expected_status=expected_raw))

    return targets


def get_file_mtime(path: Path) -> float | None:
    """Return file mtime in seconds or None if the file does not exist."""
    try:
        return path.stat().st_mtime
    except FileNotFoundError:
        return None
