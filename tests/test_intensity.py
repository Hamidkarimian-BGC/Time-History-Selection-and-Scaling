import numpy as np
import pytest

from thss.intensity import G, intensity_measures, significant_duration


def test_constant_acceleration_closed_form():
    dt, a0, T = 0.001, 0.2, 4.0
    acc = np.full(int(T / dt) + 1, a0)
    im = intensity_measures(acc, dt)
    assert im["pga"] == pytest.approx(a0)
    assert im["pgv"] == pytest.approx(a0 * G * 100 * T, rel=1e-6)
    assert im["pgd"] == pytest.approx(0.5 * a0 * G * 100 * T**2, rel=1e-6)
    assert im["ia"] == pytest.approx(np.pi * G / 2 * a0**2 * T, rel=1e-6)
    assert im["cav"] == pytest.approx(a0 * T, rel=1e-6)
    # Husid curve is linear -> D5-95 = 0.9 T, D5-75 = 0.7 T
    assert im["d595"] == pytest.approx(0.9 * T, rel=1e-3)
    assert im["d575"] == pytest.approx(0.7 * T, rel=1e-3)


def test_duration_ignores_zero_padding():
    dt = 0.01
    burst = np.sin(np.arange(0, 5, dt) * 10)
    padded = np.concatenate([np.zeros(500), burst, np.zeros(500)])
    assert significant_duration(padded, dt) == pytest.approx(significant_duration(burst, dt), abs=dt)
