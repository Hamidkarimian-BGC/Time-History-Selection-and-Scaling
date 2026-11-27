"""Selection and scaling: scale factors, criteria, limits and suite statistics with known answers."""

import numpy as np
import pytest

from earthquake_record_selection.constants import SPECTRUM_PERIODS_S
from earthquake_record_selection.database import Database, DatabaseSpec, build_database
from earthquake_record_selection.metadata import parse_flatfile, read_rows
from earthquake_record_selection.selection import (
    Criterion,
    ScalingSettings,
    TargetSpectrum,
    fit_scale_factor,
    select_and_scale,
    suite_statistics,
)
from tests.synth import synthetic_database


@pytest.fixture(scope="module")
def db() -> Database:
    """Eight synthetic records with PEER-style metadata."""
    files, meta = synthetic_database(8)
    return build_database(DatabaseSpec("synthetic", "crustal"), files, parse_flatfile(read_rows(meta)))


def settings(**overrides: object) -> ScalingSettings:
    """Default test settings: 0.2-2 s, three crustal records, wide SF limits, no event limit."""
    base = {
        "tmin_s": 0.2,
        "tmax_s": 2.0,
        "n_required": {"crustal": 3},
        "sf_min": 0.1,
        "sf_max": 10,
        "max_per_event": None,
    }
    base.update(overrides)
    return ScalingSettings(**base)


def target_from(spectrum: np.ndarray) -> TargetSpectrum:
    """A target defined on the app's spectrum periods."""
    return TargetSpectrum(SPECTRUM_PERIODS_S, np.asarray(spectrum, dtype=float))


def test_fit_scale_factor_known_answer() -> None:
    """Target = 2 × record everywhere: SF = 2, no misfit. A ×e / ×1/e ripple: SF = 1, misfit = 1."""
    sf, misfit = fit_scale_factor(np.log([2.0, 4.0, 6.0]), np.log([1.0, 2.0, 3.0]))
    assert sf == pytest.approx(2.0) and misfit == pytest.approx(0.0, abs=1e-12)
    sf, misfit = fit_scale_factor(np.array([1.0, -1.0]), np.zeros(2))
    assert sf == pytest.approx(1.0) and misfit == pytest.approx(1.0)


def test_exact_scale_factor_recovered(db: Database) -> None:
    """Target = 2.5 × a record's geomean spectrum: that record ranks first with SF 2.5 and zero misfit."""
    rec = db.records[3]
    out = select_and_scale(target_from(2.5 * rec.spectra["geomean"]), [], settings(), [db])
    best = out["regimes"]["crustal"]["records"][0]
    assert best["rsn"] == rec.meta["rsn"]
    assert best["sf"] == pytest.approx(2.5, rel=1e-5)
    assert best["misfit"] == pytest.approx(0.0, abs=1e-5)
    geo_pga = np.sqrt(rec.im["h1"]["pga"] * rec.im["h2"]["pga"])
    assert best["im_scaled"]["pga"] == pytest.approx(2.5 * geo_pga, rel=1e-5)  # PGA scales with SF
    geo_ia = np.sqrt(rec.im["h1"]["ia"] * rec.im["h2"]["ia"])
    assert best["im_scaled"]["ia"] == pytest.approx(2.5**2 * geo_ia, rel=1e-5)  # Arias intensity with SF²


def test_single_component_mode(db: Database) -> None:
    """2D mode fits components on their own and never picks both components of one record."""
    rec = db.records[5]
    out = select_and_scale(target_from(0.8 * rec.spectra["h2"]), [], settings(mode="single"), [db])
    recs = out["regimes"]["crustal"]["records"]
    assert recs[0]["component"] == "H2" and recs[0]["sf"] == pytest.approx(0.8, rel=1e-5)
    ids = [r["id"].rsplit(":", 1)[0] for r in recs if r["selected"]]
    assert len(ids) == len(set(ids))


def test_criteria_filter_and_funnel(db: Database) -> None:
    """Records outside the criteria are removed and counted; too few left gives a warning."""
    crit = [Criterion("mw", True, 6.0, 5.9, 6.6), Criterion("vs30", True, None, None, 400)]
    out = select_and_scale(
        target_from(db.records[0].spectra["geomean"]), crit, settings(n_required={"crustal": 8}), [db]
    )
    reg = out["regimes"]["crustal"]
    assert all(5.9 <= r["mw"] <= 6.6 and r["vs30"] <= 400 for r in reg["records"])
    assert reg["funnel"]["candidates"] == 8
    assert reg["funnel"]["crit_mw"] + reg["funnel"]["crit_vs30"] + reg["n_passing"] == 8
    assert out["warnings"]


def test_max_per_event(db: Database) -> None:
    """With one record per event allowed, the selected records come from different events."""
    out = select_and_scale(target_from(db.records[0].spectra["geomean"]), [], settings(max_per_event=1), [db])
    events = [r["event"] for r in out["regimes"]["crustal"]["records"] if r["selected"]]
    assert len(events) == len(set(events)) == 3


def test_scale_factor_limits(db: Database) -> None:
    """A target 100 × too strong needs SF ≈ 100, outside the limits: nothing passes."""
    out = select_and_scale(target_from(100 * db.records[0].spectra["geomean"]), [], settings(sf_max=4), [db])
    reg = out["regimes"]["crustal"]
    assert reg["funnel"]["sf_limits"] > 0
    assert all(r["sf"] <= 4 for r in reg["records"])
    assert all(r["rsn"] != db.records[0].meta["rsn"] for r in reg["records"])  # its SF would be 100


@pytest.mark.parametrize(
    ("periods", "sa", "kwargs"),
    [
        ([0.1, 1.0], [0.5, 0.2], {"tmax_s": 3.0}),  # range outside the target
        ([0.1, 1.0], [0.5, float("nan")], {}),  # NaN in the target
        ([0.1], [0.5], {}),  # one point
    ],
)
def test_bad_targets_raise(db: Database, periods: list[float], sa: list[float], kwargs: dict) -> None:
    """Invalid targets or ranges raise with a message instead of giving results."""
    with pytest.raises(ValueError):
        select_and_scale(TargetSpectrum(periods, sa), [], settings(**kwargs), [db])


def test_bad_settings_raise() -> None:
    """Empty or out-of-range period ranges and inverted SF limits are rejected."""
    with pytest.raises(ValueError):
        settings(tmin_s=2.0, tmax_s=1.0)
    with pytest.raises(ValueError):
        settings(sf_min=5.0, sf_max=1.0)
    with pytest.raises(ValueError, match="0.01-10 s"):
        settings(tmax_s=12.0)  # beyond the periods spectra are computed for


def test_suite_statistics_known_answer() -> None:
    """Records at 0.5 × and 2 × the target: geometric mean = target, ratio = 1 everywhere."""
    sa = 0.3 * np.ones_like(SPECTRUM_PERIODS_S)
    out = suite_statistics(target_from(sa), [list(0.5 * sa), list(2.0 * sa)], 0.2, 2.0)
    np.testing.assert_allclose(out["mean_g"], sa)
    assert out["ratio_min"] == pytest.approx(1.0) and out["ratio_max"] == pytest.approx(1.0)


def test_suite_statistics_ratio_and_gaps() -> None:
    """Mean 0.8 × target below 1 s and 1.2 × above: min 0.8, max 1.2. A gap makes the mean None there."""
    sa = 0.3 * np.ones_like(SPECTRUM_PERIODS_S)
    rec = np.where(SPECTRUM_PERIODS_S < 1.0, 0.8, 1.2) * sa
    out = suite_statistics(target_from(sa), [list(rec)], 0.2, 2.0)
    assert out["ratio_min"] == pytest.approx(0.8) and out["ratio_min_period_s"] < 1.0
    assert out["ratio_max"] == pytest.approx(1.2) and out["ratio_max_period_s"] > 1.0
    gap = [None, *list(rec[1:])]
    assert suite_statistics(target_from(sa), [gap], 0.2, 2.0)["mean_g"][0] is None
    assert suite_statistics(target_from(sa), [], 0.2, 2.0)["ratio_min"] is None
