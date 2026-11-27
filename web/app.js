// THSS front end. All engineering calculations run in the Python API;
// this file manages inputs, project state and interactive Plotly charts.
"use strict";

const $ = (id) => document.getElementById(id);
const STORAGE_KEY = "thss.project.v1";
const REGIME_LABEL = { crustal: "Crustal", interface: "Interface", intraslab: "Intraslab" };
const PLOT_CONFIG = { responsive: true, displaylogo: false };
const COLORS = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b",
  "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"];

const EXAMPLE_TARGET = [ // illustrative only – not for design
  [0.0, 0.40], [0.05, 0.62], [0.1, 0.82], [0.2, 0.95], [0.3, 0.93], [0.5, 0.80],
  [0.75, 0.62], [1.0, 0.50], [2.0, 0.27], [3.0, 0.17], [5.0, 0.085], [10.0, 0.03],
];

// ------------------------------------------------------------------ state
const defaultProject = () => ({
  version: 1,
  target: { rows: [] },
  criteria: {},                       // key -> {enabled, target, min, max}
  scaling: {
    tmin: 0.2, tmax: 2.0, n: { crustal: 11, interface: 0, intraslab: 0 },
    mode: "mean", measure: "geomean", sfMin: 0.5, sfMax: 4.0, maxPerEvent: 3,
    dbInclude: {},                    // db id -> bool
  },
});

let project = loadProject();
const rt = { config: null, databases: [], results: null, included: {}, plotRegime: "all" };

function loadProject() {
  try {
    const p = JSON.parse(localStorage.getItem(STORAGE_KEY));
    if (p && p.version === 1) return mergeDeep(defaultProject(), p);
  } catch (_) { /* ignore */ }
  return defaultProject();
}
function saveProject() {
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(project)); } catch (_) { /* ignore */ }
}
function mergeDeep(base, extra) {
  for (const [k, v] of Object.entries(extra || {})) {
    base[k] = v && typeof v === "object" && !Array.isArray(v) && base[k] && typeof base[k] === "object"
      ? mergeDeep(base[k], v) : v;
  }
  return base;
}

const setStatus = (msg) => { $("status").textContent = msg; };
const num = (v) => (v === "" || v === null || v === undefined || isNaN(+v) ? null : +v);
const fmt = (v, d = 3) => {
  if (v === null || v === undefined || !Number.isFinite(+v)) return "–";
  const x = +v;
  if (x !== 0 && (Math.abs(x) >= 1e5 || Math.abs(x) < 1e-3)) return x.toExponential(2);
  return Math.abs(x) >= 10 ** d ? String(Math.round(x)) : String(+x.toPrecision(d));
};
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

// ------------------------------------------------- messages & confirmation
function notify(msg, kind = "error") {
  let box = $("toasts");
  if (!box) { box = document.createElement("div"); box.id = "toasts"; document.body.appendChild(box); }
  const t = document.createElement("div");
  t.className = `toast ${kind}`;
  t.setAttribute("role", kind === "error" ? "alert" : "status");
  t.textContent = msg;
  t.onclick = () => t.remove();
  box.appendChild(t);
  setTimeout(() => t.remove(), kind === "error" ? 8000 : 4000);
}
function askConfirm(msg, okLabel = "OK") {
  return new Promise((resolve) => {
    const wrap = document.createElement("div");
    wrap.className = "modal-backdrop";
    wrap.innerHTML = `<div class="modal" role="dialog" aria-modal="true"><p></p>
      <div class="row gap end"><button class="btn ghost small" data-v="0">Cancel</button>
      <button class="btn small" data-v="1"></button></div></div>`;
    wrap.querySelector("p").textContent = msg;
    wrap.querySelector('[data-v="1"]').textContent = okLabel;
    const done = (v) => { wrap.remove(); resolve(v); };
    wrap.addEventListener("click", (e) => { if (e.target === wrap) done(false); });
    wrap.querySelectorAll("button").forEach((b) => (b.onclick = () => done(b.dataset.v === "1")));
    document.body.appendChild(wrap);
    wrap.querySelector('[data-v="1"]').focus();
  });
}

// ------------------------------------------------------- plot theming
const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
function themed(layout) {
  const ink = cssVar("--ink"), grid = cssVar("--line"), axis = (a) => ({ gridcolor: grid, zerolinecolor: grid, linecolor: grid, ...a });
  return { ...layout, paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
    font: { color: ink, family: "system-ui, -apple-system, Segoe UI, sans-serif" },
    xaxis: axis(layout.xaxis), yaxis: axis(layout.yaxis) };
}
function onThemeChange(fn) {
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", fn);
  new MutationObserver(fn).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
}

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = body.detail;
    throw new Error(Array.isArray(d) ? d.map((x) => `${x.loc?.slice(-1)[0]}: ${x.msg}`).join("; ") : d || res.statusText);
  }
  return body;
}

// ------------------------------------------------------------------- tabs
document.querySelectorAll(".tab").forEach((btn) => btn.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b === btn));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${btn.dataset.tab}`));
  window.dispatchEvent(new Event("resize")); // let Plotly size hidden plots
  if (btn.dataset.tab === "scaling") renderResultsPlot();
}));

// ======================================================== TAB 1: target
function parsePasted(text) {
  const rows = [];
  for (const line of text.split(/\r?\n/)) {
    const parts = line.trim().split(/[\t,;]+|\s+/).filter(Boolean).map(Number);
    if (parts.length >= 2 && parts.slice(0, 2).every(Number.isFinite)) rows.push([parts[0], parts[1]]);
  }
  return rows;
}

function cleanTarget(rows) {
  const seen = new Map();
  rows.filter(([t, s]) => Number.isFinite(t) && Number.isFinite(s) && t >= 0 && s > 0)
    .forEach(([t, s]) => seen.set(t, s));
  return [...seen.entries()].sort((a, b) => a[0] - b[0]);
}

function setTarget(rows) {
  project.target.rows = cleanTarget(rows);
  saveProject();
  renderTargetTable();
  renderTargetPlot();
}

function renderTargetTable() {
  const tbody = $("target-table").querySelector("tbody");
  tbody.innerHTML = "";
  project.target.rows.forEach((r, i) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${i + 1}</td>
      <td><input type="number" step="any" value="${r[0]}"></td>
      <td><input type="number" step="any" value="${r[1]}"></td>
      <td><button class="icon-btn" title="Delete row">✕</button></td>`;
    const [inT, inS] = tr.querySelectorAll("input");
    const update = () => { r[0] = +inT.value; r[1] = +inS.value; saveProject(); renderTargetPlot(); };
    inT.addEventListener("input", update);
    inS.addEventListener("input", update);
    inT.addEventListener("change", () => setTarget(project.target.rows));
    inS.addEventListener("change", () => setTarget(project.target.rows));
    tr.querySelector("button").onclick = () => { project.target.rows.splice(i, 1); setTarget(project.target.rows); };
    tbody.appendChild(tr);
  });
  if (!project.target.rows.length) {
    tbody.innerHTML = `<tr><td colspan="4" class="hint">No target spectrum yet – paste values above or add rows.</td></tr>`;
  }
}

function targetTrace(extra = {}) {
  const rows = project.target.rows.filter((r) => r[0] > 0);
  return {
    x: rows.map((r) => r[0]), y: rows.map((r) => r[1]), name: "Target", mode: "lines+markers",
    line: { color: cssVar("--ink"), width: 3 }, marker: { size: 5 },
    hovertemplate: "T = %{x:.3f} s<br>Sa = %{y:.3f} g<extra>Target</extra>", ...extra,
  };
}

function renderTargetPlot() {
  const pga = project.target.rows.find((r) => r[0] === 0);
  Plotly.react("plot-target", project.target.rows.length ? [targetTrace()] : [], themed({
    margin: { l: 60, r: 20, t: 36, b: 50 },
    title: { text: "Target spectrum" + (pga ? ` (PGA = ${fmt(pga[1])} g, T = 0 not shown on log axis)` : ""), font: { size: 13 } },
    xaxis: { title: "Period (s)", type: "log" },
    yaxis: { title: "Sa (g)", type: $("target-logy").checked ? "log" : "linear", rangemode: "tozero" },
    showlegend: false,
  }), PLOT_CONFIG);
}

$("btn-apply-paste").onclick = () => {
  const rows = parsePasted($("paste-box").value);
  if (!rows.length) return notify("No numeric (Period, Sa) pairs found in the pasted text.");
  setTarget(rows);
  $("paste-box").value = "";
  setStatus(`Target spectrum: ${project.target.rows.length} points`);
};
$("btn-add-row").onclick = () => {
  const last = project.target.rows[project.target.rows.length - 1];
  project.target.rows.push(last ? [+(last[0] * 1.5).toPrecision(3), last[1]] : [0.1, 0.5]);
  setTarget(project.target.rows);
};
$("btn-example").onclick = () => setTarget(EXAMPLE_TARGET.map((r) => [...r]));
$("btn-clear-target").onclick = async () => (await askConfirm("Clear the target spectrum?", "Clear")) && setTarget([]);
$("target-logy").onchange = renderTargetPlot;
// Pasting directly onto the table also works
$("target-table").addEventListener("paste", (e) => {
  const rows = parsePasted(e.clipboardData.getData("text"));
  if (rows.length > 1) { e.preventDefault(); setTarget(rows); }
});

// ====================================================== TAB 1: criteria
function renderCriteria() {
  const tbody = $("criteria-table").querySelector("tbody");
  tbody.innerHTML = "";
  for (const group of ["primary", "secondary"]) {
    const g = document.createElement("tr");
    g.className = "group";
    g.innerHTML = `<td colspan="7">${group} parameters</td>`;
    tbody.appendChild(g);
    for (const c of rt.config.criteria.filter((x) => x.group === group)) {
      const st = (project.criteria[c.key] ||= { enabled: false, target: null, min: null, max: null });
      const tr = document.createElement("tr");
      tr.className = st.enabled ? "" : "off";
      const v = (x) => (x === null || x === undefined ? "" : x);
      tr.innerHTML = `<td><input type="checkbox" ${st.enabled ? "checked" : ""}></td>
        <td>${esc(c.label)}</td><td>${esc(c.unit)}</td>
        <td><input type="number" step="any" data-f="target" value="${v(st.target)}"></td>
        <td><input type="number" step="any" data-f="min" value="${v(st.min)}"></td>
        <td><input type="number" step="any" data-f="max" value="${v(st.max)}"></td>
        <td class="hint">${c.scale_exp === 0 ? "record (unscaled)" : `scaled record (∝ SF${c.scale_exp === 2 ? "²" : ""})`}</td>`;
      tr.querySelector("input[type=checkbox]").onchange = (e) => {
        st.enabled = e.target.checked; tr.className = st.enabled ? "" : "off"; saveProject();
      };
      tr.querySelectorAll("input[type=number]").forEach((inp) => inp.addEventListener("input", () => {
        st[inp.dataset.f] = num(inp.value); saveProject();
      }));
      tbody.appendChild(tr);
    }
  }
}

// ================================================= TAB 2: scaling setup
const SETUP_FIELDS = [
  ["tmin", (s) => s.tmin, (s, v) => (s.tmin = v)],
  ["tmax", (s) => s.tmax, (s, v) => (s.tmax = v)],
  ["n-crustal", (s) => s.n.crustal, (s, v) => (s.n.crustal = v)],
  ["n-interface", (s) => s.n.interface, (s, v) => (s.n.interface = v)],
  ["n-intraslab", (s) => s.n.intraslab, (s, v) => (s.n.intraslab = v)],
  ["sf-min", (s) => s.sfMin, (s, v) => (s.sfMin = v)],
  ["sf-max", (s) => s.sfMax, (s, v) => (s.sfMax = v)],
  ["max-per-event", (s) => s.maxPerEvent, (s, v) => (s.maxPerEvent = v)],
];

function renderSetup() {
  const s = project.scaling;
  for (const [id, get, set] of SETUP_FIELDS) {
    $(id).value = get(s) ?? "";
    $(id).oninput = () => { set(s, num($(id).value)); updateTotal(); saveProject(); };
  }
  $("measure").innerHTML = Object.entries(rt.config.measures)
    .map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("");
  $("measure").value = s.measure;
  $("measure").onchange = () => { s.measure = $("measure").value; saveProject(); };
  document.querySelectorAll("input[name=mode]").forEach((r) => {
    r.checked = r.value === s.mode;
    r.onchange = () => { s.mode = r.value; saveProject(); };
  });
  $("db-regime").innerHTML = rt.config.regimes.map((r) => `<option value="${r}">${REGIME_LABEL[r]}</option>`).join("");
  updateTotal();
}
function updateTotal() {
  const n = project.scaling.n;
  $("n-total").textContent = (n.crustal || 0) + (n.interface || 0) + (n.intraslab || 0);
}

// ===================================================== TAB 2: databases
async function refreshDatabases() {
  rt.databases = await api("/api/databases");
  renderDatabases();
}

function renderDatabases() {
  const tbody = $("db-table").querySelector("tbody");
  tbody.innerHTML = "";
  if (!rt.databases.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="hint">No databases yet – add one below.</td></tr>`;
    return;
  }
  for (const db of rt.databases) {
    const inc = project.scaling.dbInclude[db.id] ?? true;
    const tr = document.createElement("tr");
    tr.className = inc ? "" : "off";
    const notes = db.n_warnings ? `<span title="${esc(db.warnings.join("\n"))}">⚠ ${db.n_warnings} warning(s)</span>` : "";
    const byReg = Object.entries(db.n_by_regime || {}).map(([r, n]) => `${REGIME_LABEL[r]} ${n}`).join(" · ");
    tr.innerHTML = `<td><input type="checkbox" ${inc ? "checked" : ""}></td>
      <td>${esc(db.name)}</td>
      <td><select title="Used for records without a tectonic type in the flatfile">${rt.config.regimes.map((r) => `<option value="${r}" ${r === db.regime ? "selected" : ""}>${REGIME_LABEL[r]}</option>`).join("")}</select></td>
      <td class="num">${db.n_pairs}</td><td>${esc(byReg)}</td>
      <td class="num">${db.n_with_ts ?? db.n_pairs}</td><td class="num">${db.n_with_metadata}</td>
      <td class="hint">${notes}</td>
      <td><button class="icon-btn" title="Delete database">✕</button></td>`;
    tr.querySelector("input").onchange = (e) => {
      project.scaling.dbInclude[db.id] = e.target.checked; tr.className = e.target.checked ? "" : "off"; saveProject();
    };
    tr.querySelector("select").onchange = async (e) => {
      try { Object.assign(db, await api(`/api/databases/${db.id}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ regime: e.target.value }),
      })); renderDatabases(); } catch (err) { notify(err.message); }
    };
    tr.querySelector("button").onclick = async () => {
      if (!(await askConfirm(`Delete database "${db.name}"? This removes its records from the server.`, "Delete"))) return;
      await api(`/api/databases/${db.id}`, { method: "DELETE" });
      delete project.scaling.dbInclude[db.id];
      saveProject();
      refreshDatabases();
    };
    tbody.appendChild(tr);
  }
}

// Inspect a chosen flatfile: show recognised columns and let the user map
// tectonic-type codes (e.g. NGA-Sub numeric flags) to regimes.
rt.regimeMap = {};
$("db-meta").onchange = async () => {
  const f = $("db-meta").files[0];
  const box = $("flatfile-report");
  rt.regimeMap = {};
  box.hidden = true;
  if (!f) return;
  if (!$("db-name").value) $("db-name").value = f.name.replace(/\.(csv|xlsx)$/i, "");
  box.hidden = false;
  box.innerHTML = `<span class="hint">Reading ${esc(f.name)}…</span>`;
  const fd = new FormData();
  fd.append("metadata", f);
  try {
    const rep = await api("/api/flatfile/inspect", { method: "POST", body: fd });
    const cols = Object.entries(rep.columns).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join("");
    let html = `<h3>${rep.n_records} records · recognised columns</h3>
      <div class="table-wrap"><table class="grid"><thead><tr><th>Field</th><th>Column in file</th></tr></thead><tbody>${cols}</tbody></table></div>`;
    if (!rep.psa_periods) html += `<p class="hint">No spectral-acceleration columns found – records need time series.</p>`;
    const vals = Object.entries(rep.regime_values || {});
    if (vals.length) {
      const opts = (sel) => `<option value="">Default regime</option>` + rt.config.regimes
        .map((r) => `<option value="${r}" ${r === sel ? "selected" : ""}>${REGIME_LABEL[r]}</option>`).join("");
      html += `<h3>Tectonic type (column “${esc(rep.columns.regime_raw)}”) → regime</h3>
        <div class="table-wrap"><table class="grid"><thead><tr><th>Value</th><th>Records</th><th>Regime</th></tr></thead><tbody>
        ${vals.map(([v, n]) => `<tr><td>${esc(v)}</td><td class="num">${n}</td><td><select data-v="${esc(v)}">${opts(rep.regime_guess[v])}</select></td></tr>`).join("")}
        </tbody></table></div><p class="hint">Check the code meanings in the database documentation before importing.</p>`;
    }
    html += (rep.warnings || []).map((w) => `<div class="warnings"><div>⚠ ${esc(w)}</div></div>`).join("");
    box.innerHTML = html;
    box.querySelectorAll("select[data-v]").forEach((sel) => {
      const upd = () => { if (sel.value) rt.regimeMap[sel.dataset.v] = sel.value; else delete rt.regimeMap[sel.dataset.v]; };
      sel.onchange = upd; upd();
    });
  } catch (err) {
    box.innerHTML = `<div class="warnings"><div>⚠ ${esc(err.message)}</div></div>`;
  }
};

$("btn-upload-db").onclick = async () => {
  const files = $("db-files").files, meta = $("db-meta").files[0];
  if (!files.length && !meta) return notify("Choose a flatfile and/or time-series files first.");
  const fd = new FormData();
  fd.append("name", $("db-name").value || "Database");
  fd.append("regime", $("db-regime").value);
  for (const f of files) fd.append("files", f);
  if (meta) fd.append("metadata", meta);
  if (Object.keys(rt.regimeMap).length) fd.append("regime_map", JSON.stringify(rt.regimeMap));
  const btn = $("btn-upload-db");
  btn.disabled = true;
  $("upload-status").textContent = files.length ? `Uploading ${files.length} file(s) and computing spectra…` : "Reading flatfile…";
  try {
    const db = await api("/api/databases", { method: "POST", body: fd });
    $("upload-status").textContent = `Added "${db.name}": ${db.n_pairs} records, ${db.n_with_ts} with time series` + (db.n_warnings ? `, ${db.n_warnings} warning(s)` : "");
    notify(`Database "${db.name}" added with ${db.n_pairs} records.`, "ok");
    $("db-files").value = ""; $("db-meta").value = ""; $("db-name").value = "";
    $("flatfile-report").hidden = true; rt.regimeMap = {};
    await refreshDatabases();
  } catch (err) {
    $("upload-status").textContent = "";
    notify(err.message);
  } finally {
    btn.disabled = false;
  }
};

// ======================================================= TAB 2: run
$("btn-run").onclick = async () => {
  const s = project.scaling;
  const rows = project.target.rows;
  if (rows.filter((r) => r[0] > 0).length < 2) return notify("Define a target spectrum on the Input Parameters tab first.");
  const body = {
    target: { periods: rows.map((r) => r[0]), sa: rows.map((r) => r[1]) },
    criteria: Object.entries(project.criteria).map(([key, c]) => ({ key, ...c })),
    tmin: s.tmin, tmax: s.tmax, mode: s.mode, measure: s.measure,
    n_required: { crustal: s.n.crustal || 0, interface: s.n.interface || 0, intraslab: s.n.intraslab || 0 },
    databases: rt.databases.map((d) => ({ id: d.id, include: s.dbInclude[d.id] ?? true })),
    sf_min: s.sfMin ?? 0, sf_max: s.sfMax ?? 1e6, max_per_event: s.maxPerEvent || null,
  };
  $("btn-run").disabled = true;
  $("run-status").textContent = "Running…";
  try {
    rt.results = await api("/api/select", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    rt.results.request = body;
    rt.included = {};
    for (const reg of Object.values(rt.results.regimes)) for (const r of reg.records) rt.included[r.id] = r.selected;
    $("run-status").textContent = `Done – ${new Date().toLocaleTimeString()}`;
    renderResults();
  } catch (err) {
    $("run-status").textContent = "";
    notify(err.message);
  } finally {
    $("btn-run").disabled = false;
  }
};

// ===================================================== TAB 2: results
function allRecords() {
  if (!rt.results) return [];
  return Object.values(rt.results.regimes).flatMap((reg) => reg.records);
}
function shownRecords() {
  return allRecords().filter((r) => rt.plotRegime === "all" || r.regime === rt.plotRegime);
}

function renderResults() {
  const res = rt.results;
  $("results-card").hidden = false;
  const regimes = Object.keys(res.regimes);
  $("plot-regime").innerHTML = `<option value="all">All regimes</option>` +
    regimes.map((r) => `<option value="${r}">${REGIME_LABEL[r]}</option>`).join("");
  if (rt.plotRegime !== "all" && !regimes.includes(rt.plotRegime)) rt.plotRegime = "all";
  $("plot-regime").value = rt.plotRegime;
  $("show-comp-wrap").style.display = res.request.mode === "mean" ? "" : "none";

  $("warnings").innerHTML = res.warnings.map((w) => `<div>⚠ ${esc(w)}</div>`).join("");
  const label = (k) => {
    if (k === "candidates") return "Candidates";
    if (k === "no_pair") return "No H1/H2 pair";
    if (k === "sf_limits") return "Outside SF limits";
    if (k === "no_spectrum") return "No spectrum for this measure / period range";
    if (k === "luf") return "Tmax beyond usable period (1/LUF)";
    const c = rt.config.criteria.find((x) => `crit_${x.key}` === k);
    return c ? `Failed ${c.label.split(",")[0]}` : k;
  };
  $("funnel").innerHTML = regimes.map((r) => {
    const reg = res.regimes[r];
    const chips = Object.entries(reg.funnel).filter(([k, v]) => k === "candidates" || v > 0)
      .map(([k, v]) => `<span class="chip">${esc(label(k))}: <b>${v}</b></span>`).join("");
    return `<span class="chip"><b>${REGIME_LABEL[r]}</b></span>${chips}<span class="chip">Passing: <b>${reg.n_passing}</b></span>`;
  }).join("");
  renderResultsTable();
  renderResultsPlot();
}

const IM_COLS = ["pga", "pgv", "ia", "d595"];

function renderResultsTable() {
  const all = shownRecords();
  const recs = all.filter((r) => r.selected).concat(all.filter((r) => !r.selected));
  const imLabel = (k) => { const c = rt.config.criteria.find((x) => x.key === k); return `${c.label.split(", ").pop()} (${c.unit})`; };
  $("results-table").querySelector("thead").innerHTML = `<tr><th>Use</th><th>#</th><th>Regime</th><th>RSN</th>
    <th>Event</th><th>Year</th><th>Station</th><th>Mw</th><th>Rrup (km)</th><th>Vs30 (m/s)</th><th>Comp.</th>
    <th>SF</th><th>Misfit (ln)</th>${IM_COLS.map((k) => `<th>${esc(imLabel(k))}<br><span class="hint">scaled</span></th>`).join("")}<th>Time series</th><th>Files</th></tr>`;
  const tbody = $("results-table").querySelector("tbody");
  tbody.innerHTML = "";
  let altHeader = false;
  recs.forEach((r, i) => {
    if (!r.selected && !altHeader) {
      altHeader = true;
      const g = document.createElement("tr");
      g.className = "group";
      g.innerHTML = `<td colspan="${15 + IM_COLS.length}">Alternates (next best candidates)</td>`;
      tbody.appendChild(g);
    }
    const on = rt.included[r.id];
    const tr = document.createElement("tr");
    tr.className = (r.selected ? "" : "alt ") + (on ? "on" : "off");
    tr.innerHTML = `<td><input type="checkbox" ${on ? "checked" : ""}></td><td>${i + 1}</td>
      <td>${REGIME_LABEL[r.regime]}</td><td>${r.rsn ?? "–"}</td><td>${esc(r.event ?? "–")}</td><td>${r.year ?? "–"}</td>
      <td>${esc(r.station ?? "–")}</td><td class="num">${fmt(r.mw)}</td><td class="num">${fmt(r.rrup)}</td>
      <td class="num">${fmt(r.vs30)}</td><td>${r.component}</td><td class="num"><b>${r.sf.toFixed(3)}</b></td>
      <td class="num">${r.misfit.toFixed(3)}</td>
      ${IM_COLS.map((k) => `<td class="num">${fmt(r.im_scaled[k])}</td>`).join("")}
      <td>${r.has_ts === false ? `<span class="ts-no" title="Selected from flatfile spectra; download this record to use it">to download</span>` : `<span class="ts-yes">✓</span>`}</td>
      <td class="hint">${esc(r.files.join(", "))}</td>`;
    tr.querySelector("input").onchange = (e) => {
      rt.included[r.id] = e.target.checked;
      tr.classList.toggle("on", e.target.checked);
      tr.classList.toggle("off", !e.target.checked);
      renderResultsPlot();
    };
    tbody.appendChild(tr);
  });
}

function geoMean(arrays) {
  const n = arrays.length;
  return arrays[0].map((_, j) => {
    let s = 0;
    for (const a of arrays) { if (!(a[j] > 0)) return null; s += Math.log(a[j]); }
    return Math.exp(s / n);
  });
}
function interpLogLog(x, xs, ys) {
  const lx = Math.log(x);
  for (let i = 0; i < xs.length - 1; i++) {
    if (xs[i] <= x && x <= xs[i + 1]) {
      const t = (lx - Math.log(xs[i])) / (Math.log(xs[i + 1]) - Math.log(xs[i]));
      return Math.exp(Math.log(ys[i]) + t * (Math.log(ys[i + 1]) - Math.log(ys[i])));
    }
  }
  return NaN;
}

function renderResultsPlot() {
  const res = rt.results;
  if (!res || $("results-card").hidden) return;
  const T = res.periods;
  const req = res.request;
  const used = shownRecords().filter((r) => rt.included[r.id]);
  const showComp = req.mode === "mean" && $("show-components").checked;
  const matchName = req.mode === "mean" ? rt.config.measures[req.measure] : "Single component";
  const traces = [];
  used.forEach((r, i) => {
    const color = COLORS[i % COLORS.length];
    const label = `${r.rsn ? "RSN" + r.rsn : r.files[0]} ${req.mode === "single" ? r.component : ""} (SF ${r.sf.toFixed(2)})`;
    traces.push({ x: T, y: r.spectra.match, name: label, mode: "lines", line: { color, width: 1.3 }, legendgroup: r.id,
      hovertemplate: `T = %{x:.3f} s<br>Sa = %{y:.3f} g<extra>${esc(label)}</extra>` });
    if (showComp) for (const c of ["h1", "h2"]) {
      traces.push({ x: T, y: r.spectra[c], name: `${label} ${c.toUpperCase()}`, mode: "lines", showlegend: false,
        legendgroup: r.id, line: { color, width: 0.8, dash: c === "h1" ? "dot" : "dash" }, opacity: 0.7,
        hovertemplate: `T = %{x:.3f} s<br>Sa = %{y:.3f} g<extra>${esc(label)} ${c.toUpperCase()}</extra>` });
    }
  });
  let summary = "";
  if (used.length) {
    const mean = geoMean(used.map((r) => r.spectra.match));
    traces.push({ x: T, y: mean, name: `Suite mean (${used.length})`, mode: "lines",
      line: { color: "#d62728", width: 3.5, dash: "dash" },
      hovertemplate: "T = %{x:.3f} s<br>Mean Sa = %{y:.3f} g<extra>Suite mean</extra>" });
    const tg = project.target.rows.filter((r) => r[0] > 0);
    const ratios = T.map((t, j) => (t >= req.tmin && t <= req.tmax && mean[j] ? mean[j] / interpLogLog(t, tg.map((r) => r[0]), tg.map((r) => r[1])) : NaN))
      .filter(Number.isFinite);
    if (ratios.length) {
      const lo = Math.min(...ratios), hi = Math.max(...ratios);
      summary = `Suite mean / target over ${req.tmin}–${req.tmax} s: min <span class="${lo >= 0.9 ? "ok" : "bad"}">${lo.toFixed(2)}</span>,
        max ${hi.toFixed(2)} · ${used.length} record(s) · matched on ${esc(matchName)}`;
    }
  } else {
    summary = "No records ticked.";
  }
  $("suite-summary").innerHTML = summary;
  traces.unshift(targetTrace({ mode: "lines" }));
  Plotly.react("plot-results", traces, themed({
    margin: { l: 60, r: 20, t: 20, b: 50 },
    xaxis: { title: "Period (s)", type: "log" },
    yaxis: { title: `Sa (g) – ${matchName}` },
    shapes: [{ type: "rect", xref: "x", yref: "paper", x0: req.tmin, x1: req.tmax, y0: 0, y1: 1,
      fillcolor: "rgba(31,111,235,0.07)", line: { width: 0 }, layer: "below" }],
    legend: { font: { size: 11 } },
    hovermode: "closest",
  }), PLOT_CONFIG);
}

$("btn-copy-rsn").onclick = () => {
  const recs = shownRecords().filter((r) => rt.included[r.id]);
  const rsns = [...new Set(recs.map((r) => r.rsn).filter((x) => x !== null && x !== undefined))];
  if (!rsns.length) return notify("No ticked records with an RSN.");
  const text = rsns.join(",");
  const missing = recs.filter((r) => r.has_ts === false).length;
  const done = () => notify(`Copied ${rsns.length} RSN(s)` + (missing ? ` – ${missing} still need their time series downloaded.` : "."), "ok");
  try { navigator.clipboard.writeText(text).then(done, () => notify(`RSNs: ${text}`, "ok")); }
  catch (_) { notify(`RSNs: ${text}`, "ok"); }
};
$("plot-regime").onchange = () => { rt.plotRegime = $("plot-regime").value; renderResultsTable(); renderResultsPlot(); };
$("show-components").onchange = renderResultsPlot;

$("btn-export").onclick = () => {
  const cols = ["selected", "regime", "rsn", "event", "year", "station", "mechanism", "mw", "rrup", "vs30",
    "component", "has_ts", "sf", "misfit", ...rt.config.criteria.filter((c) => c.source === "im").map((c) => `${c.key}_scaled`), "files", "database"];
  const lines = [cols.join(",")];
  for (const r of shownRecords()) {
    const vals = cols.map((c) => {
      if (c === "selected") return rt.included[r.id] ? 1 : 0;
      if (c.endsWith("_scaled")) return r.im_scaled[c.replace("_scaled", "")];
      if (c === "files") return r.files.join(" ");
      return r[c];
    });
    lines.push(vals.map((v) => (v === null || v === undefined ? "" : `"${String(v).replace(/"/g, '""')}"`)).join(","));
  }
  download("thss_selection.csv", lines.join("\n"), "text/csv");
};

// =================================================== project save/open
function download(name, text, type) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}
$("btn-save").onclick = () => download("thss_project.json", JSON.stringify(project, null, 2), "application/json");
$("open-project").onchange = async (e) => {
  const f = e.target.files[0];
  if (!f) return;
  try {
    const p = JSON.parse(await f.text());
    if (p.version !== 1) throw new Error("Unsupported project file.");
    project = mergeDeep(defaultProject(), p);
    saveProject();
    renderAll();
    setStatus(`Opened ${f.name}`);
  } catch (err) { notify(err.message); }
  e.target.value = "";
};

// ------------------------------------------------------------------ init
onThemeChange(() => { renderTargetPlot(); renderResultsPlot(); });

// Theme: "auto" follows the system; "light"/"dark" set data-theme on <html>.
const THEME_KEY = "thss.theme";
const THEMES = ["auto", "light", "dark"];
function applyTheme(t) {
  if (t === "auto") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", t);
  $("btn-theme").textContent = `Theme: ${t[0].toUpperCase()}${t.slice(1)}`;
}
let theme = "auto";
try { theme = THEMES.includes(localStorage.getItem(THEME_KEY)) ? localStorage.getItem(THEME_KEY) : "auto"; } catch (_) { /* ignore */ }
applyTheme(theme);
$("btn-theme").onclick = () => {
  theme = THEMES[(THEMES.indexOf(theme) + 1) % THEMES.length];
  try { localStorage.setItem(THEME_KEY, theme); } catch (_) { /* ignore */ }
  applyTheme(theme);
};

function renderAll() {
  renderTargetTable();
  renderTargetPlot();
  renderCriteria();
  renderSetup();
  renderDatabases();
}

(async function init() {
  try {
    const [health, config] = await Promise.all([api("/api/health"), api("/api/config")]);
    rt.config = config;
    rt.databases = await api("/api/databases");
    renderAll();
    setStatus(`Engine v${health.version} ready`);
  } catch (err) {
    setStatus("API offline – " + err.message);
  }
})();
