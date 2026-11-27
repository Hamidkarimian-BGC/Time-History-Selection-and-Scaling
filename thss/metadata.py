"""Read record metadata from ground-motion flatfiles.

Supports PEER ``_SearchResults.csv`` files and full database flatfiles such
as NGA-West2 (Excel/CSV) and NGA-Sub (CSV).  Column names are matched
flexibly (case, spaces, punctuation and units are ignored), and the result
reports which column was used for each field so the mapping can be checked
against the real file.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

# canonical field -> accepted column names (normalised: lowercase a-z0-9 only),
# in order of preference
SYNONYMS: dict[str, list[str]] = {
    "rsn": ["recordsequencenumber", "rsn", "ngasubrsn", "ngawest2rsn", "recordid", "rsnnumber"],
    "event": ["earthquakename", "eqname", "eventname", "event", "earthquake"],
    "year": ["year", "eqyear", "earthquakeyear"],
    "station": ["stationname", "station", "stationcode", "stationid"],
    "mw": ["earthquakemagnitude", "magnitude", "mw", "momentmagnitude", "mag", "eqmag"],
    "mechanism": ["mechanismbasedonrakeangle", "mechanism", "faultmechanism", "mech"],
    "rrup": ["clstdkm", "rrupkm", "rrup", "closestdistancekm", "closestdistance",
             "rupturedistancekm", "rupturedistance"],
    "rjb": ["joynerbooredistkm", "rjbkm", "rjb", "joynerbooredistancekm"],
    "rhypo": ["hypdkm", "hypocentraldistancekm", "rhypokm", "rhypo", "hypocentraldistance"],
    "vs30": ["vs30msselectedforanalysis", "vs30mselectedforanalysis", "vs30selectedforanalysis",
             "vs30selected", "vs30msec", "vs30ms", "vs30"],
    "luf": ["lowestusablefreqavecomponenthz", "lowestusablefreqavecomponent",
            "lowestusablefrequencyhz", "lowestusablefreqhz", "lowestusablefrequency", "lufhz", "luf"],
    "regime_raw": ["tectonictype", "tectonicregime", "tectonicclass", "tectonicclassification",
                   "intrainterflag", "subductiontype", "eventtype", "eqtype", "earthquaketype",
                   "eventclass", "tectonicenvironment"],
    "h1file": ["filenamehorizontal1", "horizontal1accfilename", "h1accfilename", "h1filename",
               "h1file", "filenameh1", "h1"],
    "h2file": ["filenamehorizontal2", "horizontal2accfilename", "h2accfilename", "h2filename",
               "h2file", "filenameh2", "h2"],
    "vfile": ["filenamevertical", "verticalaccfilename", "vaccfilename", "vfilename", "vfile"],
    # intensity measures (only used when present)
    "pga": ["pgag", "pga"],
    "pgv": ["pgvcmsec", "pgvcms", "pgv"],
    "pgd": ["pgdcm", "pgd"],
    "ia": ["ariasintensitymsec", "ariasintensityms", "ariasintensity", "iams", "ia"],
    "d575": ["d575sec", "d575s", "d575", "duration575", "5to75duration"],
    "d595": ["d595sec", "d595s", "d595", "duration595", "5to95duration"],
    "cav": ["cavgs", "cavgsec", "cav"],
}
NUMERIC = {"rsn", "year", "mw", "rrup", "rjb", "rhypo", "vs30", "luf",
           "pga", "pgv", "pgd", "ia", "d575", "d595", "cav"}
INTEGER = {"rsn", "year"}
MISSING = {"", "-", "-999", "-999.0", "-999.00", "-9999", "nan", "NaN", "N/A", "NA", "null"}

_PSA = re.compile(r"^(?:p?sa)?[_\s(]*t?[_\s=]*(\d*\.?\d+)\s*(?:s|sec)?\)?$")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def regime_from_text(value: str) -> str | None:
    v = str(value).lower()
    if "interface" in v:
        return "interface"
    if "slab" in v or "intra" in v:
        return "intraslab"
    if "crust" in v or "shallow" in v or "active" in v:
        return "crustal"
    return None


# --------------------------------------------------------------- reading
def read_rows(data: bytes | str, filename: str = "") -> list[list[str]]:
    """Rows of strings from CSV text/bytes or an Excel workbook (bytes)."""
    if isinstance(data, bytes) and (filename.lower().endswith((".xlsx", ".xlsm"))
                                     or data[:2] == b"PK"):
        import openpyxl  # optional dependency, only for Excel flatfiles

        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        best: list[list[str]] = []
        for ws in wb.worksheets:  # pick the sheet that contains a header row
            rows = [["" if v is None else str(v) for v in r] for r in ws.iter_rows(values_only=True)]
            if _find_header(rows)[0] is not None:
                best = rows
                break
            best = best or rows
        wb.close()
        return best
    text = data.decode(errors="replace") if isinstance(data, bytes) else data
    return list(csv.reader(io.StringIO(text)))


def read_rows_path(path: str | Path) -> list[list[str]]:
    p = Path(path)
    return read_rows(p.read_bytes(), p.name)


def _map_columns(header: list[str]) -> dict[str, int]:
    norm = [_norm(h) for h in header]
    out: dict[str, int] = {}
    for fld, names in SYNONYMS.items():
        for name in names:
            if name in norm:
                out[fld] = norm.index(name)
                break
    return out


def _find_header(rows: list[list[str]]):
    for i, row in enumerate(rows[:200]):
        c = _map_columns(row)
        if "rsn" in c or ("h1file" in c and "h2file" in c):
            return i, c
    return None, None


def _psa_columns(header: list[str], used: set[int]) -> tuple[np.ndarray, list[int], bool]:
    """Period columns of the (first) spectral-acceleration block."""
    found = []
    for j, h in enumerate(header):
        if j in used:
            continue
        m = _PSA.match(str(h).strip().lower())
        if m:
            t = float(m.group(1))
            if 0 < t <= 20:
                found.append((j, t))
    if len(found) < 5:
        return np.array([]), [], False
    periods, cols, seen, multiple = [], [], set(), False
    for j, t in found:
        if t in seen:
            multiple = True  # a second block (e.g. RotD100 or H1/H2) - keep the first
            break
        seen.add(t)
        periods.append(t)
        cols.append(j)
    order = np.argsort(periods)
    return np.asarray(periods)[order], [cols[k] for k in order], multiple


# --------------------------------------------------------------- parsing
@dataclass
class Flatfile:
    records: list[dict] = field(default_factory=list)
    periods: np.ndarray = field(default_factory=lambda: np.array([]))
    mapping: dict[str, str] = field(default_factory=dict)       # field -> column header
    regime_counts: dict[str, int] = field(default_factory=dict)  # raw value -> count
    warnings: list[str] = field(default_factory=list)

    def report(self) -> dict:
        return {
            "n_records": len(self.records),
            "columns": self.mapping,
            "psa_periods": [float(self.periods.min()), float(self.periods.max()), int(self.periods.size)]
            if self.periods.size else None,
            "regime_values": self.regime_counts,
            "warnings": self.warnings,
        }


def parse_flatfile(rows: list[list[str]], regime_map: dict[str, str] | None = None) -> Flatfile:
    """Parse flatfile rows.  ``regime_map`` maps raw tectonic-type values
    (e.g. ``{"0": "interface", "1": "intraslab"}``) to crustal / interface /
    intraslab; text values such as "Interface" are recognised automatically.
    Each record gets ``psa`` (array on ``Flatfile.periods``) when PSA columns exist.
    """
    start, cols = _find_header(rows)
    if start is None:
        raise ValueError("No header row with a record id (RSN) or H1/H2 file name columns "
                         "was found in the metadata file.")
    header = rows[start]
    ff = Flatfile(mapping={f: str(header[j]).strip() for f, j in cols.items()})
    periods, psa_cols, multiple = _psa_columns(header, set(cols.values()))
    ff.periods = periods
    if periods.size:
        ff.mapping["psa"] = f"{header[psa_cols[0]]} … {header[psa_cols[-1]]} ({periods.size} periods)"
    if multiple:
        ff.warnings.append("Several spectral-acceleration blocks found; the first block "
                           f"({header[psa_cols[0]]} …) is used - check it is RotD50.")
    rmap = {str(k).strip(): v for k, v in (regime_map or {}).items()}
    counts: Counter = Counter()

    for row in rows[start + 1:]:
        if not row or all(not str(x).strip() for x in row):
            break  # end of table (PEER search files have more tables below)
        rec: dict = {}
        for fld, j in cols.items():
            if j >= len(row):
                continue
            val = str(row[j]).strip()
            if val in MISSING:
                continue
            if fld in NUMERIC:
                try:
                    num = float(val)
                except ValueError:
                    continue
                if num == -999:
                    continue
                rec[fld] = int(num) if fld in INTEGER else num
            else:
                rec[fld] = val
        if not rec:
            continue
        if "regime_raw" in rec:
            raw = rec["regime_raw"]
            key = raw[:-2] if raw.endswith(".0") else raw
            counts[key] += 1
            reg = rmap.get(key) or rmap.get(raw) or regime_from_text(raw)
            if reg:
                rec["regime"] = reg
        if psa_cols:
            vals = np.full(len(psa_cols), np.nan)
            for k, j in enumerate(psa_cols):
                try:
                    v = float(row[j])
                    vals[k] = v if v > 0 else np.nan
                except (ValueError, IndexError):
                    pass
            if np.isfinite(vals).sum() >= 3:
                rec["psa"] = vals
        ff.records.append(rec)

    ff.regime_counts = dict(counts.most_common())
    if counts and not any("regime" in r for r in ff.records):
        ff.warnings.append(
            f"Tectonic-type column '{ff.mapping['regime_raw']}' has values "
            f"{list(counts)[:8]} that need a mapping to crustal/interface/intraslab "
            "(map them in the app, or with --regime-map in the importer).")
    elif counts:
        unmapped = sum(1 for r in ff.records if "regime_raw" in r and "regime" not in r)
        if unmapped:
            ff.warnings.append(f"{unmapped} record(s) have tectonic-type values with no mapping; "
                               "they use the database's default regime.")
    return ff


def parse_metadata(text: str) -> list[dict]:
    """Backwards-compatible helper: records from CSV text."""
    return parse_flatfile(read_rows(text)).records
