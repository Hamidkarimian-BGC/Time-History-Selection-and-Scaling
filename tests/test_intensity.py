"""Intensity measures checked against closed-form results."""

import numpy as np
import pytest

from earthquake_record_selection.intensity import intensity_measures, significant_duration

G = 9.80665


def test_constant_acceleration_closed_form() -> None:
    """Constant a0 for T seconds: PGV = a0·T, PGD = a0·T²/2, Ia = π/(2g)·(a0·g)²·T, CAV = a0·T, linear Husid."""
    dt, a0, duration = 0.001, 0.2, 4.0
    im = intensity_measures(np.full(int(duration / dt) + 1, a0), dt)
    assert im["pga"] == pytest.approx(a0)
    assert im["pgv"] == pytest.approx(a0 * G * 100 * duration, rel=1e-6)
    assert im["pgd"] == pytest.approx(0.5 * a0 * G * 100 * duration**2, rel=1e-6)
    assert im["ia"] == pytest.approx(np.pi / (2 * G) * (a0 * G) ** 2 * duration, rel=1e-6)
    assert im["cav"] == pytest.approx(a0 * duration, rel=1e-6)
    assert im["d595"] == pytest.approx(0.9 * duration, rel=1e-3)
    assert im["d575"] == pytest.approx(0.7 * duration, rel=1e-3)


def test_duration_ignores_zero_padding() -> None:
    """Silence before and after the shaking doesn't change the significant duration."""
    dt = 0.01
    burst = np.sin(np.arange(0, 5, dt) * 10)
    padded = np.concatenate([np.zeros(500), burst, np.zeros(500)])
    assert significant_duration(padded, dt, 0.05, 0.95) == pytest.approx(
        significant_duration(burst, dt, 0.05, 0.95), abs=dt
    )
