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


_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][-+]?\d+)?"
_NPTS = re.compile(r"\bNPTS\b\s*[=:]?\s*(\d+)", re.IGNORECASE)
_DT = re.compile(r"\b(?:DT|DELTA|SAMPLING\s+INTERVAL|TIME\s+STEP)\b\s*[=:]?\s*(" + _NUM + ")", re.IGNORECASE)
_OLD = re.compile(r"^\s*(\d+)\s+(" + _NUM + r")\s+NPTS\s*,\s*DT", re.IGNORECASE)
_NUMERIC_LINE = re.compile(r"^\s*(?:" + _NUM + r"[\s,]*)+$")

# header phrase -> factor converting to g
_UNITS = [
    (re.compile(r"CM\s*/\s*S(?:EC)?\s*(?:/\s*S(?:EC)?|\^?\s*2|\*\*2|2)|\bGALS?\b", re.I), 1 / 980.665),
    (re.compile(r"(?<!C)M\s*/\s*S(?:EC)?\s*(?:/\s*S(?:EC)?|\^?\s*2|\*\*2|2)", re.I), 1 / G),
    (re.compile(r"UNITS?\s+(?:OF\s+)?G\b|\bIN\s+G\b|\(G\)|\bG\s*$|ACCELERATION.*\bG\b", re.I), 1.0),
]


def _floats(text: str) -> np.ndarray:
    return np.array(text.replace(",", " ").replace("D", "E").replace("d", "e").split(), dtype=float)


def parse_record(text: str, name: str = "record") -> Record:
    """Parse an acceleration time series in PEER-style text formats.

    Handles NGA-West2 / NGA-Sub ``.AT2`` files (``NPTS=…, DT=…`` anywhere in
    the header, or the older ``npts dt NPTS, DT`` line), other text files with
    a header that states DT, and two-column (time, acceleration) files.
    Acceleration is converted to g using the units named in the header
    (g, cm/s², gal, m/s²); g is assumed if none is found (``meta['units_assumed']``).
    """
    lines = text.splitlines()
    start = next((i for i in range(min(len(lines), 80))
                  if lines[i].strip() and _NUMERIC_LINE.match(lines[i])
                  and all(_NUMERIC_LINE.match(x) or not x.strip() for x in lines[i + 1:i + 3])),
                 None)
    if start is None:
        raise ValueError("No numeric data block found - not a recognised time-series file.")
    header = lines[:start]
    htxt = "\n".join(header)
    npts = dt = None
    for h in header:
        m = _OLD.search(h)
        if m:
            npts, dt = int(m.group(1)), float(m.group(2).replace("D", "E"))
    if dt is None:
        m1, m2 = _NPTS.search(htxt), _DT.search(htxt)
        npts = int(m1.group(1)) if m1 else None
        dt = float(m2.group(1).replace("D", "E")) if m2 else None
    if dt is None and len(header) >= 1:
        # PEER-style 4th line with two bare numbers: "  5590   0.0050"
        nums = re.findall(_NUM, header[-1])
        if len(nums) == 2 and float(nums[0]).is_integer() and float(nums[1]) < 1:
            npts, dt = int(float(nums[0])), float(nums[1])

    data_lines = [x for x in lines[start:] if x.strip()]
    first = _floats(data_lines[0])
    if dt is None and first.size == 2 and first[0].is_integer() and 0 < first[1] < 1:
        # bare "npts dt" line just above the data (no labels)
        rest = _floats(" ".join(data_lines[1:]))
        if rest.size >= first[0] > 2:
            npts, dt = int(first[0]), float(first[1])
            data_lines = data_lines[1:]
            header = header + [lines[start]]
    if dt is None:
        # two-column time, acceleration
        if first.size != 2:
            raise ValueError("Could not find the time step (DT) in the header.")
        tab = np.array([_floats(x)[:2] for x in data_lines])
        steps = np.diff(tab[:, 0])
        if steps.size == 0 or np.ptp(steps) > 1e-6 * max(abs(steps.mean()), 1e-12):
            raise ValueError("Time column is not uniformly spaced.")
        dt, acc = float(steps.mean()), tab[:, 1]
    else:
        acc = _floats(" ".join(data_lines))
        if npts is not None:
            if acc.size < npts:
                raise ValueError(f"Header says NPTS={npts} but only {acc.size} values found.")
            acc = acc[:npts]
    if not (0 < dt < 1):
        raise ValueError(f"Implausible time step DT={dt}.")

    factor, assumed = 1.0, True
    for rx, f in _UNITS:
        if rx.search(htxt):
            factor, assumed = f, False
            break
    meta = {"source": header[1].strip() if len(header) > 1 else "",
            "description": header[2].strip() if len(header) > 2 else ""}
    if assumed:
        meta["units_assumed"] = "g"
    return Record(name=name, dt=dt, acc=acc * factor, meta=meta)


parse_at2 = parse_record  # backwards-compatible name


def read_record(path: str | Path) -> Record:
    path = Path(path)
    return parse_record(path.read_text(errors="replace"), name=path.stem)


read_at2 = read_record
