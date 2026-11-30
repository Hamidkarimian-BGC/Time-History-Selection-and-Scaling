// The page collects input, calls the Python API and shows what comes back.
// No calculations here: every number on screen comes from the API (the page only rounds for display).
"use strict";

const $ = (id) => document.getElementById(id);
const STORAGE_KEY = "earthquake-record-selection.inputs.v1";
const REGIME_LABEL = { crustal: "Crustal", interface: "Interface", intraslab: "Intraslab" };
// Illustrative values to try the tool with. Not a design spectrum.
const EXAMPLE_TARGET = [
  [0.0, 0.40], [0.05, 0.62], [0.1, 0.82], [0.2, 0.95], [0.3, 0.93], [0.5, 0.80],
  [0.75, 0.62], [1.0, 0.50], [2.0, 0.27], [3.0, 0.17], [5.0, 0.085], [10.0, 0.03],
];
const IM_COLUMNS = ["pga", "pgv", "ia", "d595"];

// ─────────────────────────────────────────────────────────── helpers
/** Create an element. props: class, text, on<event>, DOM properties, or attributes. */
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key.includes("-") || !(key in node)) node.setAttribute(key, value);
    else node[key] = value;
  }
  for (const child of children.flat()) {
    if (child !== null && child !== undefined && child !== false) node.append(child);
  }
  return node;
}

/** Display rounding only: three significant figures. */
const threeFigures = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 3 });
const show = (v) => (v === null || v === undefined || !Number.isFinite(+v) ? "–" : threeFigures.format(+v));
const numberOrNull = (v) => (v === "" || v === null || v === undefined || !Number.isFinite(+v) ? null : +v);

async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("Couldn't reach the server. Check your connection and try again.");
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = body.detail;
    if (typeof detail === "string") throw new Error(detail);
    if (Array.isArray(detail)) throw new Error(detail.map((d) => `${(d.loc || []).slice(-1)[0]}: ${d.msg}`).join("; "));
    throw new Error("Something went wrong on the server. Try again, or tell the tool's owner.");
  }
  return body;
}
const postJson = (path, data) =>
  api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });

function notify(message, kind = "danger") {
  const label = { danger: "Error", warning: "Warning", success: "Done", info: "Note" }[kind];
  const box = el("div", { class: `oc-alert oc-alert--${kind}`, role: kind === "danger" ? "alert" : "status" },
    el("strong", { text: `${label}:` }), el("span", { text: message }));
  box.addEventListener("click", () => box.remove());
  $("toasts").append(box);
  setTimeout(() => box.remove(), kind === "danger" ? 9000 : 5000);
}

function askConfirm(message, okLabel) {
  return new Promise((resolve) => {
    const ok = el("button", { type: "button", class: "oc-btn oc-btn--sm", text: okLabel });
    const cancel = el("button", { type: "button", class: "oc-btn oc-btn--sm", text: "Cancel" });
    const backdrop = el("div", { class: "modal-backdrop" },
      el("div", { class: "modal oc-card", role: "dialog", "aria-modal": "true" },
        el("p", { text: message }), el("div", { class: "row" }, cancel, ok)));
    const done = (value) => { backdrop.remove(); resolve(value); };
    ok.addEventListener("click", () => done(true));
    cancel.addEventListener("click", () => done(false));
    backdrop.addEventListener("click", (e) => { if (e.target === backdrop) done(false); });
    document.body.append(backdrop);
    ok.focus();
  });
}

function download(name, text, type) {
  const link = el("a", { href: URL.createObjectURL(new Blob([text], { type })), download: name });
  link.click();
  URL.revokeObjectURL(link.href);
}

// ─────────────────────────────────────────────────────────── state
const defaultInputs = () => ({
  version: 1,
  target: { rows: [] },
  criteria: {},
  scaling: {
    tmin: 0.2, tmax: 2.0, n: { crustal: 11, interface: 0, intraslab: 0 },
    mode: "mean", measure: "geomean", sfMin: 0.5, sfMax: 4.0, maxPerEvent: 3, dbInclude: {},
  },
});

function mergeDeep(base, extra) {
  for (const [key, value] of Object.entries(extra || {})) {
    const nested = value && typeof value === "object" && !Array.isArray(value) && base[key] && typeof base[key] === "object";
    base[key] = nested ? mergeDeep(base[key], value) : value;
  }
  return base;
}

function loadInputs() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY));
    if (saved && saved.version === 1) return mergeDeep(defaultInputs(), saved);
  } catch { /* storage unavailable: start fresh */ }
  return defaultInputs();
}
let inputs = loadInputs();
const saveInputs = () => {
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(inputs)); } catch { /* storage unavailable */ }
};

const view = { config: null, databases: [], results: null, request: null, included: {}, regime: "all", suite: null, regimeMap: {} };

// ─────────────────────────────────────────────────────────── charts
function chartColours() {
  const css = getComputedStyle(document.documentElement);
  const v = (name) => css.getPropertyValue(name).trim();
  return {
    surface: v("--oc-surface"), text: v("--oc-text"), muted: v("--oc-text-muted"), grid: v("--oc-chart-grid"),
    font: v("--oc-font-body"), series: [1, 2, 3, 4, 5, 6].map((i) => v(`--oc-chart-${i}`)),
  };
}

function hexWithAlpha(hex, alpha) {
  const h = hex.replace("#", "");
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function chartLayout(c, extra) {
  const axis = (a) => ({ gridcolor: c.grid, zerolinecolor: c.grid, linecolor: c.grid, tickfont: { color: c.muted }, title: { font: { color: c.muted } }, ...a });
  return {
    paper_bgcolor: c.surface, plot_bgcolor: c.surface,
    font: { family: c.font, color: c.text, size: 13 },
    margin: { l: 64, r: 24, t: 48, b: 56 },
    legend: { bgcolor: "rgba(0,0,0,0)", font: { color: c.text } },
    hovermode: "closest",
    ...extra,
    title: { x: 0, xanchor: "left", font: { size: 15, color: c.text }, ...(extra.title || {}) },
    xaxis: axis(extra.xaxis), yaxis: axis(extra.yaxis),
  };
}
const PLOT_CONFIG = { responsive: true, displaylogo: false };
/** Plotly reads hover text as HTML: escape names that come from uploaded files. */
const plotText = (text) => String(text).replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[ch]);

// ─────────────────────────────────────────────────────────── tabs
document.querySelectorAll("[role=tab]").forEach((tab) => tab.addEventListener("click", () => {
  document.querySelectorAll("[role=tab]").forEach((t) => {
    const on = t === tab;
    t.setAttribute("aria-selected", on);
    t.setAttribute("aria-pressed", on);
    $(t.getAttribute("aria-controls")).hidden = !on;
  });
  window.dispatchEvent(new Event("resize"));
}));

// ═══════════════════════════════════════════ TAB 1: target spectrum
async function setTarget(request) {
  try {
    const { rows, messages } = await postJson("api/target", request);
    inputs.target.rows = rows;
    saveInputs();
    $("target-messages").replaceChildren(...messages.map((m) =>
      el("div", { class: "oc-alert oc-alert--warning" }, el("strong", { text: "Note:" }), el("span", { text: m }))));
    renderTargetTable();
    renderTargetPlot();
    return true;
  } catch (err) {
    notify(err.message);
    return false;
  }
}

function targetRowElement(row, i) {
  const onchange = () => {
    const rows = [...$("target-table").tBodies[0].rows]
      .map((tr) => [...tr.querySelectorAll("input")].map((input) => numberOrNull(input.value)))
      .filter((r) => r.length === 2 && (r[0] !== null || r[1] !== null));
    if (rows.some((r) => r[0] === null || r[1] === null)) return; // wait until both values of a row are filled in
    setTarget({ rows });
  };
  const cell = (value, label) => el("td", {}, el("input", { type: "number", step: "any", value: value ?? "", "aria-label": label, onchange }));
  return el("tr", {},
    el("td", { class: "oc-num", text: String(i + 1) }),
    cell(row[0], `Period ${i + 1} (s)`),
    cell(row[1], `Sa ${i + 1} (g)`),
    el("td", {}, el("button", { type: "button", class: "icon-btn", text: "Delete",
      onclick: () => setTarget({ rows: inputs.target.rows.filter((_, j) => j !== i) }) })),
  );
}

function renderTargetTable() {
  const rows = inputs.target.rows;
  const body = $("target-table").tBodies[0];
  if (!rows.length) {
    body.replaceChildren(el("tr", { "data-empty": "" }, el("td", { colSpan: 4, class: "oc-help", text: "No target yet: paste values above, load the example or add rows." })));
    return;
  }
  body.replaceChildren(...rows.map((row, i) => targetRowElement(row, i)));
}

function targetTrace(c, extra = {}) {
  const rows = inputs.target.rows.filter((r) => r[0] > 0);
  return {
    x: rows.map((r) => r[0]), y: rows.map((r) => r[1]), name: "Target", mode: "lines+markers",
    line: { color: c.series[0], width: 2.5 }, marker: { size: 6 },
    hovertemplate: "T = %{x:.3f} s<br>Sa = %{y:.3f} g<extra>Target</extra>", ...extra,
  };
}

function renderTargetPlot() {
  const c = chartColours();
  const pga = inputs.target.rows.find((r) => r[0] === 0);
  Plotly.react("plot-target", inputs.target.rows.length ? [targetTrace(c)] : [], chartLayout(c, {
    title: { text: pga ? `Target spectrum (PGA ${show(pga[1])} g at T = 0, not drawn on the log axis)` : "Target spectrum" },
    xaxis: { title: { text: "Period (s)" }, type: "log" },
    yaxis: { title: { text: "Sa (g)" }, type: $("target-logy").checked ? "log" : "linear", rangemode: "tozero" },
    showlegend: false,
  }), PLOT_CONFIG);
}

$("btn-apply-paste").addEventListener("click", async () => {
  if (await setTarget({ text: $("paste-box").value })) $("paste-box").value = "";
});
$("btn-example").addEventListener("click", () => setTarget({ rows: EXAMPLE_TARGET }));
$("btn-clear-target").addEventListener("click", async () => {
  if (await askConfirm("Clear the target spectrum?", "Clear")) setTarget({ rows: [] });
});
$("btn-add-row").addEventListener("click", () => {
  const body = $("target-table").tBodies[0];
  body.querySelector("[data-empty]")?.remove();
  const row = targetRowElement([null, null], body.rows.length);
  body.append(row);
  row.querySelector("input").focus();
});
$("target-logy").addEventListener("change", renderTargetPlot);

// ═══════════════════════════════════════════ TAB 1: criteria
function renderCriteria() {
  const body = $("criteria-table").tBodies[0];
  const rows = [];
  for (const group of ["primary", "secondary"]) {
    rows.push(el("tr", { class: "group" }, el("td", { colSpan: 7, text: `${group} parameters` })));
    for (const c of view.config.criteria.filter((x) => x.group === group)) {
      const state = (inputs.criteria[c.key] ||= { enabled: false, target: null, min: null, max: null });
      const tr = el("tr", { class: state.enabled ? "" : "off" });
      const numberCell = (field, label) => el("td", {}, el("input", {
        type: "number", step: "any", value: state[field] ?? "", "aria-label": `${c.label}: ${label}`,
        oninput: (e) => { state[field] = numberOrNull(e.target.value); saveInputs(); },
      }));
      tr.append(
        el("td", {}, el("input", { type: "checkbox", checked: state.enabled, "aria-label": `Use ${c.label}`,
          onchange: (e) => { state.enabled = e.target.checked; tr.className = state.enabled ? "" : "off"; saveInputs(); } })),
        el("td", { text: c.label }), el("td", { text: c.unit }),
        numberCell("target", "target"), numberCell("min", "minimum"), numberCell("max", "maximum"),
        el("td", { class: "oc-help", text: c.scale_exp === 0 ? "unscaled record" : `scaled record (× SF${c.scale_exp === 2 ? "²" : ""})` }),
      );
      rows.push(tr);
    }
  }
  body.replaceChildren(...rows);
}

// ═══════════════════════════════════════════ TAB 2: setup
const SETUP_FIELDS = [
  ["tmin", "tmin"], ["tmax", "tmax"], ["sf-min", "sfMin"], ["sf-max", "sfMax"], ["max-per-event", "maxPerEvent"],
];
function renderSetup() {
  const s = inputs.scaling;
  for (const [id, key] of SETUP_FIELDS) {
    $(id).value = s[key] ?? "";
    $(id).oninput = () => { s[key] = numberOrNull($(id).value); saveInputs(); };
  }
  for (const regime of view.config.regimes) {
    const input = $(`n-${regime}`);
    input.value = s.n[regime] ?? 0;
    input.oninput = () => { s.n[regime] = numberOrNull(input.value) ?? 0; saveInputs(); showTotal(); };
  }
  $("measure").replaceChildren(...Object.entries(view.config.measures).map(([k, label]) => el("option", { value: k, text: label })));
  $("measure").value = s.measure;
  $("measure").onchange = () => { s.measure = $("measure").value; saveInputs(); };
  document.querySelectorAll("input[name=mode]").forEach((radio) => {
    radio.checked = radio.value === s.mode;
    radio.onchange = () => { s.mode = radio.value; saveInputs(); };
  });
  $("db-regime").replaceChildren(...view.config.regimes.map((r) => el("option", { value: r, text: REGIME_LABEL[r] })));
  showTotal();
}
function showTotal() {
  const n = inputs.scaling.n;
  $("n-total").textContent = String(view.config.regimes.reduce((sum, r) => sum + (n[r] || 0), 0));
}

// ═══════════════════════════════════════════ TAB 2: databases
// Built-in databases load in the background when the app starts: check again until they're ready.
let databasePoll = null;
async function refreshDatabases() {
  view.databases = await api("api/databases");
  renderDatabases();
  const loading = view.databases.some((d) => d.status === "waiting" || d.status === "loading");
  clearTimeout(databasePoll);
  if (loading) databasePoll = setTimeout(() => refreshDatabases().catch(() => {}), 5000);
}

function regimeSelect(selected, label, onchange) {
  return el("select", { "aria-label": label, onchange },
    view.config.regimes.map((r) => el("option", { value: r, text: REGIME_LABEL[r], selected: r === selected })));
}

function renderDatabases() {
  const body = $("db-table").tBodies[0];
  if (!view.databases.length) {
    body.replaceChildren(el("tr", {}, el("td", { colSpan: 9, class: "oc-help", text: "No databases yet. Add one below." })));
    return;
  }
  body.replaceChildren(...view.databases.map((db) => {
    const included = inputs.scaling.dbInclude[db.id] ?? true;
    const tr = el("tr", { class: included ? "" : "off" });
    const byRegime = Object.entries(db.n_by_regime).map(([r, n]) => `${REGIME_LABEL[r]} ${n}`).join(" · ");
    const notes = [];
    if (db.managed) notes.push(el("span", { class: "oc-badge", title: "Set up by the app's administrator; always available", text: "Built in" }), " ");
    if (db.status === "waiting" || db.status === "loading") notes.push(el("span", { class: "oc-help", text: "Loading… the first start can take a few minutes." }));
    if (db.status === "error") notes.push(el("span", { class: "status-no", title: db.message, text: "Error: couldn't load. Tell the tool's owner." }));
    if (db.n_warnings) notes.push(el("span", { class: "status-no", title: db.warnings.join("\n"), text: `Warning: ${db.n_warnings}` }));
    tr.append(
      el("td", {}, el("input", { type: "checkbox", checked: included, "aria-label": `Include ${db.name}`,
        onchange: (e) => { inputs.scaling.dbInclude[db.id] = e.target.checked; tr.className = e.target.checked ? "" : "off"; saveInputs(); } })),
      el("td", { text: db.name }),
      el("td", {}, db.managed ? el("span", { text: REGIME_LABEL[db.regime] }) : regimeSelect(db.regime, `Default regime of ${db.name}`, async (e) => {
        try {
          Object.assign(db, await api(`api/databases/${encodeURIComponent(db.id)}`, {
            method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ regime: e.target.value }),
          }));
          renderDatabases();
        } catch (err) { notify(err.message); }
      })),
      el("td", { class: "oc-num", text: String(db.n_records) }),
      el("td", { text: byRegime }),
      el("td", { class: "oc-num", text: String(db.n_with_time_series) }),
      el("td", { class: "oc-num", text: String(db.n_with_metadata) }),
      el("td", {}, notes),
      el("td", {}, db.managed ? "" : el("button", { type: "button", class: "icon-btn", text: "Delete", onclick: async () => {
        if (!(await askConfirm(`Delete the database "${db.name}"? Its uploaded files are removed from the server.`, "Delete"))) return;
        try {
          await api(`api/databases/${encodeURIComponent(db.id)}`, { method: "DELETE" });
          delete inputs.scaling.dbInclude[db.id];
          saveInputs();
          refreshDatabases();
        } catch (err) { notify(err.message); }
      } })),
    );
    return tr;
  }));
}

// Inspect a chosen flatfile: show the recognised columns and let the user map tectonic-type codes.
$("db-meta").addEventListener("change", async () => {
  const file = $("db-meta").files[0];
  const box = $("flatfile-report");
  view.regimeMap = {};
  box.hidden = !file;
  if (!file) return;
  if (!$("db-name").value) $("db-name").value = file.name.replace(/\.(csv|xlsx)$/i, "");
  box.replaceChildren(el("p", { class: "oc-help", text: `Reading ${file.name}…` }));
  const form = new FormData();
  form.append("metadata", file);
  try {
    const report = await api("api/flatfile/inspect", { method: "POST", body: form });
    const parts = [
      el("h3", { text: `${report.n_records} records. Recognised columns:` }),
      el("div", { class: "oc-table-wrap" }, el("table", {},
        el("thead", {}, el("tr", {}, el("th", { text: "Field" }), el("th", { text: "Column in the file" }))),
        el("tbody", {}, Object.entries(report.columns).map(([k, v]) => el("tr", {}, el("td", { text: k }), el("td", { text: v })))))),
    ];
    if (!report.psa_periods) parts.push(el("p", { class: "oc-help", text: "No spectral-acceleration columns found: records will need their time series." }));
    const values = Object.entries(report.regime_values || {});
    if (values.length) {
      const options = (guess) => [el("option", { value: "", text: "Default regime" }),
        ...view.config.regimes.map((r) => el("option", { value: r, text: REGIME_LABEL[r], selected: r === guess }))];
      const rows = values.map(([value, n]) => {
        const select = el("select", { "aria-label": `Regime for tectonic type ${value}` }, options(report.regime_guess[value]));
        const update = () => { if (select.value) view.regimeMap[value] = select.value; else delete view.regimeMap[value]; };
        select.addEventListener("change", update);
        update();
        return el("tr", {}, el("td", { text: value }), el("td", { class: "oc-num", text: String(n) }), el("td", {}, select));
      });
      parts.push(
        el("h3", { text: `Tectonic type (column "${report.columns.regime_raw}") to regime` }),
        el("div", { class: "oc-table-wrap" }, el("table", {},
          el("thead", {}, el("tr", {}, el("th", { text: "Value" }), el("th", { class: "oc-num", text: "Records" }), el("th", { text: "Regime" }))),
          el("tbody", {}, rows))),
        el("p", { class: "oc-help", text: "Check what each code means in the database's documentation before uploading." }),
      );
    }
    for (const w of report.warnings) parts.push(el("div", { class: "oc-alert oc-alert--warning" }, el("strong", { text: "Warning:" }), el("span", { text: w })));
    box.replaceChildren(...parts);
  } catch (err) {
    box.replaceChildren(el("div", { class: "oc-alert oc-alert--danger" }, el("strong", { text: "Error:" }), el("span", { text: err.message })));
  }
});

$("btn-upload-db").addEventListener("click", async () => {
  const files = $("db-files").files;
  const meta = $("db-meta").files[0];
  if (!files.length && !meta) return notify("Choose a flatfile and/or time-series files first.");
  const form = new FormData();
  form.append("spec", JSON.stringify({ name: $("db-name").value || "Database", regime: $("db-regime").value, regime_map: view.regimeMap }));
  for (const f of files) form.append("files", f);
  if (meta) form.append("metadata", meta);
  const button = $("btn-upload-db");
  button.disabled = true;
  $("upload-status").textContent = files.length ? `Uploading ${files.length} file(s) and computing spectra…` : "Reading the flatfile…";
  try {
    const db = await api("api/databases", { method: "POST", body: form });
    $("upload-status").textContent = `Added "${db.name}": ${db.n_records} records, ${db.n_with_time_series} with time series.`;
    notify(`Database "${db.name}" added.`, "success");
    $("db-files").value = ""; $("db-meta").value = ""; $("db-name").value = "";
    $("flatfile-report").hidden = true;
    view.regimeMap = {};
    await refreshDatabases();
  } catch (err) {
    $("upload-status").textContent = "";
    notify(err.message);
  } finally {
    button.disabled = false;
  }
});

// ═══════════════════════════════════════════ TAB 2: run
function targetPayload() {
  return { period_s: inputs.target.rows.map((r) => r[0]), sa_g: inputs.target.rows.map((r) => r[1]) };
}

$("btn-run").addEventListener("click", async () => {
  const s = inputs.scaling;
  if (inputs.target.rows.filter((r) => r[0] > 0).length < 2) return notify("Define a target spectrum on the Input parameters tab first.");
  const request = {
    target: targetPayload(),
    criteria: Object.entries(inputs.criteria).map(([key, c]) => ({ key, ...c })),
    tmin_s: s.tmin, tmax_s: s.tmax, mode: s.mode, measure: s.measure,
    n_required: Object.fromEntries(view.config.regimes.map((r) => [r, s.n[r] || 0])),
    database_ids: view.databases.filter((d) => s.dbInclude[d.id] ?? true).map((d) => d.id),
    sf_min: s.sfMin, sf_max: s.sfMax, max_per_event: s.maxPerEvent || null,
  };
  $("btn-run").disabled = true;
  $("run-status").textContent = "Running…";
  try {
    view.results = await postJson("api/select", request);
    view.request = request;
    view.included = {};
    for (const regime of Object.values(view.results.regimes)) for (const r of regime.records) view.included[r.id] = r.selected;
    $("run-status").textContent = `Done at ${new Date().toLocaleTimeString()}.`;
    renderResults();
  } catch (err) {
    $("run-status").textContent = "";
    notify(err.message);
  } finally {
    $("btn-run").disabled = false;
  }
});

// ═══════════════════════════════════════════ TAB 2: results
const allRecords = () => (view.results ? Object.values(view.results.regimes).flatMap((r) => r.records) : []);
const shownRecords = () => allRecords().filter((r) => view.regime === "all" || r.regime === view.regime);
const usedRecords = () => shownRecords().filter((r) => view.included[r.id]);

function funnelLabel(key) {
  const fixed = {
    candidates: "Candidates", no_pair: "No H1/H2 pair", no_spectrum: "No spectrum for this measure or period range",
    luf: "Tmax beyond usable period (1/LUF)", sf_limits: "Outside scale-factor limits",
  };
  if (fixed[key]) return fixed[key];
  const c = view.config.criteria.find((x) => `crit_${x.key}` === key);
  return c ? `Failed ${c.label.split(",")[0]}` : key;
}

function renderResults() {
  const res = view.results;
  $("results-card").hidden = false;
  const regimes = Object.keys(res.regimes);
  if (view.regime !== "all" && !regimes.includes(view.regime)) view.regime = "all";
  $("plot-regime").replaceChildren(el("option", { value: "all", text: "All regimes" }),
    ...regimes.map((r) => el("option", { value: r, text: REGIME_LABEL[r], selected: r === view.regime })));
  $("show-comp-wrap").hidden = view.request.mode !== "mean";
  $("warnings").replaceChildren(...res.warnings.map((w) =>
    el("div", { class: "oc-alert oc-alert--warning" }, el("strong", { text: "Warning:" }), el("span", { text: w }))));
  $("funnel").replaceChildren(...regimes.flatMap((r) => {
    const regime = res.regimes[r];
    const chips = Object.entries(regime.funnel).filter(([k, v]) => k === "candidates" || v > 0)
      .map(([k, v]) => el("span", { class: "oc-badge", text: `${funnelLabel(k)}: ${v}` }));
    return [el("span", { class: "oc-badge", text: REGIME_LABEL[r].toUpperCase() }), ...chips,
      el("span", { class: "oc-badge", text: `Passing: ${regime.n_passing}` })];
  }));
  renderResultsTable();
  updateSuite();
}

function imHeader(key) {
  const c = view.config.criteria.find((x) => x.key === key);
  return `${c.label.split(", ").pop()} (${c.unit}), scaled`;
}

function renderResultsTable() {
  const records = shownRecords();
  const ordered = records.filter((r) => r.selected).concat(records.filter((r) => !r.selected));
  const headers = ["Use", "#", "Regime", "RSN", "Event", "Year", "Station", "Mw", "Rrup (km)", "Vs30 (m/s)", "Component",
    "Scale factor", "Misfit (ln)", ...IM_COLUMNS.map(imHeader), "Time series", "Files"];
  const numeric = new Set(["#", "Mw", "Rrup (km)", "Vs30 (m/s)", "Scale factor", "Misfit (ln)", ...IM_COLUMNS.map(imHeader)]);
  $("results-table").tHead.replaceChildren(el("tr", {}, headers.map((h) => el("th", { class: numeric.has(h) ? "oc-num" : "", text: h }))));
  const rows = [];
  let alternatesStarted = false;
  ordered.forEach((r, i) => {
    if (!r.selected && !alternatesStarted) {
      alternatesStarted = true;
      rows.push(el("tr", { class: "group" }, el("td", { colSpan: headers.length, text: "Alternates (next best candidates)" })));
    }
    const tr = el("tr", { class: `${r.selected ? "" : "alternate"} ${view.included[r.id] ? "" : "off"}` });
    const num = (v) => el("td", { class: "oc-num", text: show(v) });
    tr.append(
      el("td", {}, el("input", { type: "checkbox", checked: view.included[r.id], "aria-label": `Use record ${r.rsn ?? r.files[0]}`,
        onchange: (e) => { view.included[r.id] = e.target.checked; tr.classList.toggle("off", !e.target.checked); updateSuite(); } })),
      el("td", { class: "oc-num", text: String(i + 1) }),
      el("td", { text: REGIME_LABEL[r.regime] }),
      el("td", { class: "mono", text: r.rsn ?? "–" }),
      el("td", { text: r.event ?? "–" }),
      el("td", { class: "mono", text: r.year ?? "–" }),
      el("td", { text: r.station ?? "–" }),
      num(r.mw), num(r.rrup), num(r.vs30),
      el("td", { text: r.component }),
      el("td", { class: "oc-num" }, el("strong", { text: r.sf.toFixed(3) })),
      el("td", { class: "oc-num", text: r.misfit.toFixed(3) }),
      ...IM_COLUMNS.map((k) => num(r.im_scaled[k])),
      el("td", {}, r.has_time_series
        ? el("span", { class: "status-yes", text: "Loaded" })
        : el("span", { class: "status-no", title: "Selected from flatfile spectra. Download this record to use it.", text: "Download needed" })),
      el("td", { class: "oc-help files", text: r.files.join(", ") }),
    );
    rows.push(tr);
  });
  $("results-table").tBodies[0].replaceChildren(...rows);
}

// The suite mean and its ratio to the target come from the API; the page only draws them.
let suiteRequest = 0;
async function updateSuite() {
  const ticket = ++suiteRequest;
  const used = usedRecords();
  try {
    const suite = await postJson("api/suite", {
      target: view.request.target, spectra_g: used.map((r) => r.spectra.match),
      tmin_s: view.request.tmin_s, tmax_s: view.request.tmax_s,
    });
    if (ticket !== suiteRequest) return; // a newer request is on its way
    view.suite = suite;
  } catch (err) {
    notify(err.message);
    view.suite = null;
  }
  renderSuiteSummary();
  renderResultsPlot();
}

function renderSuiteSummary() {
  const s = view.suite;
  const req = view.request;
  const summary = $("suite-summary");
  if (!s || !s.n_records) { summary.textContent = "No records ticked."; return; }
  const measure = req.mode === "mean" ? view.config.measures[req.measure] : "single component";
  if (s.ratio_min === null) {
    summary.textContent = `${s.n_records} record(s), matched on ${measure}. The suite mean doesn't cover ${req.tmin_s}–${req.tmax_s} s.`;
    return;
  }
  summary.replaceChildren(
    `Suite mean / target over ${req.tmin_s}–${req.tmax_s} s: lowest `, el("strong", { text: s.ratio_min.toFixed(2) }),
    ` at ${show(s.ratio_min_period_s)} s, highest `, el("strong", { text: s.ratio_max.toFixed(2) }),
    ` at ${show(s.ratio_max_period_s)} s · ${s.n_records} record(s) · matched on ${measure}`,
  );
}

function renderResultsPlot() {
  if (!view.results || $("results-card").hidden) return;
  const c = chartColours();
  const req = view.request;
  const periods = view.results.periods_s;
  const used = usedRecords();
  const showComponents = req.mode === "mean" && $("show-components").checked;
  const measure = req.mode === "mean" ? view.config.measures[req.measure] : "single component";
  // Individual records share one muted colour (Outcrop chart rules: never cycle series colours).
  const traces = [];
  used.forEach((r, i) => {
    const label = plotText(`${r.rsn ? `RSN ${r.rsn}` : r.files[0]}${req.mode === "single" ? ` ${r.component}` : ""}, SF ${r.sf.toFixed(2)}`);
    traces.push({
      x: periods, y: r.spectra.match, mode: "lines", name: `Scaled records (${used.length})`, legendgroup: "records", showlegend: i === 0,
      line: { color: c.muted, width: 1.25 }, opacity: 0.6, hovertemplate: `T = %{x:.3f} s<br>Sa = %{y:.3f} g<extra>${label}</extra>`,
    });
    if (showComponents) {
      for (const comp of ["h1", "h2"]) {
        if (!r.spectra[comp]) continue;
        traces.push({
          x: periods, y: r.spectra[comp], mode: "lines", name: "H1 and H2", legendgroup: "components", showlegend: i === 0 && comp === "h1",
          line: { color: c.muted, width: 1, dash: "dot" }, opacity: 0.45,
          hovertemplate: `T = %{x:.3f} s<br>Sa = %{y:.3f} g<extra>${label} ${comp.toUpperCase()}</extra>`,
        });
      }
    }
  });
  // The target the records were scaled to (the one sent with the run), even if the inputs changed since.
  const runTarget = req.target.period_s.map((t, i) => [t, req.target.sa_g[i]]).filter((r) => r[0] > 0);
  traces.push({
    x: runTarget.map((r) => r[0]), y: runTarget.map((r) => r[1]), name: "Target", mode: "lines",
    line: { color: c.series[0], width: 2.5 }, hovertemplate: "T = %{x:.3f} s<br>Sa = %{y:.3f} g<extra>Target</extra>",
  });
  if (view.suite && view.suite.mean_g) {
    traces.push({
      x: view.suite.periods_s, y: view.suite.mean_g, mode: "lines", name: `Suite mean (${view.suite.n_records})`,
      line: { color: c.series[1], width: 2.5, dash: "dash" }, hovertemplate: "T = %{x:.3f} s<br>Mean Sa = %{y:.3f} g<extra>Suite mean</extra>",
    });
  }
  Plotly.react("plot-results", traces, chartLayout(c, {
    title: { text: `Scaled spectra (${measure}), suite mean and target` },
    xaxis: { title: { text: "Period (s)" }, type: "log" },
    yaxis: { title: { text: "Sa (g)" }, rangemode: "tozero" },
    shapes: [{ type: "rect", xref: "x", yref: "paper", x0: req.tmin_s, x1: req.tmax_s, y0: 0, y1: 1,
      fillcolor: hexWithAlpha(c.series[0], 0.08), line: { width: 0 }, layer: "below" }],
    annotations: [{ x: Math.log10(Math.sqrt(req.tmin_s * req.tmax_s)), y: 1, xref: "x", yref: "paper", yanchor: "bottom",
      text: "Period range", showarrow: false, font: { size: 12, color: c.muted } }],
  }), PLOT_CONFIG);
}

$("plot-regime").addEventListener("change", () => { view.regime = $("plot-regime").value; renderResultsTable(); updateSuite(); });
$("show-components").addEventListener("change", renderResultsPlot);

$("btn-copy-rsn").addEventListener("click", () => {
  const used = usedRecords();
  const rsns = [...new Set(used.map((r) => r.rsn).filter((x) => x !== null && x !== undefined))];
  if (!rsns.length) return notify("No ticked records have an RSN.");
  const text = rsns.join(",");
  const toDownload = used.filter((r) => !r.has_time_series).length;
  const done = () => notify(`Copied ${rsns.length} RSN(s).` + (toDownload ? ` ${toDownload} still need their time series downloaded.` : ""), "success");
  navigator.clipboard.writeText(text).then(done, () => notify(`RSNs: ${text}`, "info"));
});

$("btn-export").addEventListener("click", () => {
  const imKeys = view.config.criteria.filter((c) => c.source === "im").map((c) => c.key);
  const columns = ["used", "regime", "rsn", "event", "year", "station", "mechanism", "mw", "rrup_km", "vs30_m_s", "luf_hz",
    "component", "has_time_series", "scale_factor", "misfit_ln", ...imKeys.map((k) => `${k}_scaled`), "files", "database"];
  const field = { rrup_km: "rrup", vs30_m_s: "vs30", luf_hz: "luf", scale_factor: "sf", misfit_ln: "misfit" };
  const quote = (v) => (v === null || v === undefined ? "" : `"${String(v).replace(/"/g, '""')}"`);
  const lines = [columns.join(",")];
  for (const r of shownRecords()) {
    lines.push(columns.map((col) => {
      if (col === "used") return view.included[r.id] ? 1 : 0;
      if (col.endsWith("_scaled")) return quote(r.im_scaled[col.replace("_scaled", "")]);
      if (col === "files") return quote(r.files.join(" "));
      return quote(r[field[col] || col]);
    }).join(","));
  }
  download("earthquake_record_selection.csv", lines.join("\n"), "text/csv");
});

// ═══════════════════════════════════════════ save / open inputs
$("btn-save").addEventListener("click", () => download("earthquake_record_selection_inputs.json", JSON.stringify(inputs, null, 2), "application/json"));
$("open-project").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  try {
    const saved = JSON.parse(await file.text());
    if (saved.version !== 1) throw new Error("This file isn't a saved input file from this tool.");
    inputs = mergeDeep(defaultInputs(), saved);
    saveInputs();
    renderAll();
    notify(`Opened ${file.name}.`, "success");
  } catch (err) {
    notify(err instanceof SyntaxError ? "That file isn't valid JSON." : err.message);
  }
});

// ═══════════════════════════════════════════ start
document.addEventListener("outcrop-theme", () => { renderTargetPlot(); renderResultsPlot(); });

function renderAll() {
  renderTargetTable();
  renderTargetPlot();
  renderCriteria();
  renderSetup();
  renderDatabases();
}

(async function start() {
  try {
    view.config = await api("api/config");
    view.databases = await api("api/databases");
    renderAll();
    refreshDatabases().catch(() => {});
  } catch (err) {
    notify(err.message);
  }
})();
