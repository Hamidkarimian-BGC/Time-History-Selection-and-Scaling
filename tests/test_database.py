import numpy as np
import pytest

from thss.database import Registry, build_database
from thss.metadata import parse_metadata
from tests.synth import synthetic_database


def test_parse_peer_search_results():
    _, meta = synthetic_database(3)
    rows = parse_metadata(meta)
    assert len(rows) == 3  # stops at blank line before the next table
    assert rows[0]["rsn"] == 100 and rows[0]["mw"] == pytest.approx(5.5)
    assert rows[1]["rrup"] == pytest.approx(20.0) and rows[1]["vs30"] == 290
    assert rows[2]["h1file"].endswith("000.AT2")


@pytest.mark.parametrize("with_meta", [True, False])
def test_build_database_pairs_components(with_meta):
    files, meta = synthetic_database(4)
    db = build_database("test", "crustal", files, meta if with_meta else None)
    assert len(db.pairs) == 4 and not db.warnings
    p = db.pairs[0]
    assert p.h1.endswith("000") and p.h2.endswith("090")
    assert set(p.spectra) == {"h1", "h2", "geomean", "rotd50", "rotd100"}
    assert p.meta["rsn"] == 100
    assert ("mw" in p.meta) == with_meta


def test_unpaired_component_warns():
    files, _ = synthetic_database(1)
    files.pop(next(k for k in files if k.endswith("090.AT2")))
    db = build_database("t", "crustal", files)
    assert len(db.pairs) == 1 and db.pairs[0].h2 is None and db.warnings


def test_registry_persists(tmp_path):
    files, meta = synthetic_database(2)
    reg = Registry(tmp_path)
    db = reg.add("A", "interface", files, meta)
    reg.update(db.id, regime="intraslab")
    again = Registry(tmp_path)
    assert again.dbs[db.id].regime == "intraslab"
    np.testing.assert_allclose(again.dbs[db.id].pairs[0].spectra["geomean"],
                               db.pairs[0].spectra["geomean"])
    again.remove(db.id)
    assert not (tmp_path / db.id).exists()
