// THSS front end: talks to the Python API, draws interactive Plotly charts.
const state = { records: [], selected: null };
const $ = (id) => document.getElementById(id);

function setStatus(msg) { $("status").textContent = msg; }

async function analyse(file) {
  const fd = new FormData();
  fd.append("file", file);
  fd.append("damping", $("damping").value);
  const res = await fetch("/api/record", { method: "POST", body: fd });
  const body = await res.json();
  if (!res.ok) throw new Error(body.detail || res.statusText);
  body.file = file;
  body.visible = true;
  return body;
}

async function addFiles(files) {
  for (const f of files) {
    setStatus(`Processing ${f.name}…`);
    try {
      const rec = await analyse(f);
      state.records = state.records.filter((r) => r.name !== rec.name).concat(rec);
      state.selected = rec.name;
    } catch (e) {
      alert(`${f.name}: ${e.message}`);
    }
  }
  setStatus(`${state.records.length} record(s) loaded`);
  render();
}

async function recompute() {
  setStatus("Recomputing spectra…");
  state.records = await Promise.all(state.records.map(async (r) => ({ ...(await analyse(r.file)), visible: r.visible })));
  setStatus(`${state.records.length} record(s) loaded`);
  render();
}

function renderList() {
  const ul = $("record-list");
  ul.innerHTML = "";
  for (const r of state.records) {
    const li = document.createElement("li");
    li.innerHTML = `<input type="checkbox" ${r.visible ? "checked" : ""}>
      <span class="name" title="${r.name}">${r.name}</span>
      <span class="pga">${r.pga.toFixed(3)} g</span><button title="Remove">✕</button>`;
    li.querySelector("input").onchange = (e) => { r.visible = e.target.checked; render(); };
    li.querySelector(".name").onclick = () => { state.selected = r.name; render(); };
    li.querySelector("button").onclick = () => {
      state.records = state.records.filter((x) => x !== r);
      render();
    };
    if (r.name === state.selected) li.style.fontWeight = "600";
    ul.appendChild(li);
  }
}

const layoutBase = { margin: { l: 60, r: 20, t: 40, b: 50 }, hovermode: "closest", legend: { orientation: "h", y: -0.2 } };
const config = { responsive: true, displaylogo: false };

function renderPlots() {
  const vis = state.records.filter((r) => r.visible);
  Plotly.react("plot-spectrum", vis.map((r) => ({
    x: r.spectrum.period, y: r.spectrum.psa, name: r.name, mode: "lines",
    hovertemplate: "T = %{x:.3f} s<br>PSA = %{y:.3f} g<extra>%{fullData.name}</extra>",
  })), {
    ...layoutBase,
    title: { text: `Pseudo-acceleration response spectra (ζ = ${(+$("damping").value * 100).toFixed(1)}%)`, font: { size: 14 } },
    xaxis: { title: "Period (s)", type: "log" },
    yaxis: { title: "PSA (g)" },
  }, config);

  const sel = state.records.find((r) => r.name === state.selected);
  Plotly.react("plot-acc", sel ? [{
    x: sel.time, y: sel.acc, mode: "lines", name: sel.name, line: { width: 1 },
    hovertemplate: "t = %{x:.3f} s<br>a = %{y:.4f} g<extra></extra>",
  }] : [], {
    ...layoutBase,
    title: { text: sel ? `Acceleration – ${sel.name}` : "Acceleration (select a record)", font: { size: 14 } },
    xaxis: { title: "Time (s)" }, yaxis: { title: "Acceleration (g)" }, showlegend: false,
  }, config);
}

function render() { renderList(); renderPlots(); }

// Wiring
const drop = $("drop");
$("file-input").onchange = (e) => addFiles(e.target.files);
["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => addFiles(e.dataTransfer.files));
$("damping").onchange = () => state.records.length && recompute();

fetch("/api/health").then((r) => r.json()).then((h) => setStatus(`Engine v${h.version} ready`)).catch(() => setStatus("API offline"));
render();
