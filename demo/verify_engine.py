"""Check the JavaScript demo engine (demo/engine.js) against the Python engine.

Run:  python demo/verify_engine.py      (needs node on PATH)
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from thss.database import build_database  # noqa: E402
from thss.selection import CRITERIA, MEASURES, Criterion, ScalingSettings, select_and_scale  # noqa: E402
from thss.spectra import DEFAULT_PERIODS  # noqa: E402
from tests.synth import synthetic_database  # noqa: E402

NODE = r"""
const E = require(process.argv[2]);
const inp = JSON.parse(require('fs').readFileSync(process.argv[3], 'utf8'));
const db = E.buildDatabase('v', 'crustal', inp.files, inp.meta);
const out = { pairs: db.pairs.map(p => ({ spectra: p.spectra, im: p.im, meta: p.meta })), sel: {} };
for (const [name, req] of Object.entries(inp.requests)) out.sel[name] = E.selectAndScale(inp.cfg, [db], req);
console.log(JSON.stringify(out));
"""


def main() -> int:
    files, meta = synthetic_database(10, dt=0.01)
    db = build_database("v", "crustal", files, meta)
    target = (1.7 * db.pairs[2].spectra["geomean"]).tolist()
    crit = [{"key": "mw", "enabled": True, "min": 5.6, "max": 7.6},
            {"key": "pga", "enabled": True, "min": 0.05, "max": 1.5}]
    requests = {
        mode + "_" + meas: dict(target={"periods": DEFAULT_PERIODS.tolist(), "sa": target},
                                criteria=crit, tmin=0.15, tmax=2.5, mode=mode, measure=meas,
                                n_required={"crustal": 4}, sf_min=0.2, sf_max=8, max_per_event=2)
        for mode, meas in [("mean", "geomean"), ("mean", "rotd50"), ("mean", "rotd100"),
                           ("single", "geomean")]
    }
    cfg = {"criteria": CRITERIA, "measures": MEASURES}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump({"files": files, "meta": meta, "requests": requests, "cfg": cfg}, f)
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as s:
        s.write(NODE)
    js = json.loads(subprocess.check_output(["node", s.name, str(ROOT / "demo" / "engine.js"), f.name]))

    worst = 0.0
    for p, q in zip(db.pairs, js["pairs"]):
        for k, v in p.spectra.items():
            worst = max(worst, float(np.max(np.abs(np.asarray(q["spectra"][k]) / v - 1))))
        for c in p.im:
            for k, v in p.im[c].items():
                worst = max(worst, abs(q["im"][c][k] / v - 1) if v else abs(q["im"][c][k]))
    print(f"spectra + intensity measures: max relative difference = {worst:.2e}")
    # Python stores database spectra as float32 (~6e-8 relative precision)
    ok = worst < 1e-6

    for name, req in requests.items():
        s = ScalingSettings(tmin=req["tmin"], tmax=req["tmax"], mode=req["mode"],
                            measure=req["measure"], n_required=req["n_required"],
                            sf_min=req["sf_min"], sf_max=req["sf_max"],
                            max_per_event=req["max_per_event"])
        py = select_and_scale(DEFAULT_PERIODS, target, [Criterion(**c) for c in crit], s,
                              [(db, "crustal")])["regimes"]["crustal"]
        jr = js["sel"][name]["regimes"]["crustal"]
        same_ids = [r["id"].split(":", 1)[1] for r in py["records"]] == \
                   [r["id"].split(":", 1)[1] for r in jr["records"]]
        sf_diff = max(abs(a["sf"] / b["sf"] - 1) for a, b in zip(py["records"], jr["records"]))
        same_funnel = py["funnel"] == jr["funnel"]
        # spectra returned to the browser may contain None (no data) in Python
        print(f"selection {name:16s}: same ranking={same_ids} same funnel={same_funnel} "
              f"max SF diff={sf_diff:.1e}")
        ok &= same_ids and same_funnel and sf_diff < 1e-6
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
