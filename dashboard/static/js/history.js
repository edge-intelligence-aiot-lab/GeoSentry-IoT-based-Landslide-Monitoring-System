/* Historical Telemetry page (Table 3.6): the ledger of stored readings and predictions. */
"use strict";

(() => {
  const { el, fmt, feature, statusChip } = GS;
  const $ = (id) => document.getElementById(id);
  const ALERTS = { model: "Model", edge: "Node buzzer", "model+edge": "Model and node" };
  const SOURCES = { simulated: "Simulated", lorawan: "LoRaWAN" };
  const REFRESH_MS = 5000;
  const view = { status: "all", limit: 50, offset: 0, total: 0, busy: false };

  // cls: "num" for right-aligned figures, "mono" for log values that read left to right (time, node and frame).
  const td = (text, cls = null) => el("td", { class: cls, text });

  function row(r) {
    const driver = r.top_driver ? `${feature(r.top_driver).label} ${fmt.signedPct(r.top_driver_percent, 0)}` : "—";
    return el(
      "tr",
      {},
      td(fmt.dateTime(r.timestamp), "mono"),
      td(`#${r.reading_id}`, "num"),
      el("td", {}, statusChip(r.risk_status)),
      td(fmt.percent(r.risk_probability), "num"),
      td(fmt.fixed(r.soil_moisture_pct, 0), "num"),
      td(fmt.fixed(r.rain_intensity_pct, 0), "num"),
      td(fmt.fixed(r.rainfall_mm, 0), "num"),
      td(fmt.fixed(r.tilt_change_deg, 1), "num"),
      td(fmt.fixed(r.slope_angle_deg, 1), "num"),
      td(String(r.vibration_state), "num"),
      td(r.alert_source ? ALERTS[r.alert_source] || r.alert_source : "—"),
      td(driver),
      td(String(r.moisture_analog), "num"),
      td(String(r.raindrop_analog), "num"),
      td(`${r.node_id} · ${r.seq}`, "mono"),
      td(SOURCES[r.source] || r.source),
    );
  }

  // quiet: background refresh, so the table does not dim every few seconds.
  async function load(quiet = false) {
    if (view.busy) return;
    view.busy = true;
    if (!quiet) $("ledger-wrap").classList.add("is-loading");
    try {
      const query = new URLSearchParams({ status: view.status, limit: view.limit, offset: view.offset });
      const res = await fetch(`/api/history?${query}`, { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      view.total = data.total;
      $("ledger-body").replaceChildren(
        ...(data.rows.length
          ? data.rows.map(row)
          : [el("tr", {}, el("td", { class: "empty", colspan: "16", text: "No readings match this filter yet." }))]),
      );
      const first = view.total ? view.offset + 1 : 0;
      const last = Math.min(view.offset + view.limit, view.total);
      $("pager-label").textContent = `${fmt.count(first)}–${fmt.count(last)} of ${fmt.count(view.total)} readings`;
      $("newer").disabled = view.offset === 0;
      $("older").disabled = view.offset + view.limit >= view.total;
    } catch (err) {
      $("pager-label").textContent = `Could not load the ledger (${err.message}).`;
    } finally {
      view.busy = false;
      $("ledger-wrap").classList.remove("is-loading");
    }
  }

  function applyFilters() {
    view.status = $("f-status").value;
    view.limit = Number($("f-limit").value);
    view.offset = 0;
    $("csv-link").href = `/api/history.csv?status=${encodeURIComponent(view.status)}`;
    load();
  }

  $("f-status").addEventListener("change", applyFilters);
  $("f-limit").addEventListener("change", applyFilters);
  $("newer").addEventListener("click", () => {
    view.offset = Math.max(0, view.offset - view.limit);
    load();
  });
  $("older").addEventListener("click", () => {
    view.offset += view.limit;
    load();
  });

  // Refresh only the newest page, so paging back through older rows is never disturbed.
  setInterval(() => {
    if ($("f-live").checked && view.offset === 0 && document.visibilityState === "visible") load(true);
  }, REFRESH_MS);

  applyFilters();
})();
