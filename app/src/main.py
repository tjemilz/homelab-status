"""FastAPI application entrypoint, HTTP endpoints, security headers, and HTML dashboard."""

from __future__ import annotations

import asyncio
import contextlib
import html
import signal
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from src.config import Settings
from src.db import StatusDatabase
from src.logging import log_event
from src.worker import CheckWorker, TargetRegistry

_STATIC_DIR = Path(__file__).resolve().parent / "static"

_CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)


def _build_status_payload(
    registry: TargetRegistry,
    db: StatusDatabase,
    settings: Settings,
) -> dict[str, Any]:
    """Assemble current status and 24h timeline payload for all configured targets."""
    targets = registry.get_targets()
    names = [t.name for t in targets]
    latest_map = db.get_latest_by_target(names)
    summaries_map = db.get_24h_summaries(names)

    items: list[dict[str, Any]] = []
    up_count = 0
    down_count = 0

    for target in targets:
        latest = latest_map.get(target.name)
        summary = summaries_map.get(target.name, {"uptime_24h_pct": None, "timeline_24h": []})

        if latest is None:
            status_label = "UNKNOWN"
        elif latest["is_up"]:
            status_label = "UP"
            up_count += 1
        else:
            status_label = "DOWN"
            down_count += 1

        items.append(
            {
                "name": target.name,
                "url": target.url,
                "expected_status": target.expected_status,
                "status": status_label,
                "status_code": latest["status_code"] if latest else None,
                "latency_ms": latest["latency_ms"] if latest else None,
                "last_checked_at": latest["checked_at"] if latest else None,
                "error": latest["error"] if latest else None,
                "uptime_24h_pct": summary["uptime_24h_pct"],
                "timeline_24h": summary["timeline_24h"],
            }
        )

    return {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "check_interval_seconds": settings.check_interval_seconds,
        "retention_days": settings.retention_days,
        "summary": {
            "total": len(items),
            "up": up_count,
            "down": down_count,
            "unknown": len(items) - up_count - down_count,
        },
        "targets": items,
    }


def _render_dashboard_html(payload: dict[str, Any]) -> str:
    """Render an escaped, self-contained HTML dashboard with 24h timelines."""
    summary = payload["summary"]
    rows_html: list[str] = []

    for item in payload["targets"]:
        status_lower = item["status"].lower()
        name_esc = html.escape(item["name"])
        url_esc = html.escape(item["url"])
        status_esc = html.escape(item["status"])
        code_text = str(item["status_code"]) if item["status_code"] is not None else "—"
        latency_text = f"{item['latency_ms']} ms" if item["latency_ms"] is not None else "—"
        checked_text = (
            html.escape(item["last_checked_at"]) if item["last_checked_at"] else "En attente"
        )
        uptime_text = (
            f"{item['uptime_24h_pct']:.1f}%" if item["uptime_24h_pct"] is not None else "—"
        )
        error_html = (
            f'<div class="target-error">{html.escape(item["error"])}</div>'
            if item["error"]
            else ""
        )

        slots_html: list[str] = []
        for slot in item["timeline_24h"]:
            slot_status = html.escape(slot["status"])
            avg_lat = (
                f" · {slot['avg_latency_ms']} ms" if slot["avg_latency_ms"] is not None else ""
            )
            tooltip = (
                f"{html.escape(slot['bucket_start'])} | "
                f"{slot['ok_count']}/{slot['checks_count']} OK{avg_lat}"
            )
            slots_html.append(
                f'<span class="slot slot-{slot_status}" title="{tooltip}"></span>'
            )

        rows_html.append(
            f"""
            <article class="target-card">
              <div class="target-header">
                <div class="target-title">
                  <span class="badge badge-{status_lower}">{status_esc}</span>
                  <div>
                    <h2>{name_esc}</h2>
                    <p class="target-url">{url_esc}</p>
                    {error_html}
                  </div>
                </div>
                <dl class="target-metrics">
                  <div><dt>Code</dt><dd>{html.escape(code_text)}</dd></div>
                  <div><dt>Latence</dt><dd>{html.escape(latency_text)}</dd></div>
                  <div><dt>Uptime 24h</dt><dd>{html.escape(uptime_text)}</dd></div>
                  <div><dt>Dernier check</dt><dd>{checked_text}</dd></div>
                </dl>
              </div>
              <div class="timeline-wrapper">
                <span class="timeline-label">24h</span>
                <div class="timeline" aria-label="Historique 24h">{''.join(slots_html)}</div>
                <span class="timeline-label">Maintenant</span>
              </div>
            </article>
            """
        )

    empty_state = (
        '<div class="empty-state">Aucune cible configurée dans <code>targets.yaml</code>.</div>'
        if not rows_html
        else "".join(rows_html)
    )

    return f"""<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Homelab Status</title>
  <link rel="stylesheet" href="/static/style.css">
</head>
<body>
  <main class="container">
    <header class="topbar">
      <div>
        <h1>Homelab Status</h1>
        <p class="subtitle">
          Supervision HTTP · intervalle {payload['check_interval_seconds']} s ·
          rétention {payload['retention_days']} j
        </p>
      </div>
      <div class="summary-pills">
        <span class="pill pill-up">UP: <strong id="count-up">{summary['up']}</strong></span>
        <span class="pill pill-down">DOWN: <strong id="count-down">{summary['down']}</strong></span>
        <span class="pill pill-total">
          Total: <strong id="count-total">{summary['total']}</strong>
        </span>
      </div>
    </header>

    <section id="targets-list" class="targets-list">
      {empty_state}
    </section>

    <footer class="footer">
      <span>
        Dernière mise à jour :
        <time id="generated-at">{html.escape(payload['generated_at'])}</time>
      </span>
      <span>Rafraîchissement auto : 30 s</span>
    </footer>
  </main>
  <script src="/static/app.js" defer></script>
</body>
</html>
"""


def create_app(
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
    start_worker: bool = True,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    resolved_settings = settings or Settings.from_env()
    db = StatusDatabase(resolved_settings.db_path)
    registry = TargetRegistry(resolved_settings)
    registry.load_initial()
    worker = CheckWorker(
        settings=resolved_settings,
        registry=registry,
        db=db,
        http_client=http_client,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        stop_event = asyncio.Event()
        worker_task: asyncio.Task[None] | None = None

        loop = asyncio.get_running_loop()
        if hasattr(signal, "SIGHUP"):
            with contextlib.suppress(NotImplementedError, RuntimeError):
                loop.add_signal_handler(signal.SIGHUP, registry.reload)

        if start_worker:
            worker_task = asyncio.create_task(worker.run_loop(stop_event))

        try:
            yield
        finally:
            stop_event.set()
            if worker_task is not None:
                worker_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await worker_task
            if hasattr(signal, "SIGHUP"):
                with contextlib.suppress(NotImplementedError, RuntimeError):
                    loop.remove_signal_handler(signal.SIGHUP)
            db.close()

    app = FastAPI(
        title="homelab-status",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.db = db
    app.state.registry = registry
    app.state.worker = worker

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next: Any) -> Response:
        response: Response = await call_next(request)
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = _CSP_HEADER
        if "server" in response.headers:
            del response.headers["server"]
        return response

    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def dashboard() -> HTMLResponse:
        payload = _build_status_payload(registry, db, resolved_settings)
        return HTMLResponse(content=_render_dashboard_html(payload))

    @app.get("/api/status")
    async def api_status() -> JSONResponse:
        payload = _build_status_payload(registry, db, resolved_settings)
        return JSONResponse(content=payload)

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        if db.ping():
            return JSONResponse(content={"status": "ok"}, status_code=200)
        log_event("error", "healthz_db_failed")
        return JSONResponse(content={"status": "error"}, status_code=503)

    return app


app = create_app()
