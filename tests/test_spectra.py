import numpy as np
import pytest
from scipy import signal

from thss import response_spectrum


@pytest.mark.parametrize("zeta", [0.0, 0.02, 0.05, 0.2])
def test_step_load_closed_form(zeta):
    """Suddenly applied constant ground acceleration a0: peak relative
    displacement = (1 + exp(-zeta*pi/sqrt(1-zeta^2))) * a0 / w^2."""
    a0, dt, T = 1.0, 0.001, 0.5
    acc = np.full(int(5 * T / dt), a0)
    acc[0] = 0.0  # ramp over first step ~ step load for dt << T
    sd = response_spectrum(acc, dt, np.array([T]), zeta)["sd"][0]
    w = 2 * np.pi / T
    expected = (1 + np.exp(-zeta * np.pi / np.sqrt(1 - zeta**2))) * a0 / w**2
    assert sd == pytest.approx(expected, rel=2e-3)


def test_matches_scipy_lsim(synthetic):
    acc, dt = synthetic
    periods = np.array([0.1, 0.5, 1.0, 3.0])
    out = response_spectrum(acc, dt, periods, 0.05)
    t = np.arange(acc.size) * dt
    for T, sd in zip(periods, out["sd"]):
        w = 2 * np.pi / T
        sys = signal.lti([-1.0], [1.0, 2 * 0.05 * w, w**2])
        _, u, _ = signal.lsim(sys, acc, t)  # lsim uses linear interpolation (FOH-like)
        assert sd == pytest.approx(np.abs(u).max(), rel=1e-3)


def test_short_period_psa_tends_to_pga(synthetic):
    acc, dt = synthetic
    psa = response_spectrum(acc, dt, np.array([0.005]), 0.05)["psa"][0]
    assert psa == pytest.approx(np.abs(acc).max(), rel=0.02)
