"""Elastic response spectra of single-degree-of-freedom (SDOF) oscillators.

The SDOF response to piecewise-linear ground acceleration is solved exactly with the recurrence of
Nigam and Jennings (1969), "Calculation of response spectra from strong-motion earthquake records",
BSSA 59(2), eqs. 9-12. The two-step recurrence is evaluated as the equivalent second-order IIR filter
with ``scipy.signal.lfilter``.
"""

import numpy as np
from scipy.signal import lfilter

from earthquake_record_selection.constants import (
    DEFAULT_DAMPING_RATIO,
    ROTD_ANGLE_RANGE_DEG,
    ROTD_ANGLE_STEP_DEG,
    ROTD_CHUNK_SAMPLES,
    SPECTRUM_PERIODS_S,
)
from earthquake_record_selection.records import Record


def _filter_coefficients(period_s: np.ndarray, dt_s: float, damping: float) -> tuple[np.ndarray, np.ndarray]:
    """IIR coefficients (one row per period) mapping ground acceleration to relative displacement.

    Args:
        period_s: Oscillator periods (s).
        dt_s: Time step (s).
        damping: Damping ratio (fraction of critical).

    Returns:
        Numerator and denominator coefficients, each of shape (n_periods, 3).
    """
    z = damping
    w = 2.0 * np.pi / period_s
    wd = w * np.sqrt(1.0 - z**2)
    e = np.exp(-z * w * dt_s)
    s, c = np.sin(wd * dt_s), np.cos(wd * dt_s)
    zr = z / np.sqrt(1.0 - z**2)
    w2, w3 = w**2, w**3

    # Nigam and Jennings (1969), eq. 11: state transition matrix A
    a11 = e * (zr * s + c)
    a12 = e * s / wd
    a21 = -w / np.sqrt(1.0 - z**2) * e * s
    a22 = e * (c - zr * s)
    # eq. 12: load matrix B (columns: load at the start and at the end of the step)
    k1 = (2 * z**2 - 1) / (w2 * dt_s)
    k2 = z / w
    k3 = 2 * z / (w3 * dt_s)
    b11 = e * ((k1 + k2) * s / wd + (k3 + 1 / w2) * c) - k3
    b12 = -e * (k1 * s / wd + k3 * c) - 1 / w2 + k3
    b21 = e * ((k1 + k2) * (c - zr * s) - (k3 + 1 / w2) * (wd * s + z * w * c)) + 1 / (w2 * dt_s)
    b22 = -e * (k1 * (c - zr * s) - k3 * (wd * s + z * w * c)) - 1 / (w2 * dt_s)

    # State x = [u, v]: x[k+1] = A x[k] + B0 p[k] + B1 p[k+1], u = [1 0] x and load p = -ag, so
    # U/P = (b12 + (b11 - a22 b12 + a12 b22) z^-1 + (a12 b21 - a22 b11) z^-2)
    #       / (1 - (a11 + a22) z^-1 + (a11 a22 - a12 a21) z^-2)
    num = np.stack([b12, b11 - a22 * b12 + a12 * b22, a12 * b21 - a22 * b11], axis=1)
    den = np.stack([np.ones_like(period_s), -(a11 + a22), a11 * a22 - a12 * a21], axis=1)
    return -num, den  # minus sign: the load is minus the ground acceleration


def sdof_displacement(acc_g: np.ndarray, dt_s: float, period_s: np.ndarray, damping: float) -> np.ndarray:
    """Relative displacement histories of SDOF oscillators under a ground acceleration.

    A leading zero sample is added so every oscillator starts at rest.

    Args:
        acc_g: Ground acceleration (g).
        dt_s: Time step (s).
        period_s: Oscillator periods (s), all positive.
        damping: Damping ratio, 0 <= damping < 1.

    Returns:
        Displacement (g·s²; multiply by 9.80665 for metres), shape (n_periods, n_samples + 1).

    Raises:
        ValueError: If a period is not positive or the damping ratio is outside [0, 1).
    """
    period_s = np.asarray(period_s, dtype=float)
    if np.any(period_s <= 0):
        raise ValueError("Oscillator periods must be positive.")
    if not 0.0 <= damping < 1.0:
        raise ValueError("The damping ratio must be at least 0 and less than 1.")
    acc = np.concatenate([[0.0], np.asarray(acc_g, dtype=float)])
    num, den = _filter_coefficients(period_s, dt_s, damping)
    return np.stack([lfilter(num[i], den[i], acc) for i in range(period_s.size)])


def response_spectrum(
    acc_g: np.ndarray, dt_s: float, period_s: np.ndarray = SPECTRUM_PERIODS_S, damping: float = DEFAULT_DAMPING_RATIO
) -> np.ndarray:
    """Pseudo-spectral acceleration of one component.

    Args:
        acc_g: Ground acceleration (g).
        dt_s: Time step (s).
        period_s: Oscillator periods (s).
        damping: Damping ratio.

    Returns:
        PSA (g) at each period: peak |relative displacement| × (2π/T)².
    """
    sd = np.abs(sdof_displacement(acc_g, dt_s, period_s, damping)).max(axis=1)
    return sd * (2.0 * np.pi / np.asarray(period_s, dtype=float)) ** 2


def _rotd_peaks(u1: np.ndarray, u2: np.ndarray) -> np.ndarray:
    """Peak |u1 cos(a) + u2 sin(a)| over time, for every rotation angle a and every period.

    Exact, but skips time steps that cannot matter: |projection| <= r(t) = hypot(u1, u2), so once the
    remaining time steps (sorted by r) fall below the smallest peak found so far, no angle's peak can
    change.

    Args:
        u1: Displacement histories of component 1, shape (n_periods, n_samples).
        u2: Displacement histories of component 2, same shape.

    Returns:
        Peaks, shape (n_angles, n_periods).
    """
    angles = np.deg2rad(np.arange(0.0, ROTD_ANGLE_RANGE_DEG, ROTD_ANGLE_STEP_DEG))
    cos_sin = np.stack([np.cos(angles), np.sin(angles)], axis=1)
    out = np.empty((angles.size, u1.shape[0]))
    for i in range(u1.shape[0]):
        r = np.hypot(u1[i], u2[i])
        order = np.argsort(r)[::-1]
        peak = np.zeros(angles.size)
        for k in range(0, order.size, ROTD_CHUNK_SAMPLES):
            idx = order[k : k + ROTD_CHUNK_SAMPLES]
            np.maximum(peak, np.abs(cos_sin @ np.vstack([u1[i, idx], u2[i, idx]])).max(axis=1), out=peak)
            nxt = k + ROTD_CHUNK_SAMPLES
            if nxt >= order.size or r[order[nxt]] <= peak.min():
                break
        out[:, i] = peak
    return out


def pair_spectra(
    h1: Record, h2: Record, period_s: np.ndarray = SPECTRUM_PERIODS_S, damping: float = DEFAULT_DAMPING_RATIO
) -> dict[str, np.ndarray]:
    """PSA of a horizontal pair: each component, their geometric mean, RotD50 and RotD100.

    RotD50 and RotD100 are the median and maximum over rotation angles of the peak response of the
    rotated component (Boore, 2010, BSSA 100(4)). The shorter record is padded with zeros.

    Args:
        h1: First horizontal component.
        h2: Second horizontal component, with the same time step.
        period_s: Oscillator periods (s).
        damping: Damping ratio.

    Returns:
        PSA (g) for keys ``h1``, ``h2``, ``geomean``, ``rotd50`` and ``rotd100``.

    Raises:
        ValueError: If the two components have different time steps.
    """
    if not np.isclose(h1.dt_s, h2.dt_s):
        raise ValueError(f"{h1.name} and {h2.name} have different time steps.")
    n = max(h1.npts, h2.npts)
    a1, a2 = np.zeros(n), np.zeros(n)
    a1[: h1.npts], a2[: h2.npts] = h1.acc_g, h2.acc_g
    u1 = sdof_displacement(a1, h1.dt_s, period_s, damping)
    u2 = sdof_displacement(a2, h1.dt_s, period_s, damping)
    w2 = (2.0 * np.pi / np.asarray(period_s, dtype=float)) ** 2
    rot = _rotd_peaks(u1, u2)
    sa1, sa2 = np.abs(u1).max(axis=1) * w2, np.abs(u2).max(axis=1) * w2
    return {
        "h1": sa1,
        "h2": sa2,
        "geomean": np.sqrt(sa1 * sa2),
        "rotd50": np.median(rot, axis=0) * w2,
        "rotd100": rot.max(axis=0) * w2,
    }
