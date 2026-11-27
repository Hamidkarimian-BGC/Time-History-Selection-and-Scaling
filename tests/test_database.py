"""Building databases from uploaded files and keeping them on disk."""

from pathlib import Path

import numpy as np
import pytest

from earthquake_record_selection.database import DatabaseSpec, Registry, Upload, build_database, file_stem
from earthquake_record_selection.metadata import parse_flatfile, read_rows
from tests.synth import synthetic_database


def test_parse_peer_search_results() -> None:
    """The PEER search-results table is found below its preamble and ends at the blank line."""
    _, meta = synthetic_database(3)
    rows = parse_flatfile(read_rows(meta)).records
    assert len(rows) == 3
    assert rows[0]["rsn"] == 100 and rows[0]["mw"] == pytest.approx(5.5)
    assert rows[1]["rrup"] == pytest.approx(20.0) and rows[1]["vs30"] == 290
    assert rows[2]["h1file"].endswith("000.AT2")


@pytest.mark.parametrize("with_meta", [True, False])
def test_build_database_pairs_components(with_meta: bool) -> None:
    """Horizontal files pair up by RSN, verticals are ignored, metadata attaches by RSN."""
    files, meta = synthetic_database(4)
    flatfile = parse_flatfile(read_rows(meta)) if with_meta else None
    db = build_database(DatabaseSpec("test", "crustal"), files, flatfile)
    assert len(db.records) == 4 and not db.warnings
    rec = db.records[0]
    assert rec.h1.endswith("000") and rec.h2.endswith("090") and rec.has_time_series
    assert set(rec.spectra) == {"h1", "h2", "geomean", "rotd50", "rotd100"}
    assert rec.meta["rsn"] == 100
    assert ("mw" in rec.meta) == with_meta


def test_unpaired_component_warns() -> None:
    """A record with one horizontal file is kept as a single component, with a warning."""
    files, _ = synthetic_database(1)
    files.pop(next(k for k in files if k.endswith("090.AT2")))
    db = build_database(DatabaseSpec("t", "crustal"), files)
    assert len(db.records) == 1 and db.records[0].h2 is None and db.warnings


def test_unknown_regime_rejected() -> None:
    """Only crustal, interface and intraslab are accepted."""
    with pytest.raises(ValueError):
        DatabaseSpec("t", "volcanic")


def test_file_stem_keeps_dots_in_peer_names() -> None:
    """Only known extensions are removed; folders in either slash style are dropped."""
    assert file_stem("RSN6_IMPVALL.I_I-ELC180.AT2") == "RSN6_IMPVALL.I_I-ELC180"
    assert file_stem("IMPVALL\\I-ELC180") == "I-ELC180"
    assert file_stem("a/b/RSN1_X-UP.at2") == "RSN1_X-UP"


def test_registry_persists(tmp_path: Path) -> None:
    """A stored database reloads with the same spectra and its changed regime; deleting removes it."""
    files, meta = synthetic_database(2)
    reg = Registry(tmp_path)
    db = reg.add(DatabaseSpec("A", "interface"), Upload(files, meta.encode(), "search.csv"))
    reg.update(db.id, regime="intraslab")
    again = Registry(tmp_path)
    assert again.dbs[db.id].regime == "intraslab"
    np.testing.assert_allclose(again.dbs[db.id].records[0].spectra["geomean"], db.records[0].spectra["geomean"])
    again.remove(db.id)
    assert not (tmp_path / db.id).exists()
