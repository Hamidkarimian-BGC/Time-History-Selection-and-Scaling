"""Shared helpers: write records in PEER .AT2 format and a small synthetic motion."""

import numpy as np
import pytest


def make_at2(acc_g: np.ndarray, dt_s: float, layout: str = "new") -> str:
    """Write an acceleration series as PEER .AT2 text.

    Args:
        acc_g: Acceleration (g).
        dt_s: Time step (s).
        layout: ``new`` (``NPTS=…, DT=…``) or ``old`` (``npts dt NPTS, DT``) header line.

    Returns:
        The file text.
    """
    head4 = f"NPTS=  {len(acc_g)}, DT=   {dt_s:.4f} SEC" if layout == "new" else f"  {len(acc_g)}  {dt_s:.4f}  NPTS, DT"
    rows = [" ".join(f"{v: .7E}" for v in acc_g[i : i + 5]) for i in range(0, len(acc_g), 5)]
    lines = [
        "PEER NGA STRONG MOTION DATABASE RECORD",
        "Synthetic test event, 2000, STATION, 090",
        "ACCELERATION TIME SERIES IN UNITS OF G",
        head4,
        *rows,
    ]
    return "\n".join(lines) + "\n"


@pytest.fixture
def synthetic() -> tuple[np.ndarray, float]:
    """A decaying 1.5 Hz sine (g) sampled at 0.01 s, starting at zero."""
    dt_s = 0.01
    t = np.arange(0, 20, dt_s)
    return 0.3 * np.sin(2 * np.pi * 1.5 * t) * np.exp(-0.2 * t), dt_s
