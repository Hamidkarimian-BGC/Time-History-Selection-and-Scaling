"""Elastic response spectra of single-degree-of-freedom oscillators.

The SDOF response to piecewise-linear ground acceleration is solved exactly
(Nigam & Jennings, 1969).  The two-step recurrence is expressed as an
equivalent second-order IIR filter and evaluated with ``scipy.signal.lfilter``
which is ~100x faster than a Python time-stepping loop.
"""

from __future__ import annotations

import numpy as np
from scipy.signal import lfilter

DEFAULT_PERIODS = np.geomspace(0.01, 10.0, 200)


def default_periods() -> np.ndarray:
    return DEFAULT_PERIODS.copy()


def _nj_filters(T: np.ndarray, dt: float, z: float):
    """Return (b, a) IIR coefficients (rows per period) mapping ground
    acceleration to relative displacement."""
    w = 2.0 * np.pi / T
    wd = w * np.sqrt(1.0 - z**2)
    e = np.exp(-z * w * dt)
    s, c = np.sin(wd * dt), np.cos(wd * dt)
    zr = z / np.sqrt(1.0 - z**2)
    w2, w3 = w**2, w**3

    a11 = e * (zr * s + c)
    a12 = e * s / wd
    a21 = -w / np.sqrt(1.0 - z**2) * e * s
    a22 = e * (c - zr * s)

    k1 = (2 * z**2 - 1) / (w2 * dt)
    k2 = z / w
    k3 = 2 * z / (w3 * dt)
    b11 = e * ((k1 + k2) * s / wd + (k3 + 1 / w2) * c) - k3
    b12 = -e * (k1 * s / wd + k3 * c) - 1 / w2 + k3
    b21 = (e * ((k1 + k2) * (c - zr * s) - (k3 + 1 / w2) * (wd * s + z * w * c))
           + 1 / (w2 * dt))
    b22 = -e * (k1 * (c - zr * s) - k3 * (wd * s + z * w * c)) - 1 / (w2 * dt)

    # State x=[u, v]: x[k+1] = A x[k] + B0 p[k] + B1 p[k+1], u = [1 0] x, p = -ag
    # => U/P = (b12 + (b11 - a22 b12 + a12 b22) z^-1 + (a12 b21 - a22 b11) z^-2)
    #          / (1 - (a11 + a22) z^-1 + (a11 a22 - a12 a21) z^-2)
    num = np.stack([b12, b11 - a22 * b12 + a12 * b22, a12 * b21 - a22 * b11], axis=1)
    den = np.stack([np.ones_like(T), -(a11 + a22), a11 * a22 - a12 * a21], axis=1)
    return -num, den  # minus sign: p = -ag


def sdof_displacement(acc, dt, periods, damping=0.05) -> np.ndarray:
    """Relative displacement histories, shape (n_periods, npts + 1).

    A leading zero is prepended so the oscillator starts at rest.
    """
    acc = np.concatenate([[0.0], np.asarray(acc, dtype=float)])
    T = np.asarray(periods, dtype=float)
    if np.any(T <= 0):
        raise ValueError("Periods must be positive.")
    if not 0.0 <= damping < 1.0:
        raise ValueError("Damping ratio must be in [0, 1).")
    num, den = _nj_filters(T, dt, damping)
    return np.stack([lfilter(num[i], den[i], acc) for i in range(T.size)])


def response_spectrum(acc, dt, periods=None, damping=0.05) -> dict[str, np.ndarray]:
    """SD, PSV and PSA of one component. PSA has the units of ``acc``."""
    T = default_periods() if periods is None else np.asarray(periods, dtype=float)
    sd = np.abs(sdof_displacement(acc, dt, T, damping)).max(axis=1)
    w = 2.0 * np.pi / T
    return {"period": T, "sd": sd, "psv": w * sd, "psa": w**2 * sd}


def _pad_pair(acc1, acc2):
    n = max(len(acc1), len(acc2))
    a1 = np.zeros(n); a1[:len(acc1)] = acc1
    a2 = np.zeros(n); a2[:len(acc2)] = acc2
    return a1, a2


def pair_spectra(acc1, acc2, dt, periods=None, damping=0.05, angle_step=1.0) -> dict:
    """PSA of H1, H2, their geometric mean, RotD50 and RotD100
    (Boore, 2010) for a horizontal pair recorded at the same ``dt``."""
    T = default_periods() if periods is None else np.asarray(periods, dtype=float)
    a1, a2 = _pad_pair(acc1, acc2)
    u1 = sdof_displacement(a1, dt, T, damping)
    u2 = sdof_displacement(a2, dt, T, damping)
    w2 = (2.0 * np.pi / T) ** 2
    angles = np.deg2rad(np.arange(0.0, 180.0, angle_step))
    rot = _rotd_peaks(u1, u2, angles)
    sa1 = np.abs(u1).max(axis=1) * w2
    sa2 = np.abs(u2).max(axis=1) * w2
    return {
        "period": T,
        "h1": sa1,
        "h2": sa2,
        "geomean": np.sqrt(sa1 * sa2),
        "rotd50": np.median(rot, axis=0) * w2,
        "rotd100": rot.max(axis=0) * w2,
    }


def _rotd_peaks(u1: np.ndarray, u2: np.ndarray, angles: np.ndarray, chunk: int = 256):
    """Peak |u1 cos(a) + u2 sin(a)| over time for every angle and period.

    Exact, but prunes time steps: |projection| <= resultant r(t), so once the
    remaining (sorted) r(t) values fall below the smallest peak found so far
    they cannot change any angle's maximum.
    """
    cs = np.stack([np.cos(angles), np.sin(angles)], axis=1)  # (n_ang, 2)
    out = np.empty((angles.size, u1.shape[0]))
    for i in range(u1.shape[0]):
        r = np.hypot(u1[i], u2[i])
        order = np.argsort(r)[::-1]
        peak = np.zeros(angles.size)
        for k in range(0, order.size, chunk):
            idx = order[k:k + chunk]
            proj = np.abs(cs @ np.vstack([u1[i, idx], u2[i, idx]]))
            np.maximum(peak, proj.max(axis=1), out=peak)
            nxt = k + chunk
            if nxt >= order.size or r[order[nxt]] <= peak.min():
                break
        out[:, i] = peak
    return out
