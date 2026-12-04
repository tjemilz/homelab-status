"""Background HTTP availability worker and hot-reload target registry."""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from src.config import Settings, TargetConfig, get_file_mtime, load_targets
from src.db import StatusDatabase
from src.logging import log_event


@dataclass(frozen=True)
class CheckResult:
    """Single HTTP check outcome."""

    target_name: str
    checked_at: datetime
    is_up: bool
    status_code: int | None
    latency_ms: int
    error: str | None = None


class TargetRegistry:
    """Thread-safe container for configured targets supporting hot reload (EF-10)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._lock = threading.Lock()
        self._targets: list[TargetConfig] = []
        self._last_mtime: float | None = None

    def get_targets(self) -> list[TargetConfig]:
        """Return a snapshot list of active targets."""
        with self._lock:
            return list(self._targets)

    def load_initial(self) -> None:
        """Load targets on startup, logging config_loaded or config_error."""
        try:
            loaded = load_targets(self._settings.targets_file)
            mtime = get_file_mtime(self._settings.targets_file)
        except Exception as exc:
            log_event("error", "config_error", error=str(exc))
            with self._lock:
                self._targets = []
                self._last_mtime = get_file_mtime(self._settings.targets_file)
            return

        with self._lock:
            self._targets = loaded
            self._last_mtime = mtime
        log_event("info", "config_loaded", targets_count=len(loaded))

    def reload(self) -> bool:
        """Reload targets.yaml, preserving existing targets if the new config is invalid."""
        try:
            loaded = load_targets(self._settings.targets_file)
            mtime = get_file_mtime(self._settings.targets_file)
        except Exception as exc:
            log_event("error", "config_reload_failed", error=str(exc))
            return False

        with self._lock:
            self._targets = loaded
            self._last_mtime = mtime
        log_event("info", "config_loaded", targets_count=len(loaded))
        return True

    def reload_if_changed(self) -> bool:
        """Reload targets.yaml if its modification time changed."""
        current_mtime = get_file_mtime(self._settings.targets_file)
        with self._lock:
            previous_mtime = self._last_mtime
        if current_mtime != previous_mtime:
            return self.reload()
        return False


async def check_target(
    client: httpx.AsyncClient,
    target: TargetConfig,
    timeout_seconds: float,
) -> CheckResult:
    """Perform a single HTTP GET check against a target and log structured JSON."""
    start = time.perf_counter()
    checked_at = datetime.now(UTC)

    try:
        response = await client.get(target.url, timeout=timeout_seconds, follow_redirects=False)
        latency_ms = max(0, round((time.perf_counter() - start) * 1000))
        if response.status_code == target.expected_status:
            log_event(
                "info",
                "check_ok",
                target=target.name,
                status_code=response.status_code,
                latency_ms=latency_ms,
            )
            return CheckResult(
                target_name=target.name,
                checked_at=checked_at,
                is_up=True,
                status_code=response.status_code,
                latency_ms=latency_ms,
            )

        error_msg = f"unexpected_status_{response.status_code}"
        log_event(
            "warn",
            "check_failed",
            target=target.name,
            status_code=response.status_code,
            latency_ms=latency_ms,
            error=error_msg,
        )
        return CheckResult(
            target_name=target.name,
            checked_at=checked_at,
            is_up=False,
            status_code=response.status_code,
            latency_ms=latency_ms,
            error=error_msg,
        )
    except httpx.TimeoutException:
        latency_ms = max(0, round((time.perf_counter() - start) * 1000))
        log_event(
            "warn",
            "check_failed",
            target=target.name,
            latency_ms=latency_ms,
            error="timeout",
        )
        return CheckResult(
            target_name=target.name,
            checked_at=checked_at,
            is_up=False,
            status_code=None,
            latency_ms=latency_ms,
            error="timeout",
        )
    except httpx.RequestError as exc:
        latency_ms = max(0, round((time.perf_counter() - start) * 1000))
        error_msg = type(exc).__name__
        log_event(
            "warn",
            "check_failed",
            target=target.name,
            latency_ms=latency_ms,
            error=error_msg,
        )
        return CheckResult(
            target_name=target.name,
            checked_at=checked_at,
            is_up=False,
            status_code=None,
            latency_ms=latency_ms,
            error=error_msg,
        )


class CheckWorker:
    """Periodic worker executing target checks, persisting results, and purging old data."""

    def __init__(
        self,
        settings: Settings,
        registry: TargetRegistry,
        db: StatusDatabase,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._registry = registry
        self._db = db
        self._external_client = http_client

    async def run_once(self) -> list[CheckResult]:
        """Run one check cycle across all configured targets and purge expired history."""
        self._registry.reload_if_changed()
        targets = self._registry.get_targets()
        if not targets:
            self._db.purge_old_checks(self._settings.retention_days)
            return []

        if self._external_client is not None:
            results = await self._execute_checks(self._external_client, targets)
        else:
            async with httpx.AsyncClient() as client:
                results = await self._execute_checks(client, targets)

        for result in results:
            self._db.record_check(
                target_name=result.target_name,
                checked_at=result.checked_at,
                is_up=result.is_up,
                status_code=result.status_code,
                latency_ms=result.latency_ms,
                error=result.error,
            )

        self._db.purge_old_checks(self._settings.retention_days)
        return results

    async def _execute_checks(
        self, client: httpx.AsyncClient, targets: list[TargetConfig]
    ) -> list[CheckResult]:
        tasks = [
            check_target(client, target, self._settings.check_timeout_seconds) for target in targets
        ]
        return list(await asyncio.gather(*tasks))

    async def run_loop(self, stop_event: asyncio.Event) -> None:
        """Continuously run check cycles until stop_event is set."""
        while not stop_event.is_set():
            try:
                await self.run_once()
            except Exception as exc:
                log_event("error", "worker_cycle_error", error=str(exc))
            try:
                await asyncio.wait_for(
                    stop_event.wait(), timeout=float(self._settings.check_interval_seconds)
                )
            except TimeoutError:
                continue
