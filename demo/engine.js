// JavaScript port of the THSS engine (thss/*.py) used ONLY by the static,
// browser-only demo build.  The Python package remains the reference
// implementation; demo/verify_engine.py checks this port against it.
(function (root) {
  "use strict";
  const G = 9.80665;
  const DEFAULT_PERIODS = Array.from({ length: 200 }, (_, i) => 0.01 * Math.pow(1000, i / 199));
  const REGIMES = ["crustal", "interface", "intraslab"];

  // ------------------------------------------------------------ records
  function parseAT2(text, name = "record") {
    const lines = text.split(/\r?\n/);
    if (lines.length < 5) throw new Error("File too short to be a PEER .AT2 record.");
    const h4 = lines[3];
    let npts, dt;
    const m = h4.match(/NPTS\s*=?\s*(\d+)\s*,?\s*DT\s*=?\s*([0-9]*\.?[0-9]+(?:[eE][-+]?\d+)?)/i);
    if (m) { npts = +m[1]; dt = +m[2]; } else {
      const nums = h4.match(/[0-9]*\.?[0-9]+(?:[eE][-+]?\d+)?/g);
      if (!nums || nums.length < 2) throw new Error("Could not find NPTS and DT on header line 4.");
      npts = Math.trunc(+nums[0]); dt = +nums[1];
    }
    const vals = lines.slice(4).join(" ").trim().split(/\s+/).map(Number);
    if (vals.length < npts) throw new Error(`Header says NPTS=${npts} but only ${vals.length} values found.`);
    return { name, dt, acc: Float64Array.from(vals.slice(0, npts)),
      meta: { source: lines[1].trim(), description: lines[2].trim() } };
  }

  // ------------------------------------------------------------ spectra
  function njCoeffs(T, dt, z) {
    const w = 2 * Math.PI / T, sq = Math.sqrt(1 - z * z), wd = w * sq;
    const e = Math.exp(-z * w * dt), s = Math.sin(wd * dt), c = Math.cos(wd * dt);
    const zr = z / sq, w2 = w * w, w3 = w2 * w;
    const a11 = e * (zr * s + c), a12 = e * s / wd, a21 = -w / sq * e * s, a22 = e * (c - zr * s);
    const k1 = (2 * z * z - 1) / (w2 * dt), k2 = z / w, k3 = 2 * z / (w3 * dt);
    const b11 = e * ((k1 + k2) * s / wd + (k3 + 1 / w2) * c) - k3;
    const b12 = -e * (k1 * s / wd + k3 * c) - 1 / w2 + k3;
    const b21 = e * ((k1 + k2) * (c - zr * s) - (k3 + 1 / w2) * (wd * s + z * w * c)) + 1 / (w2 * dt);
    const b22 = -e * (k1 * (c - zr * s) - k3 * (wd * s + z * w * c)) - 1 / (w2 * dt);
    return { b0: -b12, b1: -(b11 - a22 * b12 + a12 * b22), b2: -(a12 * b21 - a22 * b11),
      a1: -(a11 + a22), a2: a11 * a22 - a12 * a21 };
  }

  // relative displacement history (leading zero = start at rest)
  function sdofDisp(acc, dt, T, z) {
    const n = acc.length + 1, u = new Float64Array(n);
    const { b0, b1, b2, a1, a2 } = njCoeffs(T, dt, z);
    let x1 = 0, x2 = 0, y1 = 0, y2 = 0;
    for (let i = 0; i < n; i++) {
      const x = i === 0 ? 0 : acc[i - 1];
      const y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2;
      u[i] = y; x2 = x1; x1 = x; y2 = y1; y1 = y;
    }
    return u;
  }
  const absMax = (a) => { let m = 0; for (let i = 0; i < a.length; i++) { const v = Math.abs(a[i]); if (v > m) m = v; } return m; };

  function responseSpectrum(acc, dt, periods = DEFAULT_PERIODS, z = 0.05) {
    return periods.map((T) => absMax(sdofDisp(acc, dt, T, z)) * (2 * Math.PI / T) ** 2);
  }

  const ANG = Array.from({ length: 180 }, (_, k) => k * Math.PI / 180);
  const COS = ANG.map(Math.cos), SIN = ANG.map(Math.sin);

  // Exact peaks over 180 angles without sorting: |projection| <= r(t), so
  // once a lower bound L on every angle's peak is known (from the samples
  // with the largest r), only samples with r(t) > L can matter.
  function rotdPeaks(u1, u2) {
    const n = u1.length, r = new Float64Array(n);
    let rmax = 0;
    for (let i = 0; i < n; i++) { const v = Math.hypot(u1[i], u2[i]); r[i] = v; if (v > rmax) rmax = v; }
    const peak = new Float64Array(180);
    const scan = (thr) => {
      for (let i = 0; i < n; i++) {
        if (r[i] < thr) continue;
        const x = u1[i], y = u2[i];
        for (let a = 0; a < 180; a++) { const p = Math.abs(COS[a] * x + SIN[a] * y); if (p > peak[a]) peak[a] = p; }
      }
    };
    scan(0.7 * rmax);
    let L = Infinity;
    for (let a = 0; a < 180; a++) if (peak[a] < L) L = peak[a];
    if (L < 0.7 * rmax) scan(L);   // revisit the samples between L and 0.7 rmax
    return peak;
  }
  const median = (arr) => { const s = Float64Array.from(arr).sort(); const m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };

  function pairSpectra(acc1, acc2, dt, periods = DEFAULT_PERIODS, z = 0.05) {
    const n = Math.max(acc1.length, acc2.length);
    const a1 = new Float64Array(n); a1.set(acc1);
    const a2 = new Float64Array(n); a2.set(acc2);
    const out = { h1: [], h2: [], geomean: [], rotd50: [], rotd100: [] };
    for (const T of periods) {
      const w2 = (2 * Math.PI / T) ** 2;
      const u1 = sdofDisp(a1, dt, T, z), u2 = sdofDisp(a2, dt, T, z);
      const s1 = absMax(u1) * w2, s2 = absMax(u2) * w2, rot = rotdPeaks(u1, u2);
      out.h1.push(s1); out.h2.push(s2); out.geomean.push(Math.sqrt(s1 * s2));
      out.rotd50.push(median(rot) * w2); out.rotd100.push(Math.max(...rot) * w2);
    }
    return out;
  }

  // ---------------------------------------------------------- intensity
  function cumtrapz(x, dt) {
    const out = new Float64Array(x.length);
    for (let i = 1; i < x.length; i++) out[i] = out[i - 1] + 0.5 * (x[i] + x[i - 1]) * dt;
    return out;
  }
  function interp(x, xs, ys) { // xs ascending (non-decreasing)
    if (x <= xs[0]) return ys[0];
    if (x >= xs[xs.length - 1]) return ys[ys.length - 1];
    let lo = 0, hi = xs.length - 1;
    while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (xs[mid] <= x) lo = mid; else hi = mid; }
    // match numpy.interp on flat segments: take the right-most equal xs
    if (xs[hi] === xs[lo]) return ys[hi];
    return ys[lo] + (ys[hi] - ys[lo]) * (x - xs[lo]) / (xs[hi] - xs[lo]);
  }
  function significantDuration(acc, dt, lo, hi) {
    const h = cumtrapz(acc.map((a) => a * a), dt), tot = h[h.length - 1];
    const hn = tot > 0 ? h.map((v) => v / tot) : h, t = h.map((_, i) => i * dt);
    return interp(hi, hn, t) - interp(lo, hn, t);
  }
  function intensityMeasures(acc, dt) {
    const vel = cumtrapz(acc.map((a) => a * G * 100), dt), disp = cumtrapz(vel, dt);
    const ia = cumtrapz(acc.map((a) => a * a), dt), cav = cumtrapz(acc.map(Math.abs), dt);
    return { pga: absMax(acc), pgv: absMax(vel), pgd: absMax(disp), ia: Math.PI * G / 2 * ia[ia.length - 1],
      d575: significantDuration(acc, dt, 0.05, 0.75), d595: significantDuration(acc, dt, 0.05, 0.95),
      cav: cav[cav.length - 1] };
  }

  // ----------------------------------------------------------- metadata
  const SYNONYMS = {
    rsn: ["recordsequencenumber", "rsn", "recordid"],
    event: ["earthquakename", "eqname", "event", "eventname", "earthquake"],
    year: ["year"], station: ["stationname", "station", "stationcode"],
    mw: ["magnitude", "mw", "earthquakemagnitude", "mag", "momentmagnitude"],
    mechanism: ["mechanism", "mechanismbasedonrakeangle", "faultmechanism"],
    rrup: ["rrupkm", "rrup", "clstdkm", "closestdistance", "rupturedistance"],
    rjb: ["rjbkm", "rjb"], vs30: ["vs30msec", "vs30ms", "vs30", "vs30msselectedforanalysis"],
    h1file: ["horizontal1accfilename", "h1accfilename", "h1file", "h1filename", "h1"],
    h2file: ["horizontal2accfilename", "h2accfilename", "h2file", "h2filename", "h2"],
    vfile: ["verticalaccfilename", "vaccfilename", "vfile", "vfilename"],
  };
  const NUMERIC = new Set(["rsn", "year", "mw", "rrup", "rjb", "vs30"]);
  const norm = (s) => s.toLowerCase().replace(/[^a-z0-9]/g, "");
  function csvRows(text) {
    const rows = []; let row = [], f = "", q = false;
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (q) { if (ch === '"') { if (text[i + 1] === '"') { f += '"'; i++; } else q = false; } else f += ch; }
      else if (ch === '"') q = true;
      else if (ch === ",") { row.push(f); f = ""; }
      else if (ch === "\n" || ch === "\r") { if (ch === "\r" && text[i + 1] === "\n") i++; row.push(f); rows.push(row); row = []; f = ""; }
      else f += ch;
    }
    if (f || row.length) { row.push(f); rows.push(row); }
    return rows;
  }
  function parseMetadata(text) {
    const rows = csvRows(text);
    let start = -1, cols = null;
    for (let i = 0; i < rows.length && start < 0; i++) {
      const n = rows[i].map(norm), c = {};
      for (const [field, names] of Object.entries(SYNONYMS)) {
        for (const nm of names) { const j = n.indexOf(nm); if (j >= 0) { c[field] = j; break; } }
      }
      if ("rsn" in c || ("h1file" in c && "h2file" in c)) { start = i; cols = c; }
    }
    if (start < 0) throw new Error("No header row with a record id (RSN) or H1/H2 file name columns was found in the metadata file.");
    const out = [];
    for (const row of rows.slice(start + 1)) {
      if (!row.length || row.every((x) => !x.trim())) break;
      const rec = {};
      for (const [field, j] of Object.entries(cols)) {
        if (j >= row.length) continue;
        const v = row[j].trim();
        if (!v || ["-", "-999", "NaN", "nan"].includes(v)) continue;
        if (NUMERIC.has(field)) { const x = Number(v); if (!Number.isFinite(x)) continue; rec[field] = field === "rsn" || field === "year" ? Math.trunc(x) : x; }
        else rec[field] = v;
      }
      if (Object.keys(rec).length) out.push(rec);
    }
    return out;
  }

  // ----------------------------------------------------------- database
  const VERTICAL = /(^|[-_.])(UP|DWN|DN|DOWN|V|Z|VER|VERT|HNZ|BHZ)$/i;
  const RSN = /RSN\s*(\d+)/i;
  const stemOf = (f) => f.split(/[\\/]/).pop().replace(/\.[^.]*$/, "");
  const groupKey = (s) => { const m = s.match(RSN); return m ? `RSN${+m[1]}` : s.split(/[-_.](?=[^-_.]*$)/)[0]; };
  let dbCounter = 0;

  function buildDatabase(name, regime, files, metaText, z = 0.05, onProgress) {
    if (!REGIMES.includes(regime)) throw new Error(`Regime must be one of ${REGIMES}.`);
    const db = { id: `db${++dbCounter}${Date.now().toString(36).slice(-4)}`, name, regime, pairs: [], warnings: [] };
    const records = {};
    for (const [fname, text] of Object.entries(files)) {
      try { records[stemOf(fname).toUpperCase()] = parseAT2(text, stemOf(fname)); }
      catch (e) { db.warnings.push(`${fname}: ${e.message}`); }
    }
    let meta = [];
    if (metaText) { try { meta = parseMetadata(metaText); } catch (e) { db.warnings.push(`metadata: ${e.message}`); } }
    const groups = [], used = new Set(), byRsn = new Map(meta.filter((m) => "rsn" in m).map((m) => [m.rsn, m]));
    for (const m of meta) {
      if (m.h1file && m.h2file) {
        const k1 = stemOf(m.h1file).toUpperCase(), k2 = stemOf(m.h2file).toUpperCase();
        if (records[k1] && records[k2]) { groups.push([k1, k2, m]); used.add(k1); used.add(k2); }
      }
    }
    const byKey = {};
    for (const [k, r] of Object.entries(records)) {
      if (used.has(k) || VERTICAL.test(r.name)) continue;
      (byKey[groupKey(r.name)] ||= []).push(k);
    }
    for (const key of Object.keys(byKey).sort()) {
      const ks = byKey[key].sort();
      const m = records[ks[0]].name.match(RSN), rsn = m ? +m[1] : null;
      const md = rsn !== null ? { ...(byRsn.get(rsn) || {}), rsn } : {};
      if (ks.length === 2) groups.push([ks[0], ks[1], md]);
      else { db.warnings.push(`${key}: found ${ks.length} horizontal file(s); expected 2 - used as single components only.`); ks.forEach((k) => groups.push([k, null, md])); }
    }
    groups.forEach(([k1, k2, md], gi) => {
      const r1 = records[k1], r2 = k2 ? records[k2] : null;
      if (r2 && Math.abs(r1.dt - r2.dt) > 1e-9) { db.warnings.push(`${r1.name}/${r2.name}: different time steps - skipped.`); return; }
      const m = { ...md }; delete m.h1file; delete m.h2file; delete m.vfile;
      if (!m.event) m.event = r1.meta.description.split(",")[0].trim() || null;
      const spectra = r2 ? pairSpectra(r1.acc, r2.acc, r1.dt, DEFAULT_PERIODS, z) : { h1: responseSpectrum(r1.acc, r1.dt, DEFAULT_PERIODS, z) };
      const im = r2 ? { h1: intensityMeasures(r1.acc, r1.dt), h2: intensityMeasures(r2.acc, r2.dt) } : { h1: intensityMeasures(r1.acc, r1.dt) };
      db.pairs.push({ id: `${db.id}:${db.pairs.length}`, has_ts: true, regime: null, h1: r1.name, h2: r2 ? r2.name : null, dt: r1.dt,
        npts: Math.max(r1.acc.length, r2 ? r2.acc.length : 0), meta: m, spectra, im });
      if (onProgress) onProgress(gi + 1, groups.length);
    });
    return db;
  }
  function dbSummary(db) {
    return { id: db.id, name: db.name, regime: db.regime, n_pairs: db.pairs.length,
      n_with_metadata: db.pairs.filter((p) => "mw" in p.meta).length,
      warnings: db.warnings.slice(0, 50), n_warnings: db.warnings.length };
  }

  // ---------------------------------------------------------- selection
  function interpLogLog(xNew, xs, ys) {
    const lx = [], ly = [];
    xs.forEach((x, i) => { if (x > 0 && ys[i] > 0 && Number.isFinite(ys[i])) { lx.push(Math.log(x)); ly.push(Math.log(ys[i])); } });
    if (lx.length < 2) return xNew.map(() => NaN);
    const lo = Math.exp(lx[0]) * (1 - 1e-9), hi = Math.exp(lx[lx.length - 1]) * (1 + 1e-9);
    return xNew.map((x) => (x < lo || x > hi ? NaN : Math.exp(interp(Math.log(x), lx, ly))));
  }
  function evalPeriods(tmin, tmax) {
    return [tmin, ...DEFAULT_PERIODS.filter((t) => t > tmin && t < tmax), tmax];
  }

  function selectAndScale(cfg, dbs, req) {
    const CRIT = Object.fromEntries(cfg.criteria.map((c) => [c.key, c]));
    const { tmin, tmax, mode = "mean", measure = "geomean" } = req;
    if (!(tmin > 0 && tmin < tmax)) throw new Error("Period range must satisfy 0 < Tmin < Tmax.");
    const tp = req.target.periods, ts = req.target.sa, pos = tp.filter((t) => t > 0);
    if (pos.length < 2) throw new Error("Target spectrum needs at least two points with T > 0.");
    if (tmin < Math.min(...pos) || tmax > Math.max(...pos))
      throw new Error(`Period range ${tmin}-${tmax} s lies outside the target spectrum (${Math.min(...pos)}-${Math.max(...pos)} s).`);
    const Te = evalPeriods(tmin, tmax), lnT = interpLogLog(Te, tp, ts).map(Math.log);
    const active = (req.criteria || []).filter((c) => c.enabled && CRIT[c.key]);
    const unscaled = active.filter((c) => CRIT[c.key].scale_exp === 0);
    const scaled = active.filter((c) => CRIT[c.key].scale_exp !== 0);
    const passes = (c, v) => v !== null && v !== undefined && Number.isFinite(v) &&
      !(c.min !== null && c.min !== undefined && v < c.min) && !(c.max !== null && c.max !== undefined && v > c.max);
    const imValue = (p, key, comp) => {
      if (comp) return p.im[comp] ? p.im[comp][key] : undefined;
      if (!p.im.h2) return undefined;
      return Math.sqrt(p.im.h1[key] * p.im.h2[key]);
    };
    const results = { periods: DEFAULT_PERIODS, regimes: {}, warnings: [] };
    for (const regime of REGIMES) {
      const nReq = Math.trunc(req.n_required?.[regime] || 0);
      const pool = [];
      for (const db of dbs) for (const p of db.pairs) if ((p.regime || db.regime) === regime) pool.push([p, db]);
      if (nReq <= 0) continue;
      if (!pool.length) { results.warnings.push(`${regime}: ${nReq} record(s) requested but the included databases have no records of this regime.`); continue; }
      const funnel = { candidates: 0, no_pair: 0, no_spectrum: 0, luf: 0, sf_limits: 0 };
      active.forEach((c) => (funnel[`crit_${c.key}`] = 0));
      const passing = [];
      for (const [p, db] of pool) {
        let comps = mode === "mean" ? [null] : ["h1", "h2"].filter((c) => p.spectra[c]);
        if (!comps.length) comps = ["missing"];
        for (const comp of comps) {
          funnel.candidates++;
          if (comp === null && p.has_ts !== false && !p.spectra.h2) { funnel.no_pair++; continue; }
          const key = comp === null ? measure : comp;
          if (!p.spectra[key]) { funnel.no_spectrum++; continue; }
          const luf = p.meta.luf;
          if (luf && luf > 0 && tmax > 1 / luf) { funnel.luf++; continue; }
          const value = (key, sf = 1) => {
            const info = CRIT[key];
            const v = info.source === "meta" ? p.meta[key] : imValue(p, key, comp);
            return v === undefined || v === null ? null : v * sf ** info.scale_exp;
          };
          let failed = unscaled.find((c) => !passes(c, value(c.key)));
          if (failed) { funnel[`crit_${failed.key}`]++; continue; }
          const recTe = interpLogLog(Te, DEFAULT_PERIODS, p.spectra[key]);
          if (!recTe.every(Number.isFinite)) { funnel.no_spectrum++; continue; }
          const lnR = recTe.map((v) => Math.log(Math.max(v, 1e-12)));
          const lnSf = lnT.reduce((s, v, i) => s + v - lnR[i], 0) / Te.length, sf = Math.exp(lnSf);
          if (!(req.sf_min <= sf && sf <= req.sf_max)) { funnel.sf_limits++; continue; }
          failed = scaled.find((c) => !passes(c, value(c.key, sf)));
          if (failed) { funnel[`crit_${failed.key}`]++; continue; }
          const misfit = Math.sqrt(lnT.reduce((s, v, i) => s + (v - lnR[i] - lnSf) ** 2, 0) / Te.length);
          const ims = Object.fromEntries(cfg.criteria.map((c) => [c.key, value(c.key, sf)]));
          passing.push({ misfit, sf, p, db, comp, ims });
        }
      }
      passing.sort((a, b) => a.misfit - b.misfit);
      const chosen = [], alternates = [], perEvent = {}, usedRec = new Set();
      for (const c of passing) {
        const ev = c.p.meta.event ? `${c.p.meta.event}|${c.p.meta.year ?? ""}`.toLowerCase() : `${c.db.id}:${c.p.id}`;
        if (usedRec.has(c.p.id)) continue;
        let bucket;
        if (chosen.length < nReq) {
          if (req.max_per_event && (perEvent[ev] || 0) >= req.max_per_event) continue;
          perEvent[ev] = (perEvent[ev] || 0) + 1; bucket = chosen;
        } else if (alternates.length < 10) bucket = alternates; else break;
        usedRec.add(c.p.id);
        bucket.push(candidate(c, regime, measure, bucket === chosen));
      }
      if (chosen.length < nReq) results.warnings.push(`${regime}: only ${chosen.length} of ${nReq} requested records satisfy the criteria.`);
      results.regimes[regime] = { n_required: nReq, funnel, n_passing: passing.length, records: chosen.concat(alternates) };
    }
    return results;
  }
  function candidate({ misfit, sf, p, db, comp, ims }, regime, measure, selected) {
    const sc = (a) => a.map((v) => v * sf);
    const spectra = comp === null ? { match: sc(p.spectra[measure]), h1: sc(p.spectra.h1), h2: sc(p.spectra.h2) }
      : { match: sc(p.spectra[comp]) };
    const files = comp === "h1" ? [p.h1] : comp === "h2" ? [p.h2] : [p.h1, ...(p.h2 ? [p.h2] : [])];
    const m = p.meta;
    return { id: `${p.id}:${comp || "pair"}`, database: db.name, regime, rsn: m.rsn ?? null, event: m.event ?? null,
      year: m.year ?? null, station: m.station ?? null, mechanism: m.mechanism ?? null, mw: m.mw ?? null,
      rrup: m.rrup ?? null, vs30: m.vs30 ?? null, luf: m.luf ?? null,
      component: comp === null ? "H1 + H2" : comp.toUpperCase(), files, dt: p.dt, npts: p.npts,
      has_ts: p.has_ts !== false, sf, misfit, im_scaled: ims, selected, spectra };
  }

  const api = { G, DEFAULT_PERIODS, REGIMES, parseAT2, sdofDisp, responseSpectrum, pairSpectra,
    intensityMeasures, parseMetadata, buildDatabase, dbSummary, selectAndScale };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.THSS = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
