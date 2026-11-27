"""Elastic response spectra of single-degree-of-freedom oscillators."""

from __future__ import annotations

import numpy as np


def default_periods(tmin: float = 0.01, tmax: float = 10.0, n: int = 200) -> np.ndarray:
    return np.geomspace(tmin, tmax, n)


def response_spectrum(
    acc: np.ndarray,
    dt: float,
    periods: np.ndarray | None = None,
    damping: float = 0.05,
) -> dict[str, np.ndarray]:
    """Compute SD, PSV and PSA using the exact piecewise-linear
    recurrence of Nigam & Jennings (1969), vectorised over periods.

    ``acc`` is ground acceleration in any units; PSA is returned in the
    same units, SD in units*s^2 and PSV in units*s.
    """
    acc = np.asarray(acc, dtype=float)
    T = default_periods() if periods is None else np.asarray(periods, dtype=float)
    if np.any(T <= 0):
        raise ValueError("Periods must be positive.")
    z = damping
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

    u = np.zeros_like(T)
    v = np.zeros_like(T)
    umax = np.zeros_like(T)
    # Relative displacement equation: u'' + 2 z w u' + w^2 u = -ag
    for i in range(acc.size - 1):
        p0, p1 = -acc[i], -acc[i + 1]
        u, v = (a11 * u + a12 * v + b11 * p0 + b12 * p1,
                a21 * u + a22 * v + b21 * p0 + b22 * p1)
        np.maximum(umax, np.abs(u), out=umax)

    return {"period": T, "sd": umax, "psv": w * umax, "psa": w2 * umax}
