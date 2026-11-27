"""Response spectra checked against closed-form results, SciPy and brute force."""

import numpy as np
import pytest
from scipy import signal

from earthquake_record_selection.records import Record
from earthquake_record_selection.spectra import pair_spectra, response_spectrum, sdof_displacement


@pytest.mark.parametrize("zeta", [0.0, 0.02, 0.05, 0.2])
def test_step_load_closed_form(zeta: float) -> None:
    """Suddenly applied ground acceleration a0: peak displacement = (1 + exp(-ζπ/√(1-ζ²))) · a0 / ω²."""
    a0, dt, period = 1.0, 0.001, 0.5
    acc = np.full(int(5 * period / dt), a0)
    acc[0] = 0.0
    psa = response_spectrum(acc, dt, np.array([period]), zeta)[0]
    expected_sd = (1 + np.exp(-zeta * np.pi / np.sqrt(1 - zeta**2))) * a0 / (2 * np.pi / period) ** 2
    assert psa / (2 * np.pi / period) ** 2 == pytest.approx(expected_sd, rel=2e-3)


def test_matches_scipy_lsim(synthetic: tuple[np.ndarray, float]) -> None:
    """Peak displacement agrees with SciPy's linear-interpolation solver to 0.1 %."""
    acc, dt = synthetic
    periods = np.array([0.1, 0.5, 1.0, 3.0])
    sd = np.abs(sdof_displacement(acc, dt, periods, 0.05)).max(axis=1)
    t = np.arange(acc.size) * dt
    for period, value in zip(periods, sd, strict=True):
        w = 2 * np.pi / period
        _, u, _ = signal.lsim(signal.lti([-1.0], [1.0, 2 * 0.05 * w, w**2]), acc, t)
        assert value == pytest.approx(np.abs(u).max(), rel=1e-3)


def test_short_period_psa_equals_pga(synthetic: tuple[np.ndarray, float]) -> None:
    """A very stiff oscillator moves with the ground: PSA → PGA."""
    acc, dt = synthetic
    assert response_spectrum(acc, dt, np.array([0.005]), 0.05)[0] == pytest.approx(np.abs(acc).max(), rel=0.02)


def test_bad_inputs_raise(synthetic: tuple[np.ndarray, float]) -> None:
    """Non-positive periods and damping outside [0, 1) are rejected."""
    acc, dt = synthetic
    with pytest.raises(ValueError):
        response_spectrum(acc, dt, np.array([0.0]))
    with pytest.raises(ValueError):
        response_spectrum(acc, dt, np.array([1.0]), 1.0)


def _pair(acc1: np.ndarray, acc2: np.ndarray, dt: float) -> tuple[Record, Record]:
    return Record("h1", dt, acc1), Record("h2", dt, acc2)


def test_rotd_identities(synthetic: tuple[np.ndarray, float]) -> None:
    """Identical components: RotD100 = √2·Sa. One zero component: RotD100 = Sa of the other."""
    acc, dt = synthetic
    periods = np.array([0.2, 1.0])
    same = pair_spectra(*_pair(acc, acc, dt), periods)
    np.testing.assert_allclose(same["rotd100"], np.sqrt(2) * same["h1"], rtol=1e-4)
    zero = pair_spectra(*_pair(acc, 0 * acc, dt), periods)
    np.testing.assert_allclose(zero["rotd100"], zero["h1"], rtol=1e-9)
    p = pair_spectra(*_pair(acc, np.roll(acc, 37) * 0.7, dt), periods)
    assert np.all(p["rotd50"] <= p["rotd100"] + 1e-12)
    assert np.all(p["rotd100"] >= np.maximum(p["h1"], p["h2"]) - 1e-12)


@pytest.mark.parametrize("polarised", [False, True])
def test_rotd_matches_brute_force(synthetic: tuple[np.ndarray, float], polarised: bool) -> None:
    """The pruned RotD search equals evaluating every angle at every time step."""
    acc, dt = synthetic
    other = 0.3 * acc if polarised else np.roll(acc, 53) * 0.8
    periods = np.array([0.1, 0.5, 2.0])
    p = pair_spectra(*_pair(acc, other, dt), periods)
    u1, u2 = sdof_displacement(acc, dt, periods, 0.05), sdof_displacement(other, dt, periods, 0.05)
    angles = np.deg2rad(np.arange(180.0))
    rot = np.array([np.abs(np.cos(a) * u1 + np.sin(a) * u2).max(1) for a in angles]) * (2 * np.pi / periods) ** 2
    np.testing.assert_allclose(p["rotd50"], np.median(rot, 0), rtol=1e-12)
    np.testing.assert_allclose(p["rotd100"], rot.max(0), rtol=1e-12)


def test_pair_with_different_time_steps_raises(synthetic: tuple[np.ndarray, float]) -> None:
    """Components recorded at different time steps can't be combined."""
    acc, _ = synthetic
    with pytest.raises(ValueError):
        pair_spectra(Record("a", 0.01, acc), Record("b", 0.02, acc))
