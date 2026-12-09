/* Shared helpers for the GeoSentry pages: DOM and SVG builders, number formats, the tooltip, the theme switch. */
"use strict";

const GS = (() => {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const MINUS = "−";
  const NBSP = " "; // keeps a number and its unit on one line

  function assign(node, attrs) {
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "text") node.textContent = value;
      else node.setAttribute(key, value === true ? "" : String(value));
    }
    return node;
  }

  function append(node, children) {
    for (const child of children.flat(Infinity)) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  // Text always goes in through textContent / text nodes, never innerHTML.
  const el = (tag, attrs, ...children) => append(assign(document.createElement(tag), attrs), children);
  const svg = (tag, attrs, ...children) => append(assign(document.createElementNS(SVG_NS, tag), attrs), children);
  const icon = (id, cls = "icon") =>
    svg("svg", { class: cls, "aria-hidden": "true", focusable: "false" }, svg("use", { href: `#${id}` }));

  // Labels and units: first the values the dashboard computes from each reading, then the model's inputs under the
  // names of its training data. scale turns a stored value into the shown one (soil moisture 0.62 shows as 62 %).
  const FEATURES = {
    soil_moisture_pct: { label: "Soil moisture", unit: "%", digits: 0 },
    rain_intensity_pct: { label: "Rainfall intensity", unit: "%", digits: 0 },
    tilt_change_deg: { label: "Tilt change", unit: "°", digits: 1 },
    vibration_count: { label: "Vibration", unit: "pulses", digits: 0 },
    slope_angle_deg: { label: "Slope angle", unit: "°", digits: 1 },
    rainfall_mm: { label: "Rainfall", unit: "mm", digits: 0 },
    Soil_Moisture: { label: "Soil moisture", unit: "%", digits: 0, scale: 100 },
    Slope_Angle: { label: "Slope angle", unit: "°", digits: 1 },
    Rainfall: { label: "Rainfall", unit: "mm", digits: 0 },
  };
  // Older ledger rows can name the inputs of an earlier model: those keep their stored name.
  const feature = (key) => FEATURES[key] || { label: key, unit: "", digits: 2 };

  const STATUS = {
    NORMAL: { label: "Normal", icon: "i-check" },
    WATCH: { label: "Watch", icon: "i-eye" },
    WARNING: { label: "Warning", icon: "i-alert" },
  };

  const missing = (v) => v === null || v === undefined || Number.isNaN(v);

  function fixed(v, digits = 1) {
    if (missing(v)) return "—";
    const s = Math.abs(v).toFixed(digits);
    return v < 0 && Number(s) !== 0 ? MINUS + s : s;
  }

  function withUnit(n, unit) {
    if (!unit) return n;
    if (unit === "°") return `${n}°`;
    if (unit === "pulses" && n === "1") return `1${NBSP}pulse`;
    return `${n}${NBSP}${unit}`;
  }

  const fmt = {
    fixed,
    signed(v, digits = 1) {
      if (missing(v)) return "—";
      const s = Math.abs(v).toFixed(digits);
      if (Number(s) === 0) return s;
      return (v > 0 ? "+" : MINUS) + s;
    },
    percent: (fraction, digits = 1) => (missing(fraction) ? "—" : `${fixed(fraction * 100, digits)}${NBSP}%`),
    pct: (v, digits = 0) => (missing(v) ? "—" : `${fixed(v, digits)}${NBSP}%`), // v is already in percent
    signedPct: (v, digits = 0) => (missing(v) ? "—" : `${fmt.signed(v, digits)}${NBSP}%`),
    unit: (v, unit, digits) => (missing(v) ? "—" : withUnit(fixed(v, digits), unit)),
    feature(key, v) {
      const f = feature(key);
      return missing(v) ? "no data" : withUnit(fixed(v * (f.scale || 1), f.digits), f.unit);
    },
    points: (v, digits = 1) => (missing(v) ? "—" : `${fmt.signed(v * 100, digits)}${NBSP}pts`), // a SHAP value
    time: (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }),
    clock: (ms) => new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
    dateTime: (iso) =>
      new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" }),
    duration(ms) {
      const s = Math.max(0, Math.round(ms / 1000));
      if (s < 60) return `${s} s`;
      const m = Math.floor(s / 60);
      if (m < 60) return `${m} min ${s % 60} s`;
      return `${Math.floor(m / 60)} h ${m % 60} min`;
    },
    count: (n) => Number(n).toLocaleString(),
  };

  function statusChip(status) {
    const st = STATUS[status];
    return el("span", { class: "chip", "data-status": status }, icon(st.icon), st.label);
  }

  /* One shared tooltip. Rows are {key, label, value}: key is a CSS colour for the line key, or null. */
  const tip = {
    show(title, rows, x, y) {
      const node = document.getElementById("tooltip");
      node.replaceChildren(
        el("div", { class: "tip-title", text: title }),
        ...rows.map((r) =>
          el(
            "div",
            { class: "tip-row" },
            el("span", { class: "tip-key", style: r.key ? `background:${r.key}` : null }),
            el("span", { class: "tip-label", text: r.label }),
            el("span", { class: "tip-value", text: r.value }),
          ),
        ),
      );
      node.hidden = false;
      const gap = 14;
      let left = x + gap;
      let top = y + gap;
      if (left + node.offsetWidth > innerWidth - 8) left = x - gap - node.offsetWidth;
      if (top + node.offsetHeight > innerHeight - 8) top = y - gap - node.offsetHeight;
      node.style.left = `${Math.max(8, left)}px`;
      node.style.top = `${Math.max(8, top)}px`;
    },
    hide() {
      const node = document.getElementById("tooltip");
      if (node) node.hidden = true;
    },
  };

  /* Show the tooltip on hover and on keyboard focus. content() returns [title, rows]. */
  function hookTip(node, content) {
    const showAt = (x, y) => {
      const [title, rows] = content();
      tip.show(title, rows, x, y);
    };
    node.addEventListener("pointermove", (e) => showAt(e.clientX, e.clientY));
    node.addEventListener("pointerleave", () => tip.hide());
    node.addEventListener("focus", () => {
      const r = node.getBoundingClientRect();
      showAt(r.left + r.width / 2, r.bottom);
    });
    node.addEventListener("blur", () => tip.hide());
  }

  let measure = null;
  // The default matches the SVG chart labels (11px in the body font, see dashboard.css).
  function textWidth(text, font = "11px Barlow, system-ui, sans-serif") {
    measure = measure || document.createElement("canvas").getContext("2d");
    measure.font = font;
    return measure.measureText(text).width;
  }

  function table(columns, rows) {
    const cell = (tag, col, text) => el(tag, { class: col.num ? "num" : null, scope: tag === "th" ? "col" : null, text });
    return el(
      "table",
      { class: "data" },
      el("thead", {}, el("tr", {}, columns.map((c) => cell("th", c, c.label)))),
      el("tbody", {}, rows.map((r) => el("tr", {}, r.map((v, i) => cell("td", columns[i], v))))),
    );
  }

  /* The Light / Dark switch in the title block. Light is the default (the head script in base.html applies a stored
     choice of dark). The choice is remembered by this browser, and every open GeoSentry tab follows it. */
  const THEME_KEY = "gs-theme";

  function setTheme(theme, remember) {
    document.documentElement.dataset.theme = theme;
    for (const option of document.querySelectorAll("[data-theme-value]")) {
      option.setAttribute("aria-pressed", String(option.dataset.themeValue === theme));
    }
    if (!remember) return;
    try {
      localStorage.setItem(THEME_KEY, theme);
    } catch (err) {
      /* storage unavailable: the choice lasts for this page only */
    }
  }

  function initTheme() {
    setTheme(document.documentElement.dataset.theme === "dark" ? "dark" : "light", false);
    for (const option of document.querySelectorAll("[data-theme-value]")) {
      option.addEventListener("click", () => setTheme(option.dataset.themeValue, true));
    }
    // Another GeoSentry tab changed the theme: follow it, so two open pages never disagree.
    addEventListener("storage", (e) => {
      if (e.key === THEME_KEY) setTheme(e.newValue === "dark" ? "dark" : "light", false);
    });
  }

  document.addEventListener("DOMContentLoaded", initTheme);

  return { el, svg, icon, fmt, FEATURES, feature, STATUS, statusChip, tip, hookTip, textWidth, table };
})();
