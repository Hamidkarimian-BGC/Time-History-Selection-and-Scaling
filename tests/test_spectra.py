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


def test_rotd_identities(synthetic):
    from thss.spectra import pair_spectra
    acc, dt = synthetic
    T = np.array([0.2, 1.0])
    # identical components: RotD100 = sqrt(2) * Sa (at 45 deg)
    same = pair_spectra(acc, acc, dt, T)
    np.testing.assert_allclose(same["rotd100"], np.sqrt(2) * same["h1"], rtol=1e-4)
    # one component zero: RotD100 = Sa(h1)
    zero = pair_spectra(acc, 0 * acc, dt, T)
    np.testing.assert_allclose(zero["rotd100"], zero["h1"], rtol=1e-9)
    # general ordering
    other = np.roll(acc, 37) * 0.7
    p = pair_spectra(acc, other, dt, T)
    assert np.all(p["rotd50"] <= p["rotd100"] + 1e-12)
    assert np.all(p["rotd100"] >= np.maximum(p["h1"], p["h2"]) - 1e-12)


@pytest.mark.parametrize("polarised", [False, True])
def test_rotd_pruning_matches_brute_force(synthetic, polarised):
    from thss.spectra import pair_spectra, sdof_displacement
    acc, dt = synthetic
    other = 0.3 * acc if polarised else np.roll(acc, 53) * 0.8
    T = np.array([0.1, 0.5, 2.0])
    p = pair_spectra(acc, other, dt, T)
    u1, u2 = sdof_displacement(acc, dt, T), sdof_displacement(other, dt, T)
    th = np.deg2rad(np.arange(180.0))
    rot = np.array([np.abs(np.cos(x) * u1 + np.sin(x) * u2).max(1) for x in th])
    rot *= (2 * np.pi / T) ** 2
    np.testing.assert_allclose(p["rotd50"], np.median(rot, 0), rtol=1e-12)
    np.testing.assert_allclose(p["rotd100"], rot.max(0), rtol=1e-12)
