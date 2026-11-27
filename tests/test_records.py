import numpy as np
import pytest

from thss import parse_at2
from tests.conftest import make_at2


@pytest.mark.parametrize("fmt", ["new", "old"])
def test_parse_at2_roundtrip(synthetic, fmt):
    acc, dt = synthetic
    rec = parse_at2(make_at2(acc, dt, fmt), name="x")
    assert rec.npts == acc.size
    assert rec.dt == pytest.approx(dt)
    np.testing.assert_allclose(rec.acc, acc, rtol=1e-6, atol=1e-12)
    assert rec.pga == pytest.approx(np.abs(acc).max(), rel=1e-6)


def test_parse_at2_rejects_garbage():
    with pytest.raises(ValueError):
        parse_at2("not\na\nrecord\nfile\n1 2 3")
