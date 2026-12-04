(() => {
  const REFRESH_INTERVAL_MS = 30000;

  function escapeText(value) {
    return value === null || value === undefined ? "" : String(value);
  }

  function createEl(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function buildMetric(label, value) {
    const wrapper = document.createElement("div");
    wrapper.appendChild(createEl("dt", "", label));
    wrapper.appendChild(createEl("dd", "", value));
    return wrapper;
  }

  function renderCard(item) {
    const card = createEl("article", "target-card");

    const header = createEl("div", "target-header");
    const titleGroup = createEl("div", "target-title");
    const statusLower = escapeText(item.status).toLowerCase();
    titleGroup.appendChild(createEl("span", `badge badge-${statusLower}`, escapeText(item.status)));

    const info = document.createElement("div");
    info.appendChild(createEl("h2", "", escapeText(item.name)));
    info.appendChild(createEl("p", "target-url", escapeText(item.url)));
    if (item.error) {
      info.appendChild(createEl("div", "target-error", escapeText(item.error)));
    }
    titleGroup.appendChild(info);
    header.appendChild(titleGroup);

    const metrics = createEl("dl", "target-metrics");
    metrics.appendChild(
      buildMetric("Code", item.status_code !== null ? String(item.status_code) : "—")
    );
    metrics.appendChild(
      buildMetric("Latence", item.latency_ms !== null ? `${item.latency_ms} ms` : "—")
    );
    metrics.appendChild(
      buildMetric(
        "Uptime 24h",
        item.uptime_24h_pct !== null ? `${Number(item.uptime_24h_pct).toFixed(1)}%` : "—"
      )
    );
    metrics.appendChild(
      buildMetric("Dernier check", item.last_checked_at ? item.last_checked_at : "En attente")
    );
    header.appendChild(metrics);
    card.appendChild(header);

    const timelineWrapper = createEl("div", "timeline-wrapper");
    timelineWrapper.appendChild(createEl("span", "timeline-label", "24h"));
    const timeline = createEl("div", "timeline");
    timeline.setAttribute("aria-label", "Historique 24h");

    for (const slot of item.timeline_24h || []) {
      const slotEl = createEl("span", `slot slot-${escapeText(slot.status)}`);
      const avgLat = slot.avg_latency_ms !== null ? ` · ${slot.avg_latency_ms} ms` : "";
      slotEl.title = `${slot.bucket_start} | ${slot.ok_count}/${slot.checks_count} OK${avgLat}`;
      timeline.appendChild(slotEl);
    }

    timelineWrapper.appendChild(timeline);
    timelineWrapper.appendChild(createEl("span", "timeline-label", "Maintenant"));
    card.appendChild(timelineWrapper);

    return card;
  }

  async function refreshStatus() {
    try {
      const response = await fetch("/api/status", { cache: "no-store" });
      if (!response.ok) return;
      const payload = await response.json();

      document.getElementById("count-up").textContent = String(payload.summary.up);
      document.getElementById("count-down").textContent = String(payload.summary.down);
      document.getElementById("count-total").textContent = String(payload.summary.total);
      document.getElementById("generated-at").textContent = payload.generated_at;

      const list = document.getElementById("targets-list");
      list.replaceChildren();
      if (!payload.targets.length) {
        const empty = createEl("div", "empty-state", "Aucune cible configurée dans targets.yaml.");
        list.appendChild(empty);
        return;
      }
      for (const item of payload.targets) {
        list.appendChild(renderCard(item));
      }
    } catch (_err) {
      // Keep current rendered state if a transient refresh fails.
    }
  }

  window.setInterval(refreshStatus, REFRESH_INTERVAL_MS);
})();
