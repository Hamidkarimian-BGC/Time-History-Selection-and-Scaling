"""Ground-motion record container and file readers."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

G = 9.80665  # m/s^2


@dataclass
class Record:
    """An acceleration time history (acceleration in g)."""

    name: str
    dt: float
    acc: np.ndarray
    meta: dict = field(default_factory=dict)

    @property
    def npts(self) -> int:
        return self.acc.size

    @property
    def time(self) -> np.ndarray:
        return np.arange(self.npts) * self.dt

    @property
    def duration(self) -> float:
        return (self.npts - 1) * self.dt

    @property
    def pga(self) -> float:
        return float(np.max(np.abs(self.acc)))


_NPTS_DT = re.compile(
    r"NPTS\s*=?\s*(\d+)\s*,?\s*DT\s*=?\s*([0-9]*\.?[0-9]+(?:[eE][-+]?\d+)?)",
    re.IGNORECASE,
)


def parse_at2(text: str, name: str = "record") -> Record:
    """Parse the text of a PEER NGA .AT2 file (acceleration in g)."""
    lines = text.splitlines()
    if len(lines) < 5:
        raise ValueError("File too short to be a PEER .AT2 record.")
    header = lines[:4]
    m = _NPTS_DT.search(header[3])
    if m is None:
        # Older format: "  5590  0.0050  NPTS, DT"
        nums = re.findall(r"[0-9]*\.?[0-9]+(?:[eE][-+]?\d+)?", header[3])
        if len(nums) < 2:
            raise ValueError("Could not find NPTS and DT on header line 4.")
        npts, dt = int(float(nums[0])), float(nums[1])
    else:
        npts, dt = int(m.group(1)), float(m.group(2))
    acc = np.array(" ".join(lines[4:]).split(), dtype=float)
    if acc.size < npts:
        raise ValueError(f"Header says NPTS={npts} but only {acc.size} values found.")
    acc = acc[:npts]
    meta = {"source": header[1].strip(), "description": header[2].strip()}
    return Record(name=name, dt=dt, acc=acc, meta=meta)


def read_at2(path: str | Path) -> Record:
    path = Path(path)
    return parse_at2(path.read_text(errors="replace"), name=path.stem)
