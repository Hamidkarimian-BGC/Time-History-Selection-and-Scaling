"""NGA-West2- and NGA-Sub-style imports: flatfile-first records, regimes, usable frequency, units."""

from pathlib import Path

import numpy as np
import openpyxl
import pytest

from earthquake_record_selection.constants import SPECTRUM_PERIODS_S
from earthquake_record_selection.database import (
    BuildOptions,
    Database,
    DatabaseSpec,
    Registry,
    SourceFolders,
    build_database,
    import_folder,
)
from earthquake_record_selection.importer import main as importer_main
from earthquake_record_selection.metadata import parse_flatfile, read_rows, read_rows_path
from earthquake_record_selection.records import Record
from earthquake_record_selection.selection import Criterion, ScalingSettings, TargetSpectrum, select_and_scale
from earthquake_record_selection.spectra import pair_spectra
from tests.conftest import make_at2
from tests.synth import synthetic_motion

PERIODS = [0.01, 0.02, 0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1.0, 2.0, 3.0, 5.0, 10.0]


def _rotd50(h1: np.ndarray, h2: np.ndarray, dt: float) -> np.ndarray:
    return pair_spectra(Record("a", dt, h1), Record("b", dt, h2), np.array(PERIODS))["rotd50"]


def ngaw2_files(folder: Path, n: int = 6, with_ts: tuple[int, ...] = (0, 1, 2)) -> tuple[Path, Path, dict]:
    """An NGA-West2-like Excel flatfile and PEER-named .AT2 files for some records.

    Record i: RSN 10+i, PGV 20+i cm/s in the flatfile, PGA -999 (missing). RSN 15 has LUF 1 Hz.

    Returns:
        (flatfile path, records folder, {rsn: RotD50 at PERIODS}).
    """
    rec_dir = folder / "records"
    rec_dir.mkdir()
    header = ["Record Sequence Number", "EQID", "Earthquake Name", "YEAR", "Station Name", "Earthquake Magnitude",
              "Mechanism Based on Rake Angle", "Joyner-Boore Dist. (km)", "ClstD (km)",
              "Vs30 (m/s) selected for analysis", "Lowest Usable Freq - Ave. Component (Hz)", "PGA (g)",
              "PGV (cm/sec)", *[f"T{t:.3f}S" for t in PERIODS]]  # fmt: skip
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(header)
    truth = {}
    for i in range(n):
        rsn = 10 + i
        h1 = synthetic_motion(3 * i, 0.01, freq_hz=0.8 + 0.3 * i, pga_g=0.2 + 0.03 * i)
        h2 = synthetic_motion(3 * i + 1, 0.01, freq_hz=0.9 + 0.3 * i, pga_g=0.18 + 0.03 * i)
        truth[rsn] = _rotd50(h1, h2, 0.01)
        luf = 1.0 if i == 5 else 0.1
        ws.append([rsn, i // 2, f"Quake {i // 2}", 1990 + i, f"STN-{i}", 6.0 + 0.2 * i, 1, 10.0 + 5 * i,
                   12.0 + 5 * i, 300 + 50 * i, luf, -999, 20.0 + i, *[float(v) for v in truth[rsn]]])  # fmt: skip
        if i in with_ts:
            stem = f"RSN{rsn}_QUAKE.{i}_STN-{i}"
            (rec_dir / f"{stem}000.AT2").write_text(make_at2(h1, 0.01))
            (rec_dir / f"{stem}090.AT2").write_text(make_at2(h2, 0.01))
            (rec_dir / f"{stem}-UP.AT2").write_text(make_at2(0.5 * h1, 0.01))
    path = folder / "NGA_West2_flatfile.xlsx"
    wb.save(path)
    return path, rec_dir, truth


def ngasub_files(folder: Path) -> tuple[Path, Path]:
    """An NGA-Sub-like CSV with numeric tectonic flags (0, 0, 1, 1, 2, 5) and records in cm/s².

    Returns:
        (flatfile path, records folder).
    """
    rec_dir = folder / "sub"
    rec_dir.mkdir()
    rows = ["NGAsubRSN,Earthquake_Name,Earthquake_Magnitude,Station_Name,Rrup,Vs30_Selected,Intra_Inter_Flag,"
            + ",".join(f"T{t:.3f}" for t in PERIODS)]  # fmt: skip
    for i, flag in enumerate([0, 0, 1, 1, 2, 5]):
        rsn = 4000000 + i
        h1 = synthetic_motion(50 + i, 0.02, freq_hz=0.5, pga_g=0.15)
        h2 = synthetic_motion(80 + i, 0.02, freq_hz=0.55, pga_g=0.12)
        sa = _rotd50(h1, h2, 0.02)
        rows.append(f"{rsn},Sub EQ {i},{7.5 + 0.2 * i},S{i},{60 + 20 * i},{400 + 10 * i},{flag},"
                    + ",".join(f"{v:.6g}" for v in sa))  # fmt: skip
        for comp, a in (("HN1", h1), ("HN2", h2)):
            text = make_at2(a * 980.665, 0.02).replace("UNITS OF G", "UNITS OF CM/S/S")
            (rec_dir / f"NGAsub_RSN{rsn}_{comp}.AT2").write_text(text)
    path = folder / "ngasub_flatfile.csv"
    path.write_text("\n".join(rows) + "\n")
    return path, rec_dir


def _w2(folder: Path, with_ts: tuple[int, ...]) -> tuple[Database, dict]:
    path, rec_dir, truth = ngaw2_files(folder, with_ts=with_ts)
    return import_folder(DatabaseSpec("W2", "crustal"), SourceFolders(str(rec_dir), str(path))), truth


def settings(**overrides: object) -> ScalingSettings:
    """RotD50 matching over 0.2-2 s, six crustal records, wide SF limits."""
    base = {"tmin_s": 0.2, "tmax_s": 2.0, "measure": "rotd50", "sf_min": 0.05, "sf_max": 20, "max_per_event": None,
            "n_required": {"crustal": 6}}  # fmt: skip
    base.update(overrides)
    return ScalingSettings(**base)


def test_ngaw2_excel_flatfile_columns(tmp_path: Path) -> None:
    """NGA-West2 column names are recognised; -999 is read as missing."""
    path, _, _ = ngaw2_files(tmp_path)
    ff = parse_flatfile(read_rows_path(path))
    assert set(ff.mapping) >= {
        "rsn",
        "event",
        "year",
        "station",
        "mw",
        "mechanism",
        "rrup",
        "rjb",
        "vs30",
        "luf",
        "pga",
        "pgv",
        "psa",
    }
    assert ff.mapping["rrup"] == "ClstD (km)"
    np.testing.assert_allclose(ff.periods, PERIODS)
    assert ff.records[0]["rsn"] == 10 and ff.records[0]["vs30"] == 300 and "pga" not in ff.records[0]


def test_flatfile_first_with_partial_time_series(tmp_path: Path) -> None:
    """Every flatfile row is a record; time series attach where present; flatfile spectra are interpolated exactly."""
    db, truth = _w2(tmp_path, (0, 1, 2))
    assert len(db.records) == 6 and sum(r.has_time_series for r in db.records) == 3
    with_ts = next(r for r in db.records if r.meta["rsn"] == 10)
    assert with_ts.h1.endswith("000") and with_ts.h2.endswith("090")
    assert set(with_ts.spectra) == {"h1", "h2", "geomean", "rotd50", "rotd100"}
    flat = next(r for r in db.records if r.meta["rsn"] == 13)
    assert not flat.has_time_series and set(flat.spectra) == {"rotd50"}
    expect = np.exp(np.interp(np.log(SPECTRUM_PERIODS_S), np.log(PERIODS), np.log(truth[13])))
    np.testing.assert_allclose(flat.spectra["rotd50"], expect, rtol=1e-6)


def test_selection_on_flatfile_records_and_luf(tmp_path: Path) -> None:
    """Flatfile-only records can be selected on RotD50; LUF and missing spectra are screened and counted."""
    db, truth = _w2(tmp_path, (0,))
    target = TargetSpectrum(PERIODS, 2.0 * truth[13])
    reg = select_and_scale(target, [], settings(), [db])["regimes"]["crustal"]
    assert reg["records"][0]["rsn"] == 13 and reg["records"][0]["sf"] == pytest.approx(2.0, rel=5e-3)
    assert reg["records"][0]["has_time_series"] is False
    assert reg["funnel"]["luf"] == 1 and all(r["rsn"] != 15 for r in reg["records"])  # 1/LUF = 1 s < Tmax 2 s
    out = select_and_scale(target, [], settings(measure="geomean"), [db])
    assert [r["rsn"] for r in out["regimes"]["crustal"]["records"]] == [10]
    assert out["regimes"]["crustal"]["funnel"]["no_spectrum"] == 5
    assert any("RotD50" in w for w in out["warnings"])
    out = select_and_scale(target, [Criterion("pgv", True, None, 0, 45.0)], settings(), [db])
    recs = out["regimes"]["crustal"]["records"]
    assert recs and all(r["im_scaled"]["pgv"] <= 45.0 for r in recs)
    for r in recs:
        if not r["has_time_series"]:  # flatfile PGV (20 + i cm/s) scaled by SF
            assert r["im_scaled"]["pgv"] == pytest.approx(r["sf"] * (20.0 + r["rsn"] - 10))


def test_ngasub_regime_codes_units_and_rsn(tmp_path: Path) -> None:
    """Numeric tectonic codes map to regimes; unmapped codes use the default; cm/s² becomes g."""
    path, rec_dir = ngasub_files(tmp_path)
    ff = parse_flatfile(read_rows_path(path))
    assert ff.regime_counts == {"0": 2, "1": 2, "2": 1, "5": 1} and ff.warnings
    spec = DatabaseSpec("NGA-Sub", "interface", {"0": "interface", "1": "intraslab", "2": "crustal"})
    db = import_folder(spec, SourceFolders(str(rec_dir), str(path)))
    summary = db.summary()
    assert summary["n_records"] == 6 and summary["n_with_time_series"] == 6
    assert summary["n_by_regime"] == {"interface": 3, "intraslab": 2, "crustal": 1}
    rec = db.records[0]
    assert rec.meta["rsn"] == 4000000 and "units_assumed" not in rec.meta
    assert rec.im["h1"]["pga"] == pytest.approx(0.15, rel=1e-6)
    target = TargetSpectrum(SPECTRUM_PERIODS_S, 1.5 * np.asarray(rec.spectra["rotd50"], dtype=float))
    out = select_and_scale(
        target, [], settings(n_required={"interface": 2, "intraslab": 2}, tmin_s=0.1, tmax_s=3.0), [db]
    )
    assert out["regimes"]["interface"]["records"][0]["rsn"] == 4000000
    assert {r["regime"] for r in out["regimes"]["intraslab"]["records"]} == {"intraslab"}


def test_importer_cli_and_registry_reload(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """--inspect reports the tectonic column; an import reloads from disk; deleting leaves sources alone."""
    path, rec_dir = ngasub_files(tmp_path)
    data = tmp_path / "data"
    assert importer_main(["--name", "NGA-Sub", "--regime", "interface", "--flatfile", str(path), "--inspect"]) == 0
    assert "regime_raw <- Intra_Inter_Flag" in capsys.readouterr().out
    args = ["--name", "NGA-Sub", "--regime", "interface", "--flatfile", str(path), "--records", str(rec_dir),
            "--regime-map", "0=interface", "1=intraslab", "2=crustal",
            "--data-dir", str(data), "--workers", "1"]  # fmt: skip
    assert importer_main(args) == 0
    reg = Registry(data)
    (db,) = reg.dbs.values()
    assert db.summary()["n_by_regime"]["intraslab"] == 2
    assert db.source["records_dir"] == str(rec_dir.resolve())
    reg.remove(db.id)
    assert any(rec_dir.iterdir()) and path.exists()


def test_parallel_processing_matches_serial(tmp_path: Path) -> None:
    """Processing in worker processes gives the same spectra as in one process."""
    path, rec_dir, _ = ngaw2_files(tmp_path, n=6, with_ts=tuple(range(6)))
    files = {p.name: p for p in rec_dir.iterdir()}
    flatfile = parse_flatfile(read_rows(path.read_bytes(), path.name))
    a = build_database(DatabaseSpec("a", "crustal"), files, flatfile)
    b = build_database(DatabaseSpec("b", "crustal"), files, flatfile, BuildOptions(workers=2))
    for ra, rb in zip(a.records, b.records, strict=True):
        np.testing.assert_allclose(ra.spectra["rotd100"], rb.spectra["rotd100"])
