import numpy as np
import pytest

from thss.database import build_database
from thss.selection import Criterion, ScalingSettings, select_and_scale
from thss.spectra import DEFAULT_PERIODS
from tests.synth import synthetic_database


@pytest.fixture(scope="module")
def db():
    files, meta = synthetic_database(8)
    return build_database("synthetic", "crustal", files, meta)


def settings(**kw):
    base = dict(tmin=0.2, tmax=2.0, n_required={"crustal": 3}, sf_min=0.1, sf_max=10,
                max_per_event=None)
    base.update(kw)
    return ScalingSettings(**base)


def test_exact_scale_factor_recovered(db):
    """If the target is 2.5 x a record's geomean spectrum, that record is
    ranked first with SF = 2.5 and zero misfit."""
    rec = db.pairs[3]
    target = 2.5 * rec.spectra["geomean"]
    out = select_and_scale(DEFAULT_PERIODS, target, [], settings(), [(db, "crustal")])
    best = out["regimes"]["crustal"]["records"][0]
    assert best["rsn"] == rec.meta["rsn"]
    assert best["sf"] == pytest.approx(2.5, rel=1e-6)
    assert best["misfit"] == pytest.approx(0.0, abs=1e-6)
    assert best["im_scaled"]["pga"] == pytest.approx(
        2.5 * np.sqrt(rec.im["h1"]["pga"] * rec.im["h2"]["pga"]), rel=1e-6)
    assert best["im_scaled"]["ia"] == pytest.approx(
        2.5**2 * np.sqrt(rec.im["h1"]["ia"] * rec.im["h2"]["ia"]), rel=1e-6)


def test_single_component_mode(db):
    rec = db.pairs[5]
    target = 0.8 * rec.spectra["h2"]
    out = select_and_scale(DEFAULT_PERIODS, target, [], settings(mode="single"),
                           [(db, "crustal")])
    recs = out["regimes"]["crustal"]["records"]
    assert recs[0]["component"] == "H2" and recs[0]["sf"] == pytest.approx(0.8)
    ids = [r["id"].rsplit(":", 1)[0] for r in recs if r["selected"]]
    assert len(ids) == len(set(ids))  # never both components of a record


def test_criteria_filter_and_funnel(db):
    target = db.pairs[0].spectra["geomean"]
    crit = [Criterion("mw", True, 6.0, 5.9, 6.6), Criterion("vs30", True, None, None, 400)]
    out = select_and_scale(DEFAULT_PERIODS, target, crit, settings(n_required={"crustal": 8}),
                           [(db, "crustal")])
    reg = out["regimes"]["crustal"]
    for r in reg["records"]:
        assert 5.9 <= r["mw"] <= 6.6 and r["vs30"] <= 400
    assert reg["funnel"]["candidates"] == 8
    assert reg["funnel"]["crit_mw"] + reg["funnel"]["crit_vs30"] + reg["n_passing"] == 8
    assert out["warnings"]  # fewer than 8 satisfy the criteria


def test_max_per_event(db):
    target = db.pairs[0].spectra["geomean"]
    out = select_and_scale(DEFAULT_PERIODS, target, [],
                           settings(max_per_event=1, n_required={"crustal": 3}),
                           [(db, "crustal")])
    events = [r["event"] for r in out["regimes"]["crustal"]["records"] if r["selected"]]
    assert len(events) == len(set(events)) == 3


def test_period_range_outside_target(db):
    with pytest.raises(ValueError):
        select_and_scale([0.1, 1.0], [0.5, 0.2], [], settings(tmax=3.0), [(db, "crustal")])
