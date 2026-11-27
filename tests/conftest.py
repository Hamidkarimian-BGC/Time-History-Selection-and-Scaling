import numpy as np
import pytest


def make_at2(acc, dt, fmt="new"):
    head4 = (f"NPTS=  {len(acc)}, DT=   {dt:.4f} SEC" if fmt == "new"
             else f"  {len(acc)}  {dt:.4f}  NPTS, DT")
    rows = [" ".join(f"{v: .7E}" for v in acc[i:i + 5]) for i in range(0, len(acc), 5)]
    return "\n".join(["PEER NGA STRONG MOTION DATABASE RECORD",
                      "Synthetic test event, 2000, STATION, 090",
                      "ACCELERATION TIME SERIES IN UNITS OF G", head4, *rows]) + "\n"


@pytest.fixture
def synthetic():
    dt = 0.01
    t = np.arange(0, 20, dt)
    acc = 0.3 * np.sin(2 * np.pi * 1.5 * t) * np.exp(-0.2 * t)
    return acc, dt
