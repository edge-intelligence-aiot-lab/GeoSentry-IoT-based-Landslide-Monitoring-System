/* Live page: risk banner, gauges and time series (Real-Time Telemetry pane) and the SHAP pane (Table 3.6). */
"use strict";

(() => {
  const { el, svg, icon, fmt, tip, hookTip, textWidth, table, FEATURES, feature, STATUS } = GS;
  const $ = (id) => document.getElementById(id);
  const WINDOW_MS = 10 * 60 * 1000;
  const timeOf = (p) => Date.parse(p.timestamp);

  const state = {
    config: null,
    series: [],
    latest: null,
    explanation: null,
    summary: { since: null, count: 0, sums: {} },
    offsetMs: 0, // server clock minus browser clock
    ready: false, // a snapshot has been loaded at least once
    loading: false, // a snapshot request is in flight
    pending: [], // live events held back until the snapshot they follow has arrived
    announced: null, // the risk status last read out to screen readers
  };
  const now = () => Date.now() + state.offsetMs;

  /* ================= data ================= */

  async function loadState() {
    state.loading = true;
    try {
      const res = await fetch("/api/state?minutes=10", { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const s = data.shap_summary;
      state.config = data.config;
      state.offsetMs = Date.parse(data.server_time) - Date.now();
      state.series = data.series;
      state.latest = data.latest || data.series[data.series.length - 1] || null;
      state.explanation = data.last_explanation;
      state.summary = {
        since: s.since,
        count: s.count,
        sums: Object.fromEntries(Object.entries(s.mean_abs_shap).map(([k, mean]) => [k, mean * s.count])),
      };
      state.ready = true;
    } finally {
      state.loading = false;
      // Events that arrived while the request was in flight; apply() skips the ones the snapshot already has.
      if (state.ready) {
        state.pending.splice(0).forEach(apply);
        renderAll();
      }
    }
  }

  let retryTimer = 0;
  function boot() {
    clearTimeout(retryTimer);
    if (state.loading) return;
    loadState().catch((err) => {
      $("banner-meta").textContent = `Could not load the dashboard state (${err.message}). Retrying…`;
      retryTimer = setTimeout(boot, 3000);
    });
  }

  function apply(ev) {
    const last = state.series[state.series.length - 1];
    if (last && ev.reading_id <= last.reading_id) return; // already in the snapshot
    state.series.push(ev);
    const cutoff = now() - WINDOW_MS - 60000;
    while (state.series.length && timeOf(state.series[0]) < cutoff) state.series.shift();
    state.latest = ev;
    if (ev.explanation) {
      state.explanation = ev.explanation;
      state.summary.count += 1;
      for (const c of ev.explanation.contributions) {
        state.summary.sums[c.sensor_name] = (state.summary.sums[c.sensor_name] || 0) + Math.abs(c.shap_value);
      }
    }
  }

  function connect() {
    const source = new EventSource("/api/stream");
    let dropped = false;
    source.addEventListener("open", () => {
      setConnection("live");
      if (dropped) {
        dropped = false;
        boot(); // resynchronise after a server restart or a network drop
      }
    });
    source.addEventListener("error", () => {
      dropped = true;
      setConnection("reconnecting");
    });
    source.addEventListener("reading", (msg) => {
      const ev = JSON.parse(msg.data);
      blink();
      if (!state.ready || state.loading) {
        state.pending.push(ev);
        return;
      }
      apply(ev);
      renderAll();
    });
  }

  function setConnection(mode) {
    $("conn").dataset.state = mode;
    $("conn-label").textContent = { live: "Live", reconnecting: "Reconnecting" }[mode] || "Connecting";
  }

  // The connection dot flickers when a reading arrives, like the activity lamp on a data logger.
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  function blink() {
    if (!calm.matches) $("conn").firstElementChild.animate([{ opacity: 0.15 }, { opacity: 1 }], { duration: 700, easing: "ease-out" });
  }

  function renderAll() {
    if (!state.config) return;
    renderBanner();
    renderGauges();
    renderSeries();
    renderXai();
  }

  /* ================= risk banner ================= */

  function topDriver(explanation, readingId) {
    if (!explanation || explanation.reading_id !== readingId) return null;
    return explanation.contributions.reduce((a, b) =>
      Math.abs(b.contribution_percent) > Math.abs(a.contribution_percent) ? b : a,
    );
  }

  function renderBanner() {
    const p = state.latest;
    const cfg = state.config;
    const banner = $("banner");
    $("risk-thresholds").textContent =
      `Watch from ${fmt.percent(cfg.watch_threshold, 0)} · warning and SHAP from ${fmt.percent(cfg.warn_threshold, 0)}`;
    renderScale(p);
    renderInputs(p);
    if (!p) {
      banner.dataset.status = "NONE";
      $("banner-meta").textContent = "Waiting for the first reading";
      return;
    }
    const st = STATUS[p.risk_status];
    banner.dataset.status = p.risk_status;
    $("status-icon").firstElementChild.setAttribute("href", `#${st.icon}`);
    $("status-label").textContent = st.label;
    $("risk-value").replaceChildren(fmt.fixed(p.risk_probability * 100, 1), el("span", { class: "hero-unit", text: "%" }));
    // Each item stays on one line; a narrow screen wraps between items.
    const meta = [
      `Node ${p.node_id}`,
      `reading #${p.reading_id}`,
      fmt.time(p.timestamp),
      p.processing_ms === undefined ? null : `processed in ${fmt.fixed(p.processing_ms, 2)} ms`,
      // Radio signal of a LoRaWAN uplink at the gateway; simulated readings have none.
      p.rssi === null || p.rssi === undefined ? null : `signal ${fmt.unit(p.rssi, "dBm", 0)}, SNR ${fmt.unit(p.snr, "dB", 1)}`,
    ].filter(Boolean);
    $("banner-meta").replaceChildren(...meta.flatMap((text, i) => [i ? " · " : null, el("span", { text })]).filter(Boolean));
    // The banner changes with every reading, so it is not a live region. Screen readers hear status changes only.
    if (p.risk_status !== state.announced) {
      state.announced = p.risk_status;
      $("status-announce").textContent = `Risk status ${st.label}, landslide probability ${fmt.percent(p.risk_probability)}.`;
    }

    const notes = [];
    const age = now() - timeOf(p);
    if (age > Math.max(10000, 5 * cfg.sample_interval_s * 1000)) {
      notes.push(["i-clock", "serious", `No new reading for ${fmt.duration(age)}. Check the node and the gateway.`]);
    }
    if (p.risk_status === "WARNING") {
      // The "why" of the alert: the sensor with the largest share of the SHAP explanation.
      const top = topDriver(state.explanation, p.reading_id);
      const why = top
        ? [" Main driver: ", el("strong", { text: feature(top.sensor_name).label }), ` (${fmt.signedPct(top.contribution_percent, 0)}).`]
        : [];
      notes.push(["i-alert", "critical", ["SHAP explanation computed.", ...why]]);
    } else if (p.risk_status === "WATCH") {
      notes.push(["i-eye", "info", `Elevated risk. SHAP starts at ${fmt.percent(cfg.warn_threshold, 0)}.`]);
    } else {
      notes.push(["i-check", "info", "Below the watch level. The SHAP layer is idle."]);
    }
    if (p.flags & 2) notes.push(["i-bell", "critical", "Node buzzer on: a sensor passed its on-site threshold."]);
    if (p.flags & 1) notes.push(["i-alert", "serious", "The node reports an IMU fault, so tilt and the slope angle are unavailable."]);
    if (p.flags & 4) notes.push(["i-alert", "serious", "The node reports an SD card fault, so local logging has stopped."]);
    $("banner-notes").replaceChildren(
      ...notes.map(([ic, tone, content]) => el("li", { class: `note-${tone}` }, icon(ic), el("span", {}, content))),
    );
  }

  // What the model scored, under the probability: each input as computed from the reading, "no data" when missing.
  function renderInputs(p) {
    const inputs = state.config.model.inputs;
    $("model-inputs").replaceChildren(
      el("span", { class: "inputs-label", text: "Model inputs" }),
      ...inputs.map((i) => el("span", { class: "inputs-item" }, `${feature(i.measure).label} `, el("strong", { text: p ? fmt.feature(i.measure, p[i.measure]) : "—" }))),
    );
  }

  /* The alert scale beside the probability: the Normal, Watch and Warning zones and a pointer at the current value.
     It reads like a hazard rating board; the zone in force is drawn in full colour and named in ink. */
  const SCALE_FONTS = { bound: "10.5px 'IBM Plex Mono', monospace", name: "600 11px 'Barlow Semi Condensed', sans-serif" };

  function renderScale(p) {
    const host = $("risk-scale");
    const width = host.clientWidth;
    if (!width) return;
    const cfg = state.config;
    const zones = [
      { key: "NORMAL", from: 0, to: cfg.watch_threshold },
      { key: "WATCH", from: cfg.watch_threshold, to: cfg.warn_threshold },
      { key: "WARNING", from: cfg.warn_threshold, to: 1 },
    ];
    const BAR_Y = 15;
    const BAR_H = 14;
    const TEXT_Y = BAR_Y + BAR_H + 15;
    const x = (fraction) => fraction * width;
    const active = p ? p.risk_status : null;
    const kids = [];
    for (const z of zones) {
      // 2 px of surface between neighbouring zones.
      const x0 = x(z.from) + (z.from > 0 ? 1 : 0);
      const x1 = x(z.to) - (z.to < 1 ? 1 : 0);
      const cls = `zone zone-${z.key.toLowerCase()}${z.key === active ? " is-active" : ""}`;
      kids.push(svg("rect", { class: cls, x: x0, y: BAR_Y, width: Math.max(0, x1 - x0), height: BAR_H }));
    }
    // The bounds (0, the two thresholds, 100) under the bar, then each zone's name where it fits between them.
    const taken = [];
    const bounds = [0, cfg.watch_threshold, cfg.warn_threshold, 1];
    bounds.forEach((b, i) => {
      const text = String(Math.round(b * 100));
      const w = textWidth(text, SCALE_FONTS.bound);
      const anchor = i === 0 ? "start" : i === bounds.length - 1 ? "end" : "middle";
      const left = anchor === "start" ? x(b) : anchor === "end" ? x(b) - w : x(b) - w / 2;
      taken.push([left, left + w]);
      kids.push(svg("text", { class: "zone-bound", x: x(b), y: TEXT_Y, "text-anchor": anchor, text }));
    });
    for (const z of zones) {
      const name = STATUS[z.key].label.toUpperCase();
      const w = textWidth(name, SCALE_FONTS.name) + name.length * 0.9; // + the 0.08em letter spacing
      const cx = x((z.from + z.to) / 2);
      if (taken.some(([a, b]) => cx - w / 2 - 6 < b && cx + w / 2 + 6 > a)) continue;
      const cls = `zone-name${z.key === active ? " is-active" : ""}`;
      kids.push(svg("text", { class: cls, x: cx, y: TEXT_Y, "text-anchor": "middle", text: name }));
    }
    let label = `Alert scale: normal below ${fmt.percent(cfg.watch_threshold, 0)}, watch from ${fmt.percent(cfg.watch_threshold, 0)}, warning from ${fmt.percent(cfg.warn_threshold, 0)}.`;
    if (p) {
      const xm = Math.min(width - 1, Math.max(1, x(p.risk_probability)));
      const needle = { x1: xm, x2: xm, y1: BAR_Y - 3, y2: BAR_Y + BAR_H + 3 };
      kids.push(
        svg("line", { class: "scale-needle-halo", ...needle }),
        svg("line", { class: "scale-needle", ...needle }),
        svg("path", { class: "scale-marker", d: `M${(xm - 6).toFixed(1)} 2h12l-6 9z` }),
      );
      label += ` Now ${fmt.percent(p.risk_probability)}: ${STATUS[p.risk_status].label}.`;
    }
    const height = TEXT_Y + 4;
    host.replaceChildren(svg("svg", { width, height, viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": label }, ...kids));
  }

  /* ================= gauges: linear meters on a ruler, with the node's threshold ================= */

  const GAUGES = [
    { key: "soil_moisture_pct", max: () => 100, threshold: (c) => c.edge.soil_moisture_pct },
    { key: "rain_intensity_pct", max: () => 100, threshold: () => null },
    { key: "tilt_change_deg", max: (v) => Math.max(15, Math.ceil((v || 0) / 5) * 5), threshold: (c) => c.edge.tilt_change_deg },
    { key: "vibration_count", max: (v) => Math.max(20, Math.ceil((v || 0) / 10) * 10), threshold: (c) => c.edge.vibration_count },
  ];
  const METER = { tickTop: 0, tickBottom: 7, barY: 9, barH: 10, textY: 32, height: 35 };

  function buildGauges() {
    $("gauges").replaceChildren(
      ...GAUGES.map((g) =>
        el(
          "div",
          { class: "meter", id: `gauge-${g.key}` },
          el("h2", { class: "meter-label", text: FEATURES[g.key].label }),
          el("p", { class: "meter-value", text: "—" }),
          el("div", { class: "meter-scale" }, svg("svg", { class: "meter-svg", role: "img", height: METER.height })),
          el("p", { class: "meter-caption" }),
          el("p", { class: "meter-flag", hidden: true }),
        ),
      ),
    );
  }

  function renderGauges() {
    const p = state.latest;
    for (const g of GAUGES) {
      const tile = $(`gauge-${g.key}`);
      const [, valueEl, scale, caption, flag] = tile.children;
      const meter = scale.firstElementChild;
      const f = FEATURES[g.key];
      const v = p ? p[g.key] : null;
      const has = v !== null && v !== undefined;
      const max = g.max(v);
      const threshold = g.threshold(state.config);
      let level = "ok";
      if (has && threshold !== null) level = v >= threshold ? "over" : v >= 0.8 * threshold ? "near" : "ok";
      tile.dataset.level = level;

      const num = has ? fmt.fixed(v, f.digits) : "—";
      const unit = !has ? null : f.unit === "pulses" && num === "1" ? "pulse" : f.unit;
      // No null in the list: the DOM's replaceChildren would print it as the text "null" (seen on an IMU fault).
      valueEl.replaceChildren(num, ...(unit ? [el("span", { class: f.unit === "°" ? "meter-unit deg" : "meter-unit", text: unit })] : []));

      // Ink fill on a ruler; the fill turns to a status colour near and over the node threshold (dashed).
      const width = scale.clientWidth;
      if (width) {
        const x = (val) => (Math.min(Math.max(val, 0), max) / max) * width;
        const parts = [];
        for (let i = 0; i <= 10; i++) {
          const major = i % 5 === 0;
          const tx = Math.min(width - 0.5, Math.round(x((i / 10) * max)) + 0.5);
          parts.push(svg("line", { class: major ? "meter-tick major" : "meter-tick", x1: tx, x2: tx, y1: major ? METER.tickTop : 3, y2: METER.tickBottom }));
        }
        parts.push(svg("rect", { class: "meter-track", x: 0, y: METER.barY, width, height: METER.barH }));
        if (has && v > 0) parts.push(svg("rect", { class: "meter-fill", x: 0, y: METER.barY, width: Math.max(1, x(v)), height: METER.barH }));
        if (threshold !== null && threshold <= max) {
          const limit = { x1: x(threshold), x2: x(threshold), y1: METER.barY - 4, y2: METER.barY + METER.barH + 4 };
          parts.push(svg("line", { class: "meter-limit-halo", ...limit }), svg("line", { class: "chart-ref", ...limit }));
        }
        const half = max / 2;
        parts.push(
          svg("text", { class: "meter-num", x: 0, y: METER.textY, text: "0" }),
          svg("text", { class: "meter-num", x: width / 2, y: METER.textY, "text-anchor": "middle", text: fmt.fixed(half, Number.isInteger(half) ? 0 : 1) }),
          svg("text", { class: "meter-num", x: width, y: METER.textY, "text-anchor": "end", text: String(max) }),
        );
        meter.setAttribute("width", width);
        meter.setAttribute("viewBox", `0 0 ${width} ${METER.height}`);
        meter.replaceChildren(...parts);
      }
      meter.setAttribute(
        "aria-label",
        `${f.label} ${fmt.feature(g.key, v)} on a scale of 0 to ${max}` +
          (threshold === null ? "" : `, node threshold ${fmt.feature(g.key, threshold)}`),
      );

      if (threshold === null) {
        caption.textContent = p && p.raw ? `Rain sensor trigger ${p.raw.rain_digital ? "on" : "off"}` : "No node threshold";
      } else {
        caption.textContent = `Node threshold ${fmt.feature(g.key, threshold)}`;
      }
      flag.hidden = level === "ok";
      if (level !== "ok") {
        flag.replaceChildren(
          icon(level === "over" ? "i-alert" : "i-eye"),
          level === "over" ? "Node threshold reached" : "Near node threshold",
        );
      }
    }
  }

  /* ================= time series: small multiples, one shared time axis ================= */

  const SERIES = [
    { key: "risk_probability", label: "Landslide probability", scale: 100, unit: "%", digits: 1, max: 100, step: 50, area: true,
      ref: (c) => ({ value: c.warn_threshold * 100, label: "warning" }) },
    { key: "soil_moisture_pct", label: "Soil moisture", unit: "%", digits: 0, max: 100, step: 50,
      ref: (c) => ({ value: c.edge.soil_moisture_pct, label: "node threshold" }) },
    { key: "rain_intensity_pct", label: "Rainfall intensity", unit: "%", digits: 0, max: 100, step: 50 },
    { key: "tilt_change_deg", label: "Tilt change", unit: "°", digits: 1, max: 15, step: 5,
      ref: (c) => ({ value: c.edge.tilt_change_deg, label: "node threshold" }) },
    { key: "vibration_count", label: "Vibration", unit: "pulses", digits: 0, max: 20, step: 10,
      ref: (c) => ({ value: c.edge.vibration_count, label: "node threshold" }) },
  ];
  const PLOT_H = 54;
  const AXIS_H = 22;
  const LEFT = 34;
  const RIGHT = 12;
  const mult = { rows: [], start: 0, width: 0, hoverId: null, pointer: null, tipShown: false };
  const valueOf = (p, s) => (p[s.key] === null || p[s.key] === undefined ? null : p[s.key] * (s.scale || 1));
  const xAt = (ms) => LEFT + ((ms - mult.start) / WINDOW_MS) * (mult.width - LEFT - RIGHT);

  function buildMultiples() {
    const host = $("multiples");
    for (const [i, s] of SERIES.entries()) {
      const value = el("span", { class: "mult-value" });
      // The threshold is labelled in the header, not on the plot, where the newest data would run through it.
      const ref = s.ref ? el("span", { class: "mult-ref", hidden: true }) : null;
      // Final height up front, so the card does not jump when the first data arrives.
      const height = PLOT_H + (i === SERIES.length - 1 ? AXIS_H : 2);
      const chart = svg("svg", { class: "mult-svg", "aria-hidden": "true", width: "100%", height });
      host.append(
        el(
          "div",
          { class: "mult" },
          el("div", { class: "mult-head" }, el("span", { class: "mult-title" }, el("span", { class: "mult-label", text: s.label }), ref), value),
          chart,
        ),
      );
      mult.rows.push({ s, value, ref, refText: null, chart, hair: null, y: null });
    }
    host.addEventListener("pointermove", (e) => {
      mult.pointer = [e.clientX, e.clientY];
      hoverAt(e.clientX);
    });
    host.addEventListener("pointerleave", clearHover);
    host.addEventListener("blur", clearHover);
    host.addEventListener("keydown", onKey);
  }

  // Split a series into runs so a gap in the data is drawn as a gap, never bridged by a line.
  function runs(points, s, gapMs) {
    const out = [];
    let run = [];
    let prev = null;
    for (const p of points) {
      const v = valueOf(p, s);
      const t = timeOf(p);
      if (v === null || (prev !== null && t - prev > gapMs)) {
        if (run.length) out.push(run);
        run = [];
      }
      if (v !== null) run.push([t, v]);
      prev = t;
    }
    if (run.length) out.push(run);
    return out;
  }

  function renderSeries() {
    const host = $("multiples");
    const width = host.clientWidth;
    if (!width) return;
    const end = now();
    mult.start = end - WINDOW_MS;
    mult.width = width;
    const points = state.series.filter((p) => timeOf(p) >= mult.start);
    const gapMs = Math.max(10000, 3 * state.config.sample_interval_s * 1000);
    const right = width - RIGHT;

    mult.rows.forEach((row, i) => {
      const { s } = row;
      const isLast = i === mult.rows.length - 1;
      const height = PLOT_H + (isLast ? AXIS_H : 2);
      const peak = Math.max(0, ...points.map((p) => valueOf(p, s) ?? 0));
      const yMax = Math.max(s.max, Math.ceil(peak / s.step) * s.step);
      const step = yMax / s.step > 3 ? yMax / 2 : s.step; // at most four labels in the 54 px plot
      const y = (v) => 3 + (1 - v / yMax) * (PLOT_H - 6);
      row.y = y;

      const parts = [];
      for (let tv = 0; tv <= yMax + 1e-9; tv += step) {
        parts.push(svg("line", { class: tv === 0 ? "chart-axis" : "chart-grid", x1: LEFT, x2: right, y1: y(tv), y2: y(tv) }));
        parts.push(svg("text", { class: "chart-tick", x: LEFT - 6, y: y(tv) + 4, "text-anchor": "end", text: String(Math.round(tv)) }));
      }
      const ref = s.ref ? s.ref(state.config) : null;
      const showRef = Boolean(ref && ref.value <= yMax);
      if (showRef) {
        const ry = y(ref.value);
        parts.push(svg("line", { class: "chart-ref", x1: LEFT, x2: right, y1: ry, y2: ry }));
        const text = `${ref.label} ${fmt.unit(ref.value, s.unit, s.unit === "%" ? 0 : s.digits)}`;
        if (text !== row.refText) {
          row.refText = text;
          // The key is drawn with the same class as the line on the plot, so the two always match.
          const key = svg("svg", { class: "ref-key", width: 16, height: 8, "aria-hidden": "true" },
            svg("line", { class: "chart-ref", x1: 0, x2: 16, y1: 4, y2: 4 }));
          row.ref.replaceChildren(key, text);
        }
      }
      if (row.ref) row.ref.hidden = !showRef;
      for (const run of runs(points, s, gapMs)) {
        const xy = run.map(([t, v]) => [xAt(t), y(v)]);
        if (xy.length === 1) {
          parts.push(svg("circle", { class: "chart-dot", cx: xy[0][0], cy: xy[0][1], r: 2 }));
          continue;
        }
        const d = xy.map(([px, py], j) => `${j ? "L" : "M"}${px.toFixed(1)} ${py.toFixed(1)}`).join("");
        if (s.area) {
          const base = y(0).toFixed(1);
          parts.push(svg("path", { class: "chart-area", d: `${d}L${xy[xy.length - 1][0].toFixed(1)} ${base}L${xy[0][0].toFixed(1)} ${base}Z` }));
        }
        parts.push(svg("path", { class: "chart-line", d }));
      }
      if (isLast) {
        // A tick every 2 minutes, or every 4 when the plot is too narrow for five time labels.
        const tick = (right - LEFT) / 5 < 70 ? 4 * 60 * 1000 : 2 * 60 * 1000;
        for (let t = Math.ceil(mult.start / tick) * tick; t <= end; t += tick) {
          const tx = xAt(t);
          if (tx < LEFT + 18 || tx > right - 18) continue;
          parts.push(svg("text", { class: "chart-tick", x: tx, y: PLOT_H + 16, "text-anchor": "middle", text: fmt.clock(t) }));
        }
      }
      row.hair = svg("g", {});
      parts.push(row.hair);
      row.chart.setAttribute("width", width);
      row.chart.setAttribute("height", height);
      row.chart.setAttribute("viewBox", `0 0 ${width} ${height}`);
      row.chart.replaceChildren(...parts);
      row.value.textContent = state.latest ? fmt.unit(valueOf(state.latest, s), s.unit, s.digits) : "—";
    });
    drawHover();
    renderSeriesTable();
  }

  function nearestIndex(ms) {
    const pts = state.series;
    if (!pts.length) return -1;
    let lo = 0;
    let hi = pts.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (timeOf(pts[mid]) < ms) lo = mid + 1;
      else hi = mid;
    }
    if (lo > 0 && ms - timeOf(pts[lo - 1]) < timeOf(pts[lo]) - ms) lo -= 1;
    return lo;
  }

  function hoverAt(clientX) {
    const rect = $("multiples").getBoundingClientRect();
    const ms = mult.start + ((clientX - rect.left - LEFT) / (mult.width - LEFT - RIGHT)) * WINDOW_MS;
    const i = nearestIndex(ms);
    if (i < 0 || timeOf(state.series[i]) < mult.start) {
      clearHover();
      return;
    }
    mult.hoverId = state.series[i].reading_id;
    drawHover();
  }

  // The crosshair finds the time; one tooltip lists every series at that time.
  function drawHover() {
    for (const row of mult.rows) row.hair?.replaceChildren();
    const p = mult.hoverId === null ? null : state.series.find((q) => q.reading_id === mult.hoverId);
    if (!p || timeOf(p) < mult.start) {
      if (mult.tipShown) tip.hide();
      mult.tipShown = false;
      return;
    }
    const x = xAt(timeOf(p));
    for (const row of mult.rows) {
      row.hair.append(svg("line", { class: "xhair-line", x1: x, x2: x, y1: 0, y2: PLOT_H }));
      const v = valueOf(p, row.s);
      if (v !== null) row.hair.append(svg("circle", { class: "xhair-dot", cx: x, cy: row.y(v), r: 4 }));
    }
    const rect = $("multiples").getBoundingClientRect();
    const [px, py] = mult.pointer || [rect.left + x, rect.top + 24];
    tip.show(
      `${fmt.time(p.timestamp)} · ${STATUS[p.risk_status].label}`,
      mult.rows.map(({ s }) => ({ key: "var(--trace)", label: s.label, value: fmt.unit(valueOf(p, s), s.unit, s.digits) })),
      px,
      py,
    );
    mult.tipShown = true;
  }

  function clearHover() {
    mult.hoverId = null;
    mult.pointer = null;
    drawHover();
  }

  function onKey(e) {
    const pts = state.series.filter((p) => timeOf(p) >= mult.start);
    if (!pts.length) return;
    let i = pts.findIndex((q) => q.reading_id === mult.hoverId);
    if (i < 0) i = pts.length; // the first key press starts from the newest reading
    if (e.key === "ArrowLeft") i = Math.max(0, i - 1);
    else if (e.key === "ArrowRight") i = Math.min(pts.length - 1, i + 1);
    else if (e.key === "Home") i = 0;
    else if (e.key === "End") i = pts.length - 1;
    else if (e.key === "Escape") return clearHover();
    else return;
    e.preventDefault();
    mult.pointer = null;
    mult.hoverId = pts[i].reading_id;
    drawHover();
  }

  function renderSeriesTable() {
    if (!$("series-details").open) return;
    const rows = state.series
      .slice(-12)
      .reverse()
      .map((p) => [
        fmt.time(p.timestamp),
        STATUS[p.risk_status].label,
        fmt.percent(p.risk_probability),
        fmt.feature("soil_moisture_pct", p.soil_moisture_pct),
        fmt.feature("rain_intensity_pct", p.rain_intensity_pct),
        fmt.feature("tilt_change_deg", p.tilt_change_deg),
        fmt.feature("vibration_count", p.vibration_count),
      ]);
    $("series-table").replaceChildren(
      table(
        [
          { label: "Time" },
          { label: "Status" },
          { label: "Probability", num: true },
          { label: "Soil moisture", num: true },
          { label: "Rainfall", num: true },
          { label: "Tilt change", num: true },
          { label: "Vibration", num: true },
        ],
        rows,
      ),
    );
  }

  /* ================= SHAP pane ================= */

  const xai = { id: null, width: 0, summaryKey: null };

  function contributionRows(c) {
    return [
      { key: c.shap_value >= 0 ? "var(--raise)" : "var(--lower)", label: "Contribution", value: fmt.signedPct(c.contribution_percent, 1) },
      { key: null, label: "SHAP value", value: fmt.points(c.shap_value, 1) },
      { key: null, label: "Model input", value: fmt.feature(c.sensor_name, c.feature_value) },
    ];
  }

  function renderXai() {
    const e = state.explanation;
    const p = state.latest;
    const warn = fmt.percent(state.config.warn_threshold, 0);
    let line;
    if (!e) line = `Idle. SHAP runs when the landslide probability reaches ${warn}. No alert recorded yet.`;
    else if (p && e.reading_id === p.reading_id)
      line = `Explaining reading #${e.reading_id} from ${fmt.time(e.timestamp)}: probability ${fmt.percent(e.risk_probability)}.`;
    else
      line = `Showing the last alert (reading #${e.reading_id}, ${fmt.duration(now() - Date.parse(e.timestamp))} ago). SHAP is idle while the probability stays under ${warn}.`;
    $("xai-state").textContent = line;

    for (const id of ["force", "force-values", "bars", "xai-details"]) $(id).hidden = !e;
    $("force-empty").hidden = Boolean(e);
    $("bars-empty").hidden = Boolean(e);
    if (!e) $("force-sub").textContent = "";
    const width = $("force").clientWidth;
    if (e && (e.inference_id !== xai.id || width !== xai.width)) {
      xai.id = e.inference_id;
      xai.width = width;
      $("force-sub").textContent = `Reading #${e.reading_id} · ${fmt.time(e.timestamp)}`;
      $("force-values").textContent =
        `Base value E[f(x)] ${fmt.percent(e.base_value)} → output f(x) ${fmt.percent(e.output_value)}. ` +
        "Probability scale: each SHAP value is in percentage points (pts).";
      renderForce(e);
      renderBars(e);
      renderXaiTable(e);
    }
    renderSummary();
  }

  function niceTicks(lo, hi, count) {
    const raw = (hi - lo) / Math.max(1, count);
    const mag = 10 ** Math.floor(Math.log10(raw));
    const norm = raw / mag;
    const step = (norm >= 5 ? 5 : norm >= 2 ? 2 : 1) * mag;
    const ticks = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-6; v += step) ticks.push(Number(v.toFixed(6)));
    return { ticks, step };
  }

  function anchorAt(x, width) {
    if (x < 50) return { x: Math.max(0, x - 6), "text-anchor": "start" };
    if (x > width - 50) return { x: Math.min(width, x + 6), "text-anchor": "end" };
    return { x, "text-anchor": "middle" };
  }

  // Force plot: red segments push from the base value up to f(x), blue ones push down; probability axis, in %.
  function renderForce(e) {
    const host = $("force");
    const width = host.clientWidth;
    if (!width) return;
    const pts = (c) => c.shap_value * 100;
    const parts = e.contributions.filter((c) => Math.abs(c.shap_value) > 1e-9);
    const pos = parts.filter((c) => c.shap_value > 0).sort((a, b) => a.shap_value - b.shap_value);
    const neg = parts.filter((c) => c.shap_value < 0).sort((a, b) => a.shap_value - b.shap_value);
    const up = pos.reduce((t, c) => t + pts(c), 0);
    const down = -neg.reduce((t, c) => t + pts(c), 0);
    const out = e.output_value * 100;
    const base = e.base_value * 100;
    const pad = Math.max(up + down, 1) * 0.04;
    const lo = out - up - pad;
    const hi = out + down + pad;
    const L = 8;
    const R = 8;
    const BAR_Y = 24;
    const BAR_H = 20;
    const H = 92;
    const x = (v) => L + ((v - lo) / (hi - lo)) * (width - L - R);
    const axisY = BAR_Y + BAR_H + 26;

    const kids = [svg("line", { class: "chart-axis", x1: L, x2: width - R, y1: axisY, y2: axisY })];
    const { ticks, step } = niceTicks(lo, hi, Math.max(2, Math.floor(width / 90)));
    const digits = step >= 1 ? 0 : step >= 0.1 ? 1 : 2;
    for (const t of ticks) {
      kids.push(svg("line", { class: "chart-axis", x1: x(t), x2: x(t), y1: axisY, y2: axisY + 4 }));
      kids.push(svg("text", { class: "chart-tick", x: x(t), y: axisY + 16, "text-anchor": "middle", text: fmt.pct(t, digits) }));
    }

    const segments = [];
    let cursor = out - up;
    for (const c of pos) {
      segments.push([c, cursor, cursor + pts(c), "raise"]);
      cursor += pts(c);
    }
    cursor = out;
    for (const c of neg) {
      segments.push([c, cursor, cursor - pts(c), "lower"]);
      cursor -= pts(c);
    }
    for (const [c, v0, v1, kind] of segments) {
      const x0 = x(v0);
      const w = Math.max(1, x(v1) - x0 - 2); // 2 px of surface between neighbouring segments
      const left = kind === "raise" ? x0 : x0 + 2;
      const f = feature(c.sensor_name);
      const reading = fmt.feature(c.sensor_name, c.feature_value);
      const group = svg(
        "g",
        {
          class: "seg-group",
          tabindex: "0",
          role: "img",
          "aria-label": `${f.label} ${reading}: SHAP ${fmt.points(c.shap_value, 1)}, ${fmt.signedPct(c.contribution_percent, 0)}`,
        },
        svg("rect", { class: "seg-hit", x: left - 1, y: BAR_Y - 6, width: w + 2, height: BAR_H + 12 }),
        svg("rect", { class: `seg seg-${kind}`, x: left, y: BAR_Y, width: w, height: BAR_H, rx: 1 }),
      );
      const full = `${f.label} ${reading}`;
      const label = textWidth(full) + 8 <= w ? full : textWidth(f.label) + 8 <= w ? f.label : null;
      if (label) {
        group.append(svg("text", { class: "seg-label", x: left + w / 2, y: BAR_Y + BAR_H + 14, "text-anchor": "middle", text: label }));
      }
      hookTip(group, () => [f.label, contributionRows(c)]);
      kids.push(group);
    }

    const xo = x(out);
    kids.push(svg("path", { class: "marker", d: `M${(xo - 5).toFixed(1)} ${BAR_Y - 11}h10l-5 7z` }));
    kids.push(svg("text", { class: "marker-label", y: BAR_Y - 14, ...anchorAt(xo, width), text: `f(x) ${fmt.pct(out, 1)}` }));
    const xb = x(base);
    kids.push(svg("line", { class: "base-mark", x1: xb, x2: xb, y1: BAR_Y - 6, y2: BAR_Y + BAR_H + 6 }));
    if (Math.abs(xb - xo) > 80) {
      kids.push(svg("text", { class: "base-label", y: BAR_Y - 14, ...anchorAt(xb, width), text: `base ${fmt.pct(base, 1)}` }));
    }
    host.replaceChildren(svg("svg", { width, height: H, viewBox: `0 0 ${width} ${H}`, role: "group", "aria-label": "SHAP force plot" }, ...kids));
  }

  // Signed bars from a zero line: each feature's share of the total |SHAP| for the explained reading.
  function renderBars(e) {
    const rows = [...e.contributions].sort((a, b) => Math.abs(b.contribution_percent) - Math.abs(a.contribution_percent));
    const maxAbs = Math.max(1e-9, ...rows.map((c) => Math.abs(c.contribution_percent)));
    $("bars").replaceChildren(
      ...rows.map((c) => {
        const f = feature(c.sensor_name);
        const width = (Math.abs(c.contribution_percent) / maxAbs) * 34; // % of the track; the zero line sits at 50 %
        const up = c.shap_value >= 0;
        const text = fmt.signedPct(c.contribution_percent, 0);
        const reading = fmt.feature(c.sensor_name, c.feature_value);
        const row = el(
          "div",
          { class: "bar-row", role: "listitem", tabindex: "0", "aria-label": `${f.label}, ${reading}: ${text} of the total SHAP` },
          el("div", { class: "bar-name" }, f.label, el("small", { text: reading })),
          el(
            "div",
            { class: "bar-track" },
            el("span", { class: "bar-zero" }),
            width > 0 ? el("span", { class: `bar ${up ? "raise" : "lower"}`, style: `width:${width}%` }) : null,
            el("span", { class: "bar-value", style: `${up ? "left" : "right"}:calc(50% + ${width}% + 6px)`, text }),
          ),
        );
        hookTip(row, () => [f.label, contributionRows(c)]);
        return row;
      }),
    );
  }

  function renderXaiTable(e) {
    $("xai-table").replaceChildren(
      table(
        [{ label: "Input" }, { label: "Model input", num: true }, { label: "SHAP value", num: true }, { label: "Contribution", num: true }],
        e.contributions.map((c) => [
          feature(c.sensor_name).label,
          fmt.feature(c.sensor_name, c.feature_value),
          fmt.points(c.shap_value, 1),
          fmt.signedPct(c.contribution_percent, 1),
        ]),
      ),
    );
  }

  // Ranked bars of mean |SHAP| over every alert explained since the dashboard started.
  function renderSummary() {
    const s = state.summary;
    const has = s.count > 0;
    $("summary").hidden = !has;
    $("summary-details").hidden = !has;
    $("summary-empty").hidden = has;
    $("summary-sub").textContent = has
      ? `${fmt.count(s.count)} explained alert${s.count === 1 ? "" : "s"} since ${fmt.dateTime(s.since)}`
      : "";
    const key = `${s.since}|${s.count}`;
    if (!has || key === xai.summaryKey) return;
    xai.summaryKey = key;
    const rows = state.config.model.inputs
      .map(({ feature: k }) => ({ k, mean: (s.sums[k] || 0) / s.count }))
      .sort((a, b) => b.mean - a.mean);
    const total = rows.reduce((t, r) => t + r.mean, 0) || 1;
    const max = rows[0].mean || 1;
    $("summary").replaceChildren(
      ...rows.map((r) => {
        const f = feature(r.k);
        const width = (r.mean / max) * 58; // leaves room for the "34.0 pts · 66 %" label after the longest bar
        const share = (r.mean / total) * 100;
        const points = `${fmt.fixed(r.mean * 100, 1)} pts`;
        const row = el(
          "div",
          { class: "bar-row", role: "listitem", tabindex: "0", "aria-label": `${f.label}: mean |SHAP| ${points}, ${fmt.pct(share, 0)} of the total` },
          el("div", { class: "bar-name", text: f.label }),
          el(
            "div",
            { class: "bar-track" },
            width > 0 ? el("span", { class: "bar magnitude", style: `width:${width}%` }) : null,
            el("span", { class: "bar-value", style: `left:calc(${width}% + 6px)`, text: `${points} · ${fmt.pct(share, 0)}` }),
          ),
        );
        hookTip(row, () => [
          f.label,
          [
            { key: "var(--magnitude)", label: "Mean |SHAP|", value: points },
            { key: null, label: "Share of the total", value: fmt.pct(share, 1) },
            { key: null, label: "Alerts averaged", value: fmt.count(s.count) },
          ],
        ]);
        return row;
      }),
    );
    $("summary-table").replaceChildren(
      table(
        [{ label: "Input" }, { label: "Mean |SHAP| (pts)", num: true }, { label: "Share", num: true }],
        rows.map((r) => [feature(r.k).label, fmt.fixed(r.mean * 100, 2), fmt.pct((r.mean / total) * 100, 1)]),
      ),
    );
  }

  /* ================= start ================= */

  buildGauges();
  buildMultiples();
  $("series-details").addEventListener("toggle", renderSeriesTable);
  // Every chart is drawn to its container's width, so draw again when a container's width changes.
  const widths = new Map();
  const resized = new ResizeObserver((entries) => {
    let changed = false;
    for (const { target, contentRect } of entries) {
      const w = Math.round(contentRect.width);
      if (widths.get(target) !== w) {
        widths.set(target, w);
        changed = true;
      }
    }
    if (changed && state.ready) renderAll();
  });
  for (const id of ["risk-scale", "gauges", "multiples", "force"]) resized.observe($(id));
  // Label widths are measured on a canvas: measure again once the bundled fonts are in.
  document.fonts?.ready.then(() => {
    if (!state.ready) return;
    xai.id = null;
    renderAll();
  });
  setInterval(() => {
    if (!state.ready) return;
    renderBanner(); // staleness notice
    renderSeries(); // keep the time axis moving even when no data arrives
    renderXai(); // "last alert ... ago"
  }, 2000);
  connect();
  boot();
})();
