"""Scalar ground-motion intensity measures of a single component (acc in g)."""

from __future__ import annotations

import numpy as np
from scipy.integrate import cumulative_trapezoid

G = 9.80665  # m/s^2


def _cum(x, dt):
    return cumulative_trapezoid(x, dx=dt, initial=0.0)


def husid(acc, dt) -> np.ndarray:
    """Normalised cumulative Arias intensity (0..1)."""
    h = _cum(np.asarray(acc) ** 2, dt)
    return h / h[-1] if h[-1] > 0 else h


def significant_duration(acc, dt, lo=0.05, hi=0.95) -> float:
    h = husid(acc, dt)
    t = np.arange(h.size) * dt
    return float(np.interp(hi, h, t) - np.interp(lo, h, t))


def intensity_measures(acc, dt) -> dict[str, float]:
    """PGA [g], PGV [cm/s], PGD [cm], Ia [m/s], D5-75 and D5-95 [s], CAV [g.s]."""
    acc = np.asarray(acc, dtype=float)
    vel = _cum(acc * G * 100.0, dt)  # cm/s
    disp = _cum(vel, dt)              # cm
    return {
        "pga": float(np.abs(acc).max()),
        "pgv": float(np.abs(vel).max()),
        "pgd": float(np.abs(disp).max()),
        "ia": float(np.pi * G / 2.0 * _cum(acc**2, dt)[-1]),
        "d575": significant_duration(acc, dt, 0.05, 0.75),
        "d595": significant_duration(acc, dt, 0.05, 0.95),
        "cav": float(_cum(np.abs(acc), dt)[-1]),
    }
