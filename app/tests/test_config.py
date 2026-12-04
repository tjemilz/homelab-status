"""Tests for configuration loading and SEC-04 target validation."""

from pathlib import Path

import pytest

from src.config import Settings, load_targets, validate_target_url


def test_validate_target_url_accepts_http_and_https() -> None:
    http_url = "http://192.168.1.10:8080/health"
    assert validate_target_url(http_url) == http_url
    assert validate_target_url("  https://proxmox.home.arpa:8006  ") == (
        "https://proxmox.home.arpa:8006"
    )


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "ftp://files.local",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "https:///missing-host",
        "proxmox.local:8006",
    ],
)
def test_validate_target_url_rejects_invalid_urls(bad_url: str) -> None:
    with pytest.raises(ValueError):
        validate_target_url(bad_url)


def test_load_targets_valid_yaml(tmp_path: Path) -> None:
    cfg = tmp_path / "targets.yaml"
    cfg.write_text(
        """
targets:
  - name: wazuh
    url: https://wazuh.internal
    expected_status: 200
  - name: proxmox
    url: https://10.0.0.2:8006
""",
        encoding="utf-8",
    )
    targets = load_targets(cfg)
    assert len(targets) == 2
    assert targets[0].name == "wazuh"
    assert targets[0].expected_status == 200
    assert targets[1].name == "proxmox"
    assert targets[1].expected_status == 200


def test_load_targets_missing_or_empty_returns_empty_list(tmp_path: Path) -> None:
    assert load_targets(tmp_path / "nonexistent.yaml") == []
    empty_file = tmp_path / "empty.yaml"
    empty_file.write_text("", encoding="utf-8")
    assert load_targets(empty_file) == []


def test_load_targets_rejects_duplicate_names_and_bad_status(tmp_path: Path) -> None:
    dup_file = tmp_path / "dup.yaml"
    dup_file.write_text(
        """
targets:
  - name: app
    url: https://a.local
  - name: app
    url: https://b.local
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate"):
        load_targets(dup_file)

    bad_status_file = tmp_path / "bad_status.yaml"
    bad_status_file.write_text(
        """
targets:
  - name: app
    url: https://a.local
    expected_status: 999
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="expected_status"):
        load_targets(bad_status_file)


def test_settings_from_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("TARGETS_FILE", str(tmp_path / "t.yaml"))
    monkeypatch.setenv("DB_PATH", str(tmp_path / "db.sqlite"))
    monkeypatch.setenv("CHECK_INTERVAL_SECONDS", "30")
    monkeypatch.setenv("CHECK_TIMEOUT_SECONDS", "2.5")
    monkeypatch.setenv("RETENTION_DAYS", "14")

    settings = Settings.from_env()
    assert settings.targets_file == tmp_path / "t.yaml"
    assert settings.db_path == tmp_path / "db.sqlite"
    assert settings.check_interval_seconds == 30
    assert settings.check_timeout_seconds == 2.5
    assert settings.retention_days == 14
