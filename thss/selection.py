"""Record selection and linear amplitude scaling of horizontal components."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .database import REGIMES, Database, PairEntry
from .spectra import DEFAULT_PERIODS

# Selection criteria shown on the "Input Parameters" tab.
#   source: "meta" -> record metadata; "im" -> computed from the time history
#   scale_exp: how the parameter changes with amplitude scale factor SF
#              (value_scaled = value * SF**scale_exp); 0 = unaffected.
CRITERIA = [
    {"key": "mw", "label": "Moment magnitude, Mw", "unit": "-", "group": "primary",
     "source": "meta", "scale_exp": 0},
    {"key": "rrup", "label": "Rupture distance, Rrup", "unit": "km", "group": "primary",
     "source": "meta", "scale_exp": 0},
    {"key": "vs30", "label": "Site Vs30", "unit": "m/s", "group": "primary",
     "source": "meta", "scale_exp": 0},
    {"key": "pga", "label": "Peak ground acceleration, PGA", "unit": "g",
     "group": "secondary", "source": "im", "scale_exp": 1},
    {"key": "pgv", "label": "Peak ground velocity, PGV", "unit": "cm/s",
     "group": "secondary", "source": "im", "scale_exp": 1},
    {"key": "ia", "label": "Arias intensity, Ia", "unit": "m/s",
     "group": "secondary", "source": "im", "scale_exp": 2},
    {"key": "d575", "label": "Significant duration, D5-75", "unit": "s",
     "group": "secondary", "source": "im", "scale_exp": 0},
    {"key": "d595", "label": "Significant duration, D5-95", "unit": "s",
     "group": "secondary", "source": "im", "scale_exp": 0},
    {"key": "cav", "label": "Cumulative absolute velocity, CAV", "unit": "g·s",
     "group": "secondary", "source": "im", "scale_exp": 1},
]
CRITERIA_BY_KEY = {c["key"]: c for c in CRITERIA}
MEASURES = {"geomean": "Geometric mean", "rotd50": "RotD50", "rotd100": "RotD100"}


@dataclass
class Criterion:
    key: str
    enabled: bool = False
    target: float | None = None
    min: float | None = None
    max: float | None = None

    def passes(self, value: float | None) -> bool:
        if value is None or not np.isfinite(value):
            return False
        if self.min is not None and value < self.min:
            return False
        if self.max is not None and value > self.max:
            return False
        return True


@dataclass
class ScalingSettings:
    tmin: float
    tmax: float
    mode: str = "mean"                  # "mean" (3D) | "single" (2D)
    measure: str = "geomean"            # for mode == "mean"
    n_required: dict = field(default_factory=lambda: {r: 0 for r in REGIMES})
    sf_min: float = 0.5
    sf_max: float = 4.0
    max_per_event: int | None = 3


def interp_loglog(x_new, x, y):
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = (x > 0) & (y > 0)
    return np.exp(np.interp(np.log(x_new), np.log(x[ok]), np.log(y[ok])))


def eval_periods(tmin: float, tmax: float) -> np.ndarray:
    inner = DEFAULT_PERIODS[(DEFAULT_PERIODS > tmin) & (DEFAULT_PERIODS < tmax)]
    return np.concatenate([[tmin], inner, [tmax]])


def _event_key(p: PairEntry, db: Database) -> str:
    ev = p.meta.get("event")
    if ev:
        return f"{ev}|{p.meta.get('year', '')}".lower()
    return f"{db.id}:{p.id}"


def _im_value(p: PairEntry, key: str, comp: str | None) -> float | None:
    if comp is not None:
        return p.im.get(comp, {}).get(key)
    v1, v2 = p.im["h1"].get(key), p.im.get("h2", {}).get(key)
    if v1 is None or v2 is None:
        return None
    return float(np.sqrt(v1 * v2))  # geometric mean of the two components


def select_and_scale(
    target_periods,
    target_sa,
    criteria: list[Criterion],
    settings: ScalingSettings,
    databases: list[tuple[Database, str]],
    n_alternates: int = 10,
) -> dict:
    """Run selection for every regime with a non-zero required count.

    ``databases`` is a list of (Database, regime) - the regime may override
    the one stored with the database.
    """
    s = settings
    if not (0 < s.tmin < s.tmax):
        raise ValueError("Period range must satisfy 0 < Tmin < Tmax.")
    tp = np.asarray(target_periods, float)
    ts = np.asarray(target_sa, float)
    pos = tp[tp > 0]
    if pos.size < 2:
        raise ValueError("Target spectrum needs at least two points with T > 0.")
    if s.tmin < pos.min() or s.tmax > pos.max():
        raise ValueError(f"Period range {s.tmin}-{s.tmax} s lies outside the target "
                         f"spectrum ({pos.min()}-{pos.max()} s).")
    if s.mode not in {"mean", "single"}:
        raise ValueError("Mode must be 'mean' or 'single'.")
    if s.mode == "mean" and s.measure not in MEASURES:
        raise ValueError(f"Measure must be one of {list(MEASURES)}.")

    Te = eval_periods(s.tmin, s.tmax)
    ln_target = np.log(interp_loglog(Te, tp, ts))
    active = [c for c in criteria if c.enabled and c.key in CRITERIA_BY_KEY]
    unscaled = [c for c in active if CRITERIA_BY_KEY[c.key]["scale_exp"] == 0]
    scaled = [c for c in active if CRITERIA_BY_KEY[c.key]["scale_exp"] != 0]

    results = {"periods": DEFAULT_PERIODS.tolist(), "regimes": {}, "warnings": []}
    for regime in REGIMES:
        n_req = int(s.n_required.get(regime, 0) or 0)
        dbs = [db for db, r in databases if r == regime]
        if n_req <= 0:
            continue
        if not dbs:
            results["warnings"].append(f"{regime}: {n_req} record(s) requested but no "
                                       "database is assigned to this regime.")
            continue

        funnel = {"candidates": 0, "no_pair": 0, "sf_limits": 0}
        funnel.update({f"crit_{c.key}": 0 for c in active})
        passing = []
        for db in dbs:
            for p in db.pairs:
                comps = [None] if s.mode == "mean" else [c for c in ("h1", "h2") if c in p.spectra]
                for comp in comps:
                    funnel["candidates"] += 1
                    if comp is None and "h2" not in p.spectra:
                        funnel["no_pair"] += 1
                        continue

                    def value(c, sf=1.0, comp=comp, p=p):
                        info = CRITERIA_BY_KEY[c.key]
                        v = (p.meta.get(c.key) if info["source"] == "meta"
                             else _im_value(p, c.key, comp))
                        return None if v is None else v * sf ** info["scale_exp"]

                    failed = next((c for c in unscaled if not c.passes(value(c))), None)
                    if failed:
                        funnel[f"crit_{failed.key}"] += 1
                        continue
                    spec = p.spectra[s.measure if comp is None else comp]
                    ln_rec = np.log(np.maximum(interp_loglog(Te, DEFAULT_PERIODS, spec), 1e-12))
                    ln_sf = float(np.mean(ln_target - ln_rec))
                    sf = float(np.exp(ln_sf))
                    if not (s.sf_min <= sf <= s.sf_max):
                        funnel["sf_limits"] += 1
                        continue
                    failed = next((c for c in scaled if not c.passes(value(c, sf))), None)
                    if failed:
                        funnel[f"crit_{failed.key}"] += 1
                        continue
                    misfit = float(np.sqrt(np.mean((ln_target - ln_rec - ln_sf) ** 2)))
                    ims = {c["key"]: value(Criterion(c["key"]), sf) for c in CRITERIA}
                    passing.append((misfit, sf, p, db, comp, ims))

        passing.sort(key=lambda x: x[0])
        chosen, alternates = [], []
        per_event: dict[str, int] = {}
        used_records: set[str] = set()
        for misfit, sf, p, db, comp, ims in passing:
            ek = _event_key(p, db)
            if p.id in used_records:
                continue  # 2D mode: only the better component of a record
            if len(chosen) < n_req:
                if s.max_per_event and per_event.get(ek, 0) >= s.max_per_event:
                    continue
                per_event[ek] = per_event.get(ek, 0) + 1
                bucket = chosen
            elif len(alternates) < n_alternates:
                bucket = alternates
            else:
                break
            used_records.add(p.id)
            bucket.append(_candidate_dict(p, db, regime, comp, sf, misfit, ims, s,
                                          selected=bucket is chosen))

        if len(chosen) < n_req:
            results["warnings"].append(f"{regime}: only {len(chosen)} of {n_req} requested "
                                       "records satisfy the criteria.")
        results["regimes"][regime] = {
            "n_required": n_req,
            "funnel": funnel,
            "n_passing": len(passing),
            "records": chosen + alternates,
        }
    return results


def _candidate_dict(p, db, regime, comp, sf, misfit, ims, s, selected) -> dict:
    spectra = {}
    if comp is None:
        spectra["match"] = (p.spectra[s.measure] * sf).tolist()
        spectra["h1"] = (p.spectra["h1"] * sf).tolist()
        spectra["h2"] = (p.spectra["h2"] * sf).tolist()
        component = "H1 + H2"
    else:
        spectra["match"] = (p.spectra[comp] * sf).tolist()
        component = comp.upper()
    files = [p.h1] + ([p.h2] if p.h2 else [])
    if comp == "h2":
        files = [p.h2]
    elif comp == "h1":
        files = [p.h1]
    m = p.meta
    return {
        "id": f"{p.id}:{comp or 'pair'}", "database": db.name, "regime": regime,
        "rsn": m.get("rsn"), "event": m.get("event"), "year": m.get("year"),
        "station": m.get("station"), "mechanism": m.get("mechanism"),
        "mw": m.get("mw"), "rrup": m.get("rrup"), "vs30": m.get("vs30"),
        "component": component, "files": files, "dt": p.dt, "npts": p.npts,
        "sf": sf, "misfit": misfit, "im_scaled": ims, "selected": selected,
        "spectra": spectra,
    }
