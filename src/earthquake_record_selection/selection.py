"""Record selection, linear amplitude scaling of horizontal components, and suite statistics."""

from dataclasses import dataclass, field

import numpy as np

from earthquake_record_selection.constants import (
    DEFAULT_MAX_PER_EVENT,
    DEFAULT_SF_MAX,
    DEFAULT_SF_MIN,
    MIN_TARGET_POINTS,
    N_ALTERNATES,
    REGIMES,
    RELATIVE_EDGE_TOLERANCE,
    SA_FLOOR_G,
    SPECTRUM_PERIOD_MAX_S,
    SPECTRUM_PERIOD_MIN_S,
    SPECTRUM_PERIODS_S,
)
from earthquake_record_selection.database import Database, DatabaseRecord

# Selection criteria shown on the Input Parameters tab.
#   source:    "meta" = record metadata; "im" = computed from the time series (or the flatfile)
#   scale_exp: how the value changes with the amplitude scale factor SF: value × SF**scale_exp
CRITERIA = [
    {
        "key": "mw",
        "label": "Moment magnitude, Mw",
        "unit": "-",
        "group": "primary",
        "source": "meta",
        "scale_exp": 0,
    },
    {
        "key": "rrup",
        "label": "Rupture distance, Rrup",
        "unit": "km",
        "group": "primary",
        "source": "meta",
        "scale_exp": 0,
    },
    {
        "key": "vs30",
        "label": "Site Vs30",
        "unit": "m/s",
        "group": "primary",
        "source": "meta",
        "scale_exp": 0,
    },
    {
        "key": "pga",
        "label": "Peak ground acceleration, PGA",
        "unit": "g",
        "group": "secondary",
        "source": "im",
        "scale_exp": 1,
    },
    {
        "key": "pgv",
        "label": "Peak ground velocity, PGV",
        "unit": "cm/s",
        "group": "secondary",
        "source": "im",
        "scale_exp": 1,
    },
    {
        "key": "ia",
        "label": "Arias intensity, Ia",
        "unit": "m/s",
        "group": "secondary",
        "source": "im",
        "scale_exp": 2,
    },
    {
        "key": "d575",
        "label": "Significant duration, D5-75",
        "unit": "s",
        "group": "secondary",
        "source": "im",
        "scale_exp": 0,
    },
    {
        "key": "d595",
        "label": "Significant duration, D5-95",
        "unit": "s",
        "group": "secondary",
        "source": "im",
        "scale_exp": 0,
    },
    {
        "key": "cav",
        "label": "Cumulative absolute velocity, CAV",
        "unit": "g·s",
        "group": "secondary",
        "source": "im",
        "scale_exp": 1,
    },
]
CRITERIA_BY_KEY = {c["key"]: c for c in CRITERIA}
MEASURES = {"geomean": "Geometric mean", "rotd50": "RotD50", "rotd100": "RotD100"}
MODES = ("mean", "single")


@dataclass
class TargetSpectrum:
    """The spectrum records are scaled to.

    Attributes:
        period_s: Periods (s), >= 0 (a T = 0 point is the PGA and is not used for scaling).
        sa_g: Spectral acceleration (g) at each period, > 0.
    """

    period_s: np.ndarray
    sa_g: np.ndarray

    def __post_init__(self) -> None:
        """Check the spectrum.

        Raises:
            ValueError: If the lengths differ, a value is not finite, a period is negative, an Sa is not
                positive, or there are fewer than two points with T > 0.
        """
        self.period_s = np.asarray(self.period_s, dtype=float)
        self.sa_g = np.asarray(self.sa_g, dtype=float)
        if self.period_s.shape != self.sa_g.shape:
            raise ValueError("The target spectrum needs one Sa value per period.")
        if not (np.all(np.isfinite(self.period_s)) and np.all(np.isfinite(self.sa_g))):
            raise ValueError("The target spectrum has blank or non-numeric values.")
        if np.any(self.period_s < 0) or np.any(self.sa_g <= 0):
            raise ValueError("Target periods must be 0 or more and Sa values must be positive.")
        if np.count_nonzero(self.period_s > 0) < MIN_TARGET_POINTS:
            raise ValueError("The target spectrum needs at least two points with a period above 0.")

    def at(self, period_s: np.ndarray) -> np.ndarray:
        """Target Sa (g), interpolated linearly in log-log space; NaN outside its period range."""
        keep = self.period_s > 0
        return interp_loglog(period_s, self.period_s[keep], self.sa_g[keep])


@dataclass
class Criterion:
    """One selection criterion.

    Attributes:
        key: One of the ``CRITERIA`` keys.
        enabled: Whether records must meet it.
        target: The value aimed for (shown for reference; not used to rank).
        min: Lowest acceptable value, or None.
        max: Highest acceptable value, or None.
    """

    key: str
    enabled: bool = False
    target: float | None = None
    min: float | None = None
    max: float | None = None

    def passes(self, value: float | None) -> bool:
        """Whether a value is present, finite and within [min, max]."""
        if value is None or not np.isfinite(value):
            return False
        return (self.min is None or value >= self.min) and (self.max is None or value <= self.max)


@dataclass
class ScalingSettings:
    """How records are scaled and how many are needed.

    Attributes:
        tmin_s: Shortest period of the matching range (s).
        tmax_s: Longest period of the matching range (s).
        mode: ``mean``: one scale factor per record fitted to the mean horizontal spectrum and applied to
            both components (3D analysis). ``single``: each component is fitted on its own (2D analysis).
        measure: Mean horizontal spectrum for ``mean`` mode: ``geomean``, ``rotd50`` or ``rotd100``.
        n_required: Regime -> number of records needed.
        sf_min: Smallest scale factor allowed.
        sf_max: Largest scale factor allowed.
        max_per_event: Most records allowed from one earthquake (None = no limit).
    """

    tmin_s: float
    tmax_s: float
    mode: str = "mean"
    measure: str = "geomean"
    n_required: dict[str, int] = field(default_factory=dict)
    sf_min: float = DEFAULT_SF_MIN
    sf_max: float = DEFAULT_SF_MAX
    max_per_event: int | None = DEFAULT_MAX_PER_EVENT

    def __post_init__(self) -> None:
        """Check the settings.

        Raises:
            ValueError: For an empty period range or one outside the computed spectra (0.01-10 s), an unknown
                mode or measure, or bad scale-factor limits.
        """
        if not 0 < self.tmin_s < self.tmax_s:
            raise ValueError("The period range must satisfy 0 < Tmin < Tmax.")
        if self.tmin_s < SPECTRUM_PERIOD_MIN_S or self.tmax_s > SPECTRUM_PERIOD_MAX_S:
            raise ValueError(
                f"The period range must lie within {SPECTRUM_PERIOD_MIN_S:g}-{SPECTRUM_PERIOD_MAX_S:g} s, "
                "the periods record spectra are computed for."
            )
        if self.mode not in MODES:
            raise ValueError("The scaling mode must be 'mean' or 'single'.")
        if self.measure not in MEASURES:
            raise ValueError(f"The mean definition must be one of {', '.join(MEASURES)}.")
        if not 0 < self.sf_min <= self.sf_max:
            raise ValueError("Scale-factor limits must satisfy 0 < min <= max.")


def interp_loglog(x_new: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Linear interpolation in log-log space.

    Args:
        x_new: Where to interpolate (> 0).
        x: Known x values (> 0), ascending.
        y: Known y values; non-finite or non-positive values are ignored.

    Returns:
        Interpolated values; NaN outside the range of the usable known points.
    """
    x, y, x_new = np.asarray(x, float), np.asarray(y, float), np.asarray(x_new, float)
    ok = (x > 0) & np.isfinite(y) & (y > 0)
    if ok.sum() < MIN_TARGET_POINTS:
        return np.full(x_new.shape, np.nan)
    out = np.exp(np.interp(np.log(x_new), np.log(x[ok]), np.log(y[ok])))
    lo, hi = x[ok].min() * (1 - RELATIVE_EDGE_TOLERANCE), x[ok].max() * (1 + RELATIVE_EDGE_TOLERANCE)
    out[(x_new < lo) | (x_new > hi)] = np.nan
    return out


def matching_periods(tmin_s: float, tmax_s: float) -> np.ndarray:
    """Periods (s) the fit is evaluated at: Tmin, the spectrum periods strictly inside, and Tmax."""
    inner = SPECTRUM_PERIODS_S[(SPECTRUM_PERIODS_S > tmin_s) & (SPECTRUM_PERIODS_S < tmax_s)]
    return np.concatenate([[tmin_s], inner, [tmax_s]])


def fit_scale_factor(ln_target: np.ndarray, ln_record: np.ndarray) -> tuple[float, float]:
    """Scale factor that minimises the mean squared log misfit, and the misfit left after scaling.

    ln SF = mean(ln Sa_target - ln Sa_record), the least-squares solution of
    min Σ (ln Sa_target - ln(SF · Sa_record))².

    Args:
        ln_target: ln of the target Sa at the matching periods.
        ln_record: ln of the record's Sa at the same periods.

    Returns:
        (SF, RMS of the remaining ln residual).
    """
    ln_sf = float(np.mean(ln_target - ln_record))
    misfit = float(np.sqrt(np.mean((ln_target - ln_record - ln_sf) ** 2)))
    return float(np.exp(ln_sf)), misfit


def _im_value(rec: DatabaseRecord, key: str, component: str | None) -> float | None:
    """A computed intensity measure: one component's, or the geometric mean of H1 and H2.

    Without time series, the flatfile's value is used (typically a RotD50 or geometric-mean value).
    """
    if component is not None:
        return rec.im.get(component, {}).get(key)
    if "h1" in rec.im and "h2" in rec.im:
        v1, v2 = rec.im["h1"].get(key), rec.im["h2"].get(key)
        return None if v1 is None or v2 is None else float(np.sqrt(v1 * v2))
    return rec.meta.get(key)


def criterion_value(rec: DatabaseRecord, key: str, component: str | None, sf: float = 1.0) -> float | None:
    """A record's value for a criterion, after scaling by ``sf`` where the measure depends on amplitude.

    Args:
        rec: The record.
        key: Criterion key.
        component: ``h1`` or ``h2`` in single-component mode, None for the pair.
        sf: Amplitude scale factor.

    Returns:
        The value, or None if the record doesn't have it.
    """
    info = CRITERIA_BY_KEY[key]
    value = rec.meta.get(key) if info["source"] == "meta" else _im_value(rec, key, component)
    return None if value is None else value * sf ** info["scale_exp"]


@dataclass
class _Candidate:
    rec: DatabaseRecord
    db: Database
    component: str | None
    sf: float
    misfit: float


class _RegimeSearch:
    """Screens and ranks the records of one regime."""

    def __init__(self, target: TargetSpectrum, criteria: list[Criterion], settings: ScalingSettings) -> None:
        self.settings = settings
        self.periods_s = matching_periods(settings.tmin_s, settings.tmax_s)
        self.ln_target = np.log(target.at(self.periods_s))
        active = [c for c in criteria if c.enabled and c.key in CRITERIA_BY_KEY]
        self.active = active
        self.unscaled = [c for c in active if CRITERIA_BY_KEY[c.key]["scale_exp"] == 0]
        self.scaled = [c for c in active if CRITERIA_BY_KEY[c.key]["scale_exp"] != 0]
        self.funnel: dict[str, int] = {"candidates": 0, "no_pair": 0, "no_spectrum": 0, "luf": 0, "sf_limits": 0}
        self.funnel.update({f"crit_{c.key}": 0 for c in active})
        self.flatfile_only = 0

    def screen(self, rec: DatabaseRecord, db: Database, component: str | None) -> _Candidate | None:
        """Apply every check to one record (or one component); count the first one it fails."""
        s = self.settings
        self.funnel["candidates"] += 1
        if component is None and rec.has_time_series and "h2" not in rec.spectra:
            self.funnel["no_pair"] += 1
            return None
        key = s.measure if component is None else component
        if key not in rec.spectra:
            self.funnel["no_spectrum"] += 1
            self.flatfile_only += not rec.has_time_series and "rotd50" in rec.spectra
            return None
        luf_hz = rec.meta.get("luf")
        if luf_hz and luf_hz > 0 and s.tmax_s > 1.0 / luf_hz:
            self.funnel["luf"] += 1  # the record is not usable up to Tmax (usable period = 1 / LUF)
            return None
        failed = next((c for c in self.unscaled if not c.passes(criterion_value(rec, c.key, component))), None)
        if failed:
            self.funnel[f"crit_{failed.key}"] += 1
            return None
        rec_sa = interp_loglog(self.periods_s, SPECTRUM_PERIODS_S, np.asarray(rec.spectra[key], dtype=float))
        if not np.all(np.isfinite(rec_sa)):
            self.funnel["no_spectrum"] += 1  # the spectrum doesn't cover the period range
            return None
        sf, misfit = fit_scale_factor(self.ln_target, np.log(np.maximum(rec_sa, SA_FLOOR_G)))
        if not s.sf_min <= sf <= s.sf_max:
            self.funnel["sf_limits"] += 1
            return None
        failed = next((c for c in self.scaled if not c.passes(criterion_value(rec, c.key, component, sf))), None)
        if failed:
            self.funnel[f"crit_{failed.key}"] += 1
            return None
        return _Candidate(rec, db, component, sf, misfit)

    def choose(self, passing: list[_Candidate], n_required: int) -> tuple[list[_Candidate], list[_Candidate]]:
        """Best-fitting records first, at most ``max_per_event`` per earthquake and one component per record."""
        chosen: list[_Candidate] = []
        alternates: list[_Candidate] = []
        per_event: dict[str, int] = {}
        used: set[str] = set()
        for c in sorted(passing, key=lambda c: c.misfit):
            if c.rec.id in used:
                continue
            event = _event_key(c.rec)
            if len(chosen) < n_required:
                if self.settings.max_per_event and per_event.get(event, 0) >= self.settings.max_per_event:
                    continue
                per_event[event] = per_event.get(event, 0) + 1
                chosen.append(c)
            elif len(alternates) < N_ALTERNATES:
                alternates.append(c)
            else:
                break
            used.add(c.rec.id)
        return chosen, alternates


def _event_key(rec: DatabaseRecord) -> str:
    event = rec.meta.get("event")
    return f"{event}|{rec.meta.get('year', '')}".lower() if event else rec.id


def select_and_scale(
    target: TargetSpectrum, criteria: list[Criterion], settings: ScalingSettings, databases: list[Database]
) -> dict:
    """Select and linearly scale records for every regime with a required count above zero.

    Each candidate's scale factor minimises the log misfit to the target over [Tmin, Tmax] (see
    ``fit_scale_factor``). Candidates are screened in this order, and the first check failed is counted:
    H1/H2 pair present, spectrum available, usable period (1/LUF) >= Tmax, unscaled criteria, scale-factor
    limits, scaled criteria. Passing candidates are ranked by misfit.

    Args:
        target: The target spectrum.
        criteria: Selection criteria (only enabled ones apply).
        settings: Period range, mode, counts and limits.
        databases: Databases to search; each record's regime is its own, or its database's default.

    Returns:
        ``periods_s``, ``regimes`` (per regime: ``n_required``, ``funnel``, ``n_passing`` and ``records``,
        the selected records followed by up to ``N_ALTERNATES`` alternates) and ``warnings``.

    Raises:
        ValueError: If the period range lies outside the target spectrum.
    """
    positive = target.period_s[target.period_s > 0]
    if settings.tmin_s < positive.min() or settings.tmax_s > positive.max():
        raise ValueError(
            f"The period range {settings.tmin_s:g}-{settings.tmax_s:g} s lies outside the target spectrum "
            f"({positive.min():g}-{positive.max():g} s)."
        )
    results: dict = {"periods_s": SPECTRUM_PERIODS_S.tolist(), "regimes": {}, "warnings": []}
    for regime in REGIMES:
        n_required = int(settings.n_required.get(regime, 0) or 0)
        if n_required <= 0:
            continue
        pool = [(rec, db) for db in databases for rec in db.records if (rec.regime or db.regime) == regime]
        if not pool:
            results["warnings"].append(
                f"{regime}: {n_required} record(s) requested but the included databases have no {regime} records."
            )
            continue
        search = _RegimeSearch(target, criteria, settings)
        passing = []
        for rec, db in pool:
            components = (
                [None] if settings.mode == "mean" else [c for c in ("h1", "h2") if c in rec.spectra] or ["missing"]
            )
            for component in components:
                cand = search.screen(rec, db, component)
                if cand:
                    passing.append(cand)
        chosen, alternates = search.choose(passing, n_required)
        if search.flatfile_only:
            fix = (
                "the single-component (2D) mode needs H1 and H2 spectra"
                if settings.mode == "single"
                else "choose RotD50 as the mean definition to include them"
            )
            results["warnings"].append(
                f"{regime}: {search.flatfile_only} record(s) have only flatfile RotD50 spectra (no time series yet) "
                f"and were skipped - {fix}."
            )
        if len(chosen) < n_required:
            results["warnings"].append(
                f"{regime}: only {len(chosen)} of {n_required} requested records satisfy the criteria."
            )
        results["regimes"][regime] = {
            "n_required": n_required,
            "funnel": search.funnel,
            "n_passing": len(passing),
            "records": [_as_dict(c, regime, settings, True) for c in chosen]
            + [_as_dict(c, regime, settings, False) for c in alternates],
        }
    return results


def _nan_to_none(values: np.ndarray) -> list[float | None]:
    return [float(v) if np.isfinite(v) else None for v in values]


def _as_dict(c: _Candidate, regime: str, settings: ScalingSettings, selected: bool) -> dict:
    """A candidate as JSON for the page: metadata, SF, misfit, scaled IMs and scaled spectra (g)."""
    rec = c.rec

    def scaled(key: str) -> list[float | None]:
        return _nan_to_none(np.asarray(rec.spectra[key], dtype=float) * c.sf)

    if c.component is None:
        spectra = {"match": scaled(settings.measure)}
        spectra.update({k: scaled(k) for k in ("h1", "h2") if k in rec.spectra})
        component, files = "H1 + H2", [f for f in (rec.h1, rec.h2) if f]
    else:
        spectra = {"match": scaled(c.component)}
        component, files = c.component.upper(), [getattr(rec, c.component)]
    m = rec.meta
    return {
        "id": f"{rec.id}:{c.component or 'pair'}",
        "database": c.db.name,
        "regime": regime,
        **{k: m.get(k) for k in ("rsn", "event", "year", "station", "mechanism", "mw", "rrup", "vs30", "luf")},
        "component": component,
        "files": files,
        "dt_s": rec.dt_s,
        "npts": rec.npts,
        "has_time_series": rec.has_time_series,
        "sf": c.sf,
        "misfit": c.misfit,
        "im_scaled": {k["key"]: criterion_value(rec, k["key"], c.component, c.sf) for k in CRITERIA},
        "selected": selected,
        "spectra": spectra,
    }


def suite_statistics(target: TargetSpectrum, spectra_g: list[list[float | None]], tmin_s: float, tmax_s: float) -> dict:
    """Geometric-mean spectrum of a suite of scaled records and its ratio to the target.

    Args:
        target: The target spectrum.
        spectra_g: Scaled PSA (g) of each record on ``SPECTRUM_PERIODS_S`` (None where not available).
        tmin_s: Shortest period of the matching range (s).
        tmax_s: Longest period of the matching range (s).

    Returns:
        ``periods_s``; ``mean_g``, the geometric mean at each period (None where any record has no value);
        and over the matching periods ``ratio_min`` and ``ratio_max`` of mean / target, with the periods
        (``ratio_min_period_s``, ``ratio_max_period_s``) where they occur. Ratios are None when the suite
        is empty or the mean doesn't cover the range.

    Raises:
        ValueError: If a spectrum has the wrong length.
    """
    out: dict = {"periods_s": SPECTRUM_PERIODS_S.tolist(), "n_records": len(spectra_g)}
    out.update(mean_g=None, ratio_min=None, ratio_max=None, ratio_min_period_s=None, ratio_max_period_s=None)
    if not spectra_g:
        return out
    if any(len(s) != SPECTRUM_PERIODS_S.size for s in spectra_g):
        raise ValueError(f"Each spectrum needs {SPECTRUM_PERIODS_S.size} values.")
    arr = np.array([[np.nan if v is None else v for v in s] for s in spectra_g], dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        mean = np.exp(np.mean(np.log(np.where(arr > 0, arr, np.nan)), axis=0))
    out["mean_g"] = _nan_to_none(mean)
    periods = matching_periods(tmin_s, tmax_s)
    ratio = interp_loglog(periods, SPECTRUM_PERIODS_S, mean) / target.at(periods)
    if np.all(np.isfinite(ratio)):
        i_min, i_max = int(np.argmin(ratio)), int(np.argmax(ratio))
        out.update(
            ratio_min=float(ratio[i_min]),
            ratio_max=float(ratio[i_max]),
            ratio_min_period_s=float(periods[i_min]),
            ratio_max_period_s=float(periods[i_max]),
        )
    return out
