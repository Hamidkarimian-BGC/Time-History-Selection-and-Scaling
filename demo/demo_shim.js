// Browser-only demo: routes the app's /api/* calls to the JavaScript engine
// (demo/engine.js) and preloads synthetic demo databases.  Loaded BEFORE app.js.
(function () {
  "use strict";
  const E = window.THSS, CFG = window.THSS_CONFIG;
  const dbs = new Map();

  // ---------------------------------------------- synthetic records
  // Stochastic point-source motions (Boore 2003 style): Brune omega-squared
  // source, geometric spreading, kappa decay and a Saragoni-Hart envelope.
  function rng(seed) { // mulberry32
    return function () {
      seed |= 0; seed = (seed + 0x6d2b79f5) | 0;
      let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  function gauss(r) { return Math.sqrt(-2 * Math.log(r() + 1e-12)) * Math.cos(2 * Math.PI * r()); }
  function fft(re, im, inv) {
    const n = re.length;
    for (let i = 1, j = 0; i < n; i++) {
      let bit = n >> 1;
      for (; j & bit; bit >>= 1) j ^= bit;
      j ^= bit;
      if (i < j) { [re[i], re[j]] = [re[j], re[i]]; [im[i], im[j]] = [im[j], im[i]]; }
    }
    for (let len = 2; len <= n; len <<= 1) {
      const ang = (inv ? 2 : -2) * Math.PI / len, wr = Math.cos(ang), wi = Math.sin(ang);
      for (let i = 0; i < n; i += len) {
        let cr = 1, ci = 0;
        for (let k = 0; k < len / 2; k++) {
          const a = i + k, b = a + len / 2;
          const tr = re[b] * cr - im[b] * ci, ti = re[b] * ci + im[b] * cr;
          re[b] = re[a] - tr; im[b] = im[a] - ti; re[a] += tr; im[a] += ti;
          const ncr = cr * wr - ci * wi; ci = cr * wi + ci * wr; cr = ncr;
        }
      }
    }
    if (inv) for (let i = 0; i < n; i++) { re[i] /= n; im[i] /= n; }
  }
  function stochasticMotion(r, M, R, dt, pgaTarget, kappa) {
    const M0 = Math.pow(10, 1.5 * M + 16.05);
    const fc = 4.906e6 * 3.5 * Math.cbrt(100 / M0);            // Brune corner (Hz)
    const Tw = 2 * (1 / fc + 0.05 * Math.max(R, 10));          // envelope duration
    const npts = Math.ceil((Tw * 1.6 + 8) / dt);
    let n = 1; while (n < npts) n <<= 1;
    const eps = 0.2, eta = 0.05;
    const b = -eps * Math.log(eta) / (1 + eps * (Math.log(eps) - 1)), c = b / (eps * Tw);
    const a = Math.pow(Math.E / (eps * Tw), b);
    const re = new Float64Array(n), im = new Float64Array(n);
    const t0 = 3.0; // quiet lead-in
    for (let i = 0; i < npts; i++) {
      const t = i * dt - t0;
      re[i] = t > 0 ? gauss(r) * a * Math.pow(t, b) * Math.exp(-c * t) : 0;
    }
    fft(re, im, false);
    let rms = 0; for (let i = 0; i < n; i++) rms += re[i] * re[i] + im[i] * im[i]; rms = Math.sqrt(rms / n);
    for (let k = 0; k < n; k++) {
      const f = Math.min(k, n - k) / (n * dt);
      const fhp = 0.08;                                         // acausal low-cut (baseline)
      const amp = (f * f / (1 + (f / fc) ** 2)) * Math.exp(-Math.PI * kappa * f) * (f ** 4 / (f ** 4 + fhp ** 4));
      re[k] *= amp / rms; im[k] *= amp / rms;
    }
    fft(re, im, true);
    const acc = Array.from(re.slice(0, npts));
    const pk = acc.reduce((m, v) => Math.max(m, Math.abs(v)), 0);
    return acc.map((v) => v * pgaTarget / pk);
  }
  function at2(acc, dt, title) {
    const rows = [];
    for (let i = 0; i < acc.length; i += 5) rows.push(acc.slice(i, i + 5).map((v) => (v < 0 ? "" : " ") + v.toExponential(7).toUpperCase()).join(" "));
    return ["PEER NGA STRONG MOTION DATABASE RECORD (SYNTHETIC DEMO)", title,
      "ACCELERATION TIME SERIES IN UNITS OF G", `NPTS=  ${acc.length}, DT=   ${dt.toFixed(4)} SEC`, ...rows].join("\n");
  }
  function demoDatabase(kind, seed) {
    const r = rng(seed);
    const spec = kind === "crustal"
      ? { events: 12, perEvent: 3, M: [5.6, 7.6], R: [5, 110], dt: 0.01, kappa: 0.04, rsn0: 9000, mech: ["Reverse", "Strike-Slip", "Normal", "Reverse-Oblique"] }
      : { events: 7, perEvent: 3, M: [7.4, 9.0], R: [30, 220], dt: 0.02, kappa: 0.03, rsn0: 9500, mech: ["Interface"] };
    const files = {}, rows = [];
    let rsn = spec.rsn0;
    for (let e = 0; e < spec.events; e++) {
      const M = +(spec.M[0] + r() * (spec.M[1] - spec.M[0])).toFixed(2);
      const year = 1980 + Math.floor(r() * 44);
      const ev = `Demo ${kind === "crustal" ? "Crustal" : "Interface"} EQ ${String.fromCharCode(65 + e)}`;
      const mech = spec.mech[Math.floor(r() * spec.mech.length)];
      for (let s = 0; s < spec.perEvent; s++) {
        rsn++;
        const R = +(spec.R[0] + Math.pow(r(), 1.3) * (spec.R[1] - spec.R[0])).toFixed(1);
        const vs30 = Math.round(180 + r() * 600);
        const pga = 0.32 * Math.exp(0.55 * (M - 6.5)) * Math.pow(25 / (R + 15), 1.0) * Math.exp(0.35 * gauss(r));
        const sta = `DSTA${String(rsn).slice(-3)}`;
        const stem = `RSN${rsn}_DEMO${e}_${sta}`;
        const h1 = stochasticMotion(r, M, R, spec.dt, Math.min(pga, 1.2), spec.kappa);
        const h2 = stochasticMotion(r, M, R, spec.dt, Math.min(pga * (0.75 + 0.5 * r()), 1.2), spec.kappa);
        files[`${stem}-000.AT2`] = at2(h1, spec.dt, `${ev}, ${year}, ${sta}, 000`);
        files[`${stem}-090.AT2`] = at2(h2, spec.dt, `${ev}, ${year}, ${sta}, 090`);
        rows.push([rsn, `"${ev}"`, year, sta, M, mech, (R * 0.95).toFixed(1), R, vs30, `${stem}-000.AT2`, `${stem}-090.AT2`].join(","));
      }
    }
    const csv = ["Synthetic demo search results", "",
      "Record Sequence Number,Earthquake Name,Year,Station Name,Magnitude,Mechanism,Rjb (km),Rrup (km),Vs30 (m/sec),Horizontal-1 Acc. Filename,Horizontal-2 Acc. Filename",
      ...rows].join("\n");
    return { files, csv };
  }
  const nextFrame = () => new Promise((res) => setTimeout(res, 0));
  const status = (m) => { const el = document.getElementById("status"); if (el) el.textContent = m; };
  const ready = (async function preload() {
    await nextFrame();
    for (const [kind, name, seed] of [["crustal", "Demo crustal (synthetic)", 11], ["interface", "Demo interface (synthetic)", 23]]) {
      status(`Preparing ${name}…`);
      await nextFrame();
      const { files, csv } = demoDatabase(kind, seed);
      const db = E.buildDatabase(name, kind, files, csv);
      dbs.set(db.id, db);
    }
  })();

  // ------------------------------------------------------ API routing
  const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  const fail = (msg, status = 422) => json({ detail: msg }, status);
  async function handle(method, path, opts) {
    if (path === "/api/health") return json({ status: "ok", version: CFG.version + " (browser demo)" });
    if (path === "/api/config") return json(CFG.config);
    await ready;
    if (path === "/api/flatfile/inspect") return fail("Reading NGA flatfiles (.xlsx / large .csv) needs the full server app. In this demo, upload .AT2 files with a PEER _SearchResults.csv.");
    if (path === "/api/databases" && method === "GET") return json([...dbs.values()].map(E.dbSummary));
    if (path === "/api/databases" && method === "POST") {
      const fd = opts.body, regime = fd.get("regime");
      if (!CFG.config.regimes.includes(regime)) return fail("Regime must be crustal, interface or intraslab.");
      const files = {};
      let meta = fd.get("metadata") ? await fd.get("metadata").text() : null;
      for (const f of fd.getAll("files")) {
        const n = f.name.toLowerCase();
        if (n.endsWith(".at2")) files[f.name] = await f.text();
        else if (n.endsWith(".csv") && !meta) meta = await f.text();
        else if (n.endsWith(".zip")) return fail("ZIP uploads need the full server app. In this demo, select the .AT2 files (and the metadata .csv) directly.");
      }
      if (!Object.keys(files).length) return fail("No .AT2 files found in the upload.");
      await nextFrame();
      const db = E.buildDatabase((fd.get("name") || "Database").trim() || "Database", regime, files, meta);
      dbs.set(db.id, db);
      return json(E.dbSummary(db));
    }
    const m = path.match(/^\/api\/databases\/([^/]+)$/);
    if (m) {
      const db = dbs.get(m[1]);
      if (!db) return fail("Database not found.", 404);
      if (method === "PATCH") { const b = JSON.parse(opts.body); if (b.regime) db.regime = b.regime; if (b.name) db.name = b.name; return json(E.dbSummary(db)); }
      if (method === "DELETE") { dbs.delete(m[1]); return json({ deleted: m[1] }); }
    }
    if (path === "/api/select" && method === "POST") {
      const req = JSON.parse(opts.body);
      if (req.target.periods.length !== req.target.sa.length) return fail("Target periods and Sa must have the same length.");
      const chosen = req.databases.filter((d) => d.include && dbs.has(d.id)).map((d) => dbs.get(d.id));
      try { return json(E.selectAndScale(CFG.config, chosen, req)); } catch (e) { return fail(e.message); }
    }
    return fail(`Unknown endpoint ${method} ${path}`, 404);
  }
  const realFetch = window.fetch.bind(window);
  window.fetch = async function (url, opts = {}) {
    const u = typeof url === "string" ? url : url.url;
    if (!u.startsWith("/api/")) return realFetch(url, opts);
    try { return await handle((opts.method || "GET").toUpperCase(), u, opts); }
    catch (e) { return fail(e.message || String(e), 500); }
  };
  window.THSS_DEMO_READY = ready;
})();
