"""Acceleration time-series records and the reader for PEER-style text files."""

import re
from dataclasses import dataclass, field

import numpy as np

from earthquake_record_selection.constants import (
    CM_PER_S2_PER_G,
    HEADER_SEARCH_LINES,
    MAX_TIME_STEP_S,
    MIN_SAMPLES_FOR_COUNT_LINE,
    STANDARD_GRAVITY_M_PER_S2,
    TWO_COLUMNS,
    UNIFORM_STEP_TOLERANCE,
)


@dataclass
class Record:
    """One acceleration time series.

    Attributes:
        name: File name without extension.
        dt_s: Time step (s).
        acc_g: Acceleration (g), one value per time step.
        meta: Header text (``source``, ``description``) and ``units_assumed`` when the file named no units.
    """

    name: str
    dt_s: float
    acc_g: np.ndarray
    meta: dict = field(default_factory=dict)

    @property
    def npts(self) -> int:
        """Number of samples."""
        return int(self.acc_g.size)


_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][-+]?\d+)?"
_NPTS = re.compile(r"\bNPTS\b\s*[=:]?\s*(\d+)", re.IGNORECASE)
_DT = re.compile(r"\b(?:DT|DELTA|SAMPLING\s+INTERVAL|TIME\s+STEP)\b\s*[=:]?\s*(" + _NUM + ")", re.IGNORECASE)
_OLD_PEER = re.compile(r"^\s*(\d+)\s+(" + _NUM + r")\s+NPTS\s*,\s*DT", re.IGNORECASE)
# A data line: numbers only. NaN and infinity count as numbers here, so a data line containing them is
# read as data (and then rejected) instead of being skipped as part of the header.
_NUMERIC_LINE = re.compile(r"^\s*(?:(?:" + _NUM + r"|[-+]?(?:nan|inf(?:inity)?))[\s,]*)+$", re.IGNORECASE)

# Header phrase -> factor that converts the file's acceleration to g. First match wins.
_UNITS = [
    (re.compile(r"CM\s*/\s*S(?:EC)?\s*(?:/\s*S(?:EC)?|\^?\s*2|\*\*2|2)|\bGALS?\b", re.I), 1.0 / CM_PER_S2_PER_G),
    (re.compile(r"(?<!C)M\s*/\s*S(?:EC)?\s*(?:/\s*S(?:EC)?|\^?\s*2|\*\*2|2)", re.I), 1.0 / STANDARD_GRAVITY_M_PER_S2),
    (re.compile(r"UNITS?\s+(?:OF\s+)?G\b|\bIN\s+G\b|\(G\)|\bG\s*$|ACCELERATION.*\bG\b", re.I), 1.0),
]


def _floats(text: str) -> np.ndarray:
    """Parse whitespace- or comma-separated numbers, accepting Fortran ``D`` exponents."""
    return np.array(text.replace(",", " ").replace("D", "E").replace("d", "e").split(), dtype=float)


def _is_numeric(line: str) -> bool:
    return bool(line.strip()) and bool(_NUMERIC_LINE.match(line))


def _data_start(lines: list[str]) -> int:
    """Index of the first line of the numeric data block (the next two lines must be numeric too)."""
    for i in range(min(len(lines), HEADER_SEARCH_LINES)):
        if _is_numeric(lines[i]) and all(_is_numeric(x) or not x.strip() for x in lines[i + 1 : i + 3]):
            return i
    raise ValueError("No numeric data block found - not a recognised time-series file.")


def _header_npts_dt(header: list[str]) -> tuple[int | None, float | None]:
    """Find NPTS and DT in the header lines, in any of the PEER layouts."""
    for line in header:
        m = _OLD_PEER.search(line)
        if m:
            return int(m.group(1)), float(m.group(2).replace("D", "E"))
    text = "\n".join(header)
    m_n, m_dt = _NPTS.search(text), _DT.search(text)
    npts = int(m_n.group(1)) if m_n else None
    dt = float(m_dt.group(1).replace("D", "E")) if m_dt else None
    if dt is None and header:
        nums = re.findall(_NUM, header[-1])
        if len(nums) == TWO_COLUMNS and float(nums[0]).is_integer() and 0 < float(nums[1]) < MAX_TIME_STEP_S:
            return int(float(nums[0])), float(nums[1])
    return npts, dt


def _units_factor(header_text: str) -> float | None:
    """Factor converting the header's acceleration units to g, or None if no units are named."""
    for pattern, factor in _UNITS:
        if pattern.search(header_text):
            return factor
    return None


def parse_record(text: str, name: str = "record") -> Record:
    """Parse an acceleration time series from PEER-style text.

    Handles NGA-West2 and NGA-Sub ``.AT2`` files (``NPTS=…, DT=…`` anywhere in the header, or the older
    ``npts dt NPTS, DT`` line), a bare ``npts dt`` line above the data, and two-column
    (time, acceleration) files. Acceleration is converted to g from the units the header names
    (g, cm/s², gal or m/s²); when no units are named, g is assumed and ``meta["units_assumed"]`` is set.

    Args:
        text: The file contents.
        name: Record name (usually the file name without extension).

    Returns:
        The record, with acceleration in g.

    Raises:
        ValueError: If the file has no numeric data, no time step, fewer values than NPTS, a
            non-uniform time column, or an implausible time step.
    """
    lines = text.splitlines()
    start = _data_start(lines)
    header = lines[:start]
    npts, dt = _header_npts_dt(header)
    data_lines = [x for x in lines[start:] if x.strip()]
    first = _floats(data_lines[0])

    if dt is None and first.size == TWO_COLUMNS and first[0].is_integer() and 0 < first[1] < MAX_TIME_STEP_S:
        rest = _floats(" ".join(data_lines[1:]))
        if rest.size >= first[0] > MIN_SAMPLES_FOR_COUNT_LINE:  # bare "npts dt" line above the data
            npts, dt = int(first[0]), float(first[1])
            header = [*header, data_lines[0]]
            data_lines = data_lines[1:]

    if dt is None:
        if first.size != TWO_COLUMNS:
            raise ValueError("Could not find the time step (DT) in the header.")
        table = np.array([_floats(x)[:TWO_COLUMNS] for x in data_lines])
        steps = np.diff(table[:, 0])
        if steps.size == 0 or np.ptp(steps) > UNIFORM_STEP_TOLERANCE * max(abs(steps.mean()), 1.0e-12):
            raise ValueError("The time column is not uniformly spaced.")
        dt, acc = float(steps.mean()), table[:, 1]
    else:
        acc = _floats(" ".join(data_lines))
        if npts is not None:
            if acc.size < npts:
                raise ValueError(f"The header says NPTS={npts} but only {acc.size} values were found.")
            acc = acc[:npts]
    if not 0 < dt < MAX_TIME_STEP_S:
        raise ValueError(f"Implausible time step DT={dt} s.")
    if not np.all(np.isfinite(acc)):
        raise ValueError("The acceleration values include NaN or infinity.")

    factor = _units_factor("\n".join(header))
    meta = {
        "source": header[1].strip() if len(header) > 1 else "",
        "description": header[2].strip() if len(header) > 2 else "",  # noqa: PLR2004 - third header line
    }
    if factor is None:
        factor = 1.0
        meta["units_assumed"] = "g"
    return Record(name=name, dt_s=dt, acc_g=acc * factor, meta=meta)
