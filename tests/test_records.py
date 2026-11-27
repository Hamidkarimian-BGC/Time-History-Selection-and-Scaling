"""Reading time-series files in the PEER layouts, with unit conversion."""

import numpy as np
import pytest

from earthquake_record_selection.records import parse_record
from tests.conftest import make_at2


@pytest.mark.parametrize("layout", ["new", "old"])
def test_at2_round_trip(synthetic: tuple[np.ndarray, float], layout: str) -> None:
    """Values and time step written as .AT2 come back unchanged."""
    acc, dt = synthetic
    rec = parse_record(make_at2(acc, dt, layout), name="x")
    assert rec.npts == acc.size
    assert rec.dt_s == pytest.approx(dt)
    np.testing.assert_allclose(rec.acc_g, acc, rtol=1e-6, atol=1e-12)
    assert "units_assumed" not in rec.meta


@pytest.mark.parametrize(
    ("header", "factor"),
    [("ACCELERATION IN CM/S/S", 1 / 980.665), ("UNITS: GAL", 1 / 980.665), ("ACCEL (M/S^2)", 1 / 9.80665)],
)
def test_units_converted_to_g(header: str, factor: float) -> None:
    """cm/s², gal and m/s² are converted to g."""
    text = f"title\nevent\n{header}\nNPTS= 4, DT= 0.01\n1 -2 3 4\n"
    np.testing.assert_allclose(parse_record(text).acc_g, np.array([1, -2, 3, 4]) * factor)


def test_bare_count_line_and_two_column_file() -> None:
    """A bare 'npts dt' line and a (time, acceleration) table both give the right DT."""
    bare = parse_record("h1\nh2\nUNITS OF G\n   4   0.0200\n1 2 3 4\n")
    assert bare.dt_s == pytest.approx(0.02) and bare.acc_g.tolist() == [1, 2, 3, 4]
    two_col = parse_record("# time acc (g)\n0.00 0.0\n0.02 0.1\n0.04 -0.05\n0.06 0\n")
    assert two_col.dt_s == pytest.approx(0.02) and two_col.acc_g.tolist() == [0, 0.1, -0.05, 0]


def test_no_units_is_flagged() -> None:
    """A header that names no units is read as g and flagged."""
    assert parse_record("x\ny\nz\nNPTS= 3, DT= 0.01\n1 2 3\n").meta["units_assumed"] == "g"


@pytest.mark.parametrize(
    "text",
    [
        "not\na\nrecord\nfile",
        "a\nb\nUNITS OF G\nNPTS= 10, DT= 0.01\n1 2 3\n4 5 6\n",  # fewer values than NPTS
        "a\nb\nUNITS OF G\nNPTS= 3, DT= 0.01\n1 nan 3\n4 5 6\n",  # NaN in the data
    ],
)
def test_bad_files_raise(text: str) -> None:
    """Unreadable or incomplete files raise instead of giving numbers."""
    with pytest.raises(ValueError):
        parse_record(text)
