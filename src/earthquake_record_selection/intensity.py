"""Scalar ground-motion intensity measures of one acceleration component."""

import numpy as np
from scipy.integrate import cumulative_trapezoid

from earthquake_record_selection.constants import (
    CM_PER_S2_PER_G,
    HUSID_75,
    HUSID_95,
    HUSID_START,
    STANDARD_GRAVITY_M_PER_S2,
)


def _cumulative(x: np.ndarray, dt_s: float) -> np.ndarray:
    """Running trapezoidal integral, starting at 0."""
    return cumulative_trapezoid(x, dx=dt_s, initial=0.0)


def husid(acc_g: np.ndarray, dt_s: float) -> np.ndarray:
    """Normalised cumulative Arias intensity (Husid plot), from 0 to 1.

    Args:
        acc_g: Acceleration (g).
        dt_s: Time step (s).

    Returns:
        The running integral of acc² divided by its final value (all zeros for a zero record).
    """
    h = _cumulative(np.asarray(acc_g, dtype=float) ** 2, dt_s)
    return h / h[-1] if h[-1] > 0 else h


def significant_duration(acc_g: np.ndarray, dt_s: float, start: float, end: float) -> float:
    """Time between two fractions of the total Arias intensity (Trifunac and Brady, 1975).

    Args:
        acc_g: Acceleration (g).
        dt_s: Time step (s).
        start: Starting fraction, e.g. 0.05.
        end: Ending fraction, e.g. 0.95.

    Returns:
        The duration (s).
    """
    h = husid(acc_g, dt_s)
    t = np.arange(h.size) * dt_s
    return float(np.interp(end, h, t) - np.interp(start, h, t))


def intensity_measures(acc_g: np.ndarray, dt_s: float) -> dict[str, float]:
    """Peak and cumulative intensity measures of one component.

    Velocity and displacement are trapezoidal integrals of the record as given (no extra baseline
    correction), so PGD is only meaningful for processed records such as PEER's.

    Args:
        acc_g: Acceleration (g).
        dt_s: Time step (s).

    Returns:
        ``pga`` (g), ``pgv`` (cm/s), ``pgd`` (cm), ``ia`` Arias intensity (m/s) = π/(2g)·∫a² dt
        (Arias, 1970), ``d575`` and ``d595`` significant durations (s), and ``cav`` = ∫|a| dt (g·s).
    """
    acc = np.asarray(acc_g, dtype=float)
    vel_cm_s = _cumulative(acc * CM_PER_S2_PER_G, dt_s)
    disp_cm = _cumulative(vel_cm_s, dt_s)
    acc_m_s2 = acc * STANDARD_GRAVITY_M_PER_S2
    return {
        "pga": float(np.abs(acc).max()),
        "pgv": float(np.abs(vel_cm_s).max()),
        "pgd": float(np.abs(disp_cm).max()),
        "ia": float(np.pi / (2.0 * STANDARD_GRAVITY_M_PER_S2) * _cumulative(acc_m_s2**2, dt_s)[-1]),
        "d575": significant_duration(acc, dt_s, HUSID_START, HUSID_75),
        "d595": significant_duration(acc, dt_s, HUSID_START, HUSID_95),
        "cav": float(_cumulative(np.abs(acc), dt_s)[-1]),
    }
