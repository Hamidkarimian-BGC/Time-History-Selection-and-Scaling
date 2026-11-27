"""NGA-West2- and NGA-Sub-style imports (flatfile-first, regimes, LUF, units)."""

import numpy as np
import openpyxl
import pytest

from thss.database import Registry, build_database, import_folder
from thss.importer import main as importer_main
from thss.metadata import parse_flatfile, read_rows_path
from thss.selection import Criterion, ScalingSettings, select_and_scale
from thss.spectra import DEFAULT_PERIODS, pair_spectra
from tests.conftest import make_at2
from tests.synth import synthetic_motion

PERIODS = [0.01, 0.02, 0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1.0, 2.0, 3.0, 5.0, 10.0]


def _ngaw2(tmp_path, n=6, with_ts=(0, 1, 2)):
    """NGA-West2-like Excel flatfile + PEER-named AT2 files for some RSNs."""
    rec_dir = tmp_path / "records"
    rec_dir.mkdir()
    header = ["Record Sequence Number", "EQID", "Earthquake Name", "YEAR", "Station Name",
              "Earthquake Magnitude", "Mechanism Based on Rake Angle", "Joyner-Boore Dist. (km)",
              "ClstD (km)", "Vs30 (m/s) selected for analysis",
              "Lowest Usable Freq - Ave. Component (Hz)", "PGA (g)", "PGV (cm/sec)"]
    header += [f"T{t:.3f}S" for t in PERIODS]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(header)
    truth = {}
    for i in range(n):
        rsn = 10 + i
        h1 = synthetic_motion(3 * i, 0.01, f0=0.8 + 0.3 * i, pga=0.2 + 0.03 * i)
        h2 = synthetic_motion(3 * i + 1, 0.01, f0=0.9 + 0.3 * i, pga=0.18 + 0.03 * i)
        sp = pair_spectra(h1, h2, 0.01, np.array(PERIODS))
        truth[rsn] = sp
        luf = 0.1 if i != 5 else 1.0   # record 15 only usable to 1 s
        ws.append([rsn, i // 2, f"Quake {i // 2}", 1990 + i, f"STN-{i}", 6.0 + 0.2 * i, 1,
                   10.0 + 5 * i, 12.0 + 5 * i, 300 + 50 * i, luf, -999, 20.0 + i]
                  + [float(v) for v in sp["rotd50"]])
        if i in with_ts:
            stem = f"RSN{rsn}_QUAKE.{i}_STN-{i}"
            (rec_dir / f"{stem}000.AT2").write_text(make_at2(h1, 0.01))
            (rec_dir / f"{stem}090.AT2").write_text(make_at2(h2, 0.01))
            (rec_dir / f"{stem}-UP.AT2").write_text(make_at2(0.5 * h1, 0.01))
    path = tmp_path / "NGA_West2_flatfile.xlsx"
    wb.save(path)
    return path, rec_dir, truth


def _ngasub(tmp_path):
    """NGA-Sub-like CSV flatfile with numeric tectonic flags; records in cm/s/s."""
    rec_dir = tmp_path / "sub"
    rec_dir.mkdir()
    rows = ["NGAsubRSN,Earthquake_Name,Earthquake_Magnitude,Station_Name,Rrup,Vs30_Selected,"
            "Intra_Inter_Flag," + ",".join(f"T{t:.3f}" for t in PERIODS)]
    for i, flag in enumerate([0, 0, 1, 1, 2, 5]):
        rsn = 4000000 + i
        h1 = synthetic_motion(50 + i, 0.02, dur=40, f0=0.5, pga=0.15)
        h2 = synthetic_motion(80 + i, 0.02, dur=40, f0=0.55, pga=0.12)
        sp = pair_spectra(h1, h2, 0.02, np.array(PERIODS))
        rows.append(f"{rsn},Sub EQ {i},{7.5 + 0.2 * i},S{i},{60 + 20 * i},{400 + 10 * i},{flag},"
                    + ",".join(f"{v:.6g}" for v in sp["rotd50"]))
        for comp, a in (("HN1", h1), ("HN2", h2)):
            txt = make_at2(a * 980.665, 0.02).replace("UNITS OF G", "UNITS OF CM/S/S")
            (rec_dir / f"NGAsub_RSN{rsn}_{comp}.AT2").write_text(txt)
    path = tmp_path / "ngasub_flatfile.csv"
    path.write_text("\n".join(rows) + "\n")
    return path, rec_dir


def test_ngaw2_excel_flatfile_columns(tmp_path):
    path, _, _ = _ngaw2(tmp_path)
    ff = parse_flatfile(read_rows_path(path))
    assert set(ff.mapping) >= {"rsn", "event", "year", "station", "mw", "mechanism", "rrup",
                               "rjb", "vs30", "luf", "pga", "pgv", "psa"}
    assert ff.mapping["rrup"] == "ClstD (km)"
    np.testing.assert_allclose(ff.periods, PERIODS)
    r = ff.records[0]
    assert r["rsn"] == 10 and r["vs30"] == 300 and "pga" not in r  # -999 -> missing


def test_ngaw2_flatfile_first_with_partial_time_series(tmp_path):
    path, rec_dir, truth = _ngaw2(tmp_path, with_ts=(0, 1, 2))
    db = import_folder("NGA-West2", "crustal", str(rec_dir), str(path))
    assert len(db.pairs) == 6
    assert sum(p.has_ts for p in db.pairs) == 3
    p_ts = next(p for p in db.pairs if p.meta["rsn"] == 10)
    assert p_ts.h1.endswith("000") and p_ts.h2.endswith("090")   # vertical ignored
    assert set(p_ts.spectra) == {"h1", "h2", "geomean", "rotd50", "rotd100"}
    p_ff = next(p for p in db.pairs if p.meta["rsn"] == 13)
    assert not p_ff.has_ts and set(p_ff.spectra) == {"rotd50"}
    # flatfile spectrum reproduced at the flatfile periods
    expect = np.exp(np.interp(np.log(DEFAULT_PERIODS), np.log(PERIODS), np.log(truth[13]["rotd50"])))
    np.testing.assert_allclose(p_ff.spectra["rotd50"], expect, rtol=1e-6)


def _settings(**kw):
    base = dict(tmin=0.2, tmax=2.0, mode="mean", measure="rotd50", sf_min=0.05, sf_max=20,
                max_per_event=None, n_required={"crustal": 6})
    base.update(kw)
    return ScalingSettings(**base)


def test_selection_on_flatfile_records_and_luf(tmp_path):
    path, rec_dir, truth = _ngaw2(tmp_path, with_ts=(0,))
    db = import_folder("W2", "crustal", str(rec_dir), str(path))
    target = 2.0 * truth[13]["rotd50"]
    out = select_and_scale(PERIODS, target, [], _settings(), [(db, "crustal")])
    reg = out["regimes"]["crustal"]
    assert reg["records"][0]["rsn"] == 13 and reg["records"][0]["sf"] == pytest.approx(2.0, rel=5e-3)
    assert reg["records"][0]["has_ts"] is False
    assert reg["funnel"]["luf"] == 1            # RSN 15: 1/LUF = 1 s < Tmax = 2 s
    assert all(r["rsn"] != 15 for r in reg["records"])
    # geometric mean needs time series: only RSN 10 qualifies
    out = select_and_scale(PERIODS, target, [], _settings(measure="geomean"), [(db, "crustal")])
    reg = out["regimes"]["crustal"]
    assert [r["rsn"] for r in reg["records"]] == [10] and reg["funnel"]["no_spectrum"] == 5
    # flatfile PGV used as a criterion when there is no time series
    crit = [Criterion("pgv", True, None, 0, 45.0)]
    out = select_and_scale(PERIODS, target, crit, _settings(), [(db, "crustal")])
    recs = out["regimes"]["crustal"]["records"]
    assert recs and all(r["im_scaled"]["pgv"] <= 45.0 for r in recs)
    for r in recs:
        if not r["has_ts"]:  # flatfile PGV (20 + i) scaled by SF
            assert r["im_scaled"]["pgv"] == pytest.approx(r["sf"] * (20.0 + r["rsn"] - 10))
    assert out["regimes"]["crustal"]["funnel"]["crit_pgv"] > 0


def test_ngasub_regime_codes_units_and_rsn(tmp_path):
    path, rec_dir = _ngasub(tmp_path)
    ff = parse_flatfile(read_rows_path(path))
    assert ff.regime_counts == {"0": 2, "1": 2, "2": 1, "5": 1}
    assert ff.warnings  # numeric codes need a mapping
    db = import_folder("NGA-Sub", "interface", str(rec_dir), str(path),
                       regime_map={"0": "interface", "1": "intraslab", "2": "crustal"})
    s = db.summary()
    assert s["n_pairs"] == 6 and s["n_with_ts"] == 6
    assert s["n_by_regime"] == {"interface": 3, "intraslab": 2, "crustal": 1}  # code 5 -> default
    p = db.pairs[0]
    assert p.meta["rsn"] == 4000000 and "units" not in p.meta
    assert p.im["h1"]["pga"] == pytest.approx(0.15, rel=1e-6)   # cm/s/s converted to g
    target = 1.5 * np.asarray(p.spectra["rotd50"])
    out = select_and_scale(DEFAULT_PERIODS, target, [], _settings(
        n_required={"interface": 2, "intraslab": 2}, tmin=0.1, tmax=3.0), [(db, "interface")])
    assert out["regimes"]["interface"]["records"][0]["rsn"] == 4000000
    assert {r["regime"] for r in out["regimes"]["intraslab"]["records"]} == {"intraslab"}


def test_importer_cli_and_registry_reload(tmp_path, capsys):
    path, rec_dir = _ngasub(tmp_path)
    data = tmp_path / "data"
    assert importer_main(["--name", "NGA-Sub", "--regime", "interface", "--flatfile", str(path),
                          "--inspect"]) == 0
    out = capsys.readouterr().out
    assert "regime_raw <- Intra_Inter_Flag" in out and "0:" in out
    assert importer_main(["--name", "NGA-Sub", "--regime", "interface", "--flatfile", str(path),
                          "--records", str(rec_dir), "--regime-map", "0=interface", "1=intraslab",
                          "2=crustal", "--data-dir", str(data), "--workers", "1"]) == 0
    reg = Registry(data)
    (db,) = reg.dbs.values()
    assert db.summary()["n_by_regime"]["intraslab"] == 2
    assert db.source["records_dir"] == str(rec_dir.resolve())
    # deleting the database never touches the source files
    reg.remove(db.id)
    assert any(rec_dir.iterdir()) and path.exists()


def test_parallel_processing_matches_serial(tmp_path):
    path, rec_dir, _ = _ngaw2(tmp_path, n=6, with_ts=tuple(range(6)))
    files = {p.name: p for p in rec_dir.iterdir()}
    a = build_database("a", "crustal", files, path.read_bytes(), metadata_filename=path.name)
    b = import_folder("b", "crustal", str(rec_dir), str(path), workers=2)
    for pa, pb in zip(a.pairs, b.pairs):
        np.testing.assert_allclose(pa.spectra["rotd100"], pb.spectra["rotd100"])
