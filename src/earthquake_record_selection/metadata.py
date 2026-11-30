"""Read record metadata from ground-motion flatfiles.

Supports PEER ``_SearchResults.csv`` files and full database flatfiles such as NGA-West2 (Excel or
CSV) and NGA-Sub (CSV). Column names are matched flexibly (case, spaces, punctuation and units are
ignored) and the result reports which column was used for each field, so the mapping can be checked
against the real file.
"""

import csv
import io
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from itertools import chain, islice
from pathlib import Path

import numpy as np
import openpyxl

from earthquake_record_selection.constants import (
    HEADER_SEARCH_ROWS,
    MAX_PSA_PERIOD_S,
    MIN_FINITE_PSA_VALUES,
    MIN_PSA_COLUMNS,
    MISSING_VALUE_CODE,
)

# Canonical field -> accepted column names (lowercase letters and digits only), in order of preference.
SYNONYMS: dict[str, list[str]] = {
    "rsn": ["recordsequencenumber", "rsn", "ngasubrsn", "ngawest2rsn", "recordid", "rsnnumber"],
    "event": ["earthquakename", "eqname", "eventname", "event", "earthquake"],
    "year": ["year", "eqyear", "earthquakeyear"],
    "station": ["stationname", "station", "stationcode", "stationid"],
    "mw": ["earthquakemagnitude", "magnitude", "mw", "momentmagnitude", "mag", "eqmag"],
    "mechanism": ["mechanismbasedonrakeangle", "mechanism", "faultmechanism", "mech"],
    "rrup": ["clstdkm", "rrupkm", "rrup", "closestdistancekm", "closestdistance", "rupturedistancekm"],
    "rjb": ["joynerbooredistkm", "rjbkm", "rjb", "joynerbooredistancekm"],
    "rhypo": ["hypdkm", "hypocentraldistancekm", "rhypokm", "rhypo", "hypocentraldistance"],
    "vs30": [
        "vs30msselectedforanalysis",
        "vs30mselectedforanalysis",
        "vs30selectedforanalysis",
        "vs30selected",
        "vs30msec",
        "vs30ms",
        "vs30",
    ],
    "luf": [
        "lowestusablefreqavecomponenthz",
        "lowestusablefreqavecomponent",
        "lowestusablefrequencyhz",
        "lowestusablefreqhz",
        "lowestusablefrequency",
        "lufhz",
        "luf",
    ],
    "regime_raw": [
        "tectonictype",
        "tectonicregime",
        "tectonicclass",
        "tectonicclassification",
        "intrainterflag",
        "subductiontype",
        "eventtype",
        "eqtype",
        "earthquaketype",
        "eventclass",
        "tectonicenvironment",
    ],
    "h1file": ["filenamehorizontal1", "horizontal1accfilename", "h1accfilename", "h1filename", "h1file", "h1"],
    "h2file": ["filenamehorizontal2", "horizontal2accfilename", "h2accfilename", "h2filename", "h2file", "h2"],
    "vfile": ["filenamevertical", "verticalaccfilename", "vaccfilename", "vfilename", "vfile"],
    # intensity measures, used only when present: PGA (g), PGV (cm/s), PGD (cm), Ia (m/s), durations (s), CAV (g·s)
    "pga": ["pgag", "pga"],
    "pgv": ["pgvcmsec", "pgvcms", "pgv"],
    "pgd": ["pgdcm", "pgd"],
    "ia": ["ariasintensitymsec", "ariasintensityms", "ariasintensity", "iams", "ia"],
    "d575": ["d575sec", "d575s", "d575", "duration575", "5to75duration"],
    "d595": ["d595sec", "d595s", "d595", "duration595", "5to95duration"],
    "cav": ["cavgs", "cavgsec", "cav"],
}
NUMERIC = {"rsn", "year", "mw", "rrup", "rjb", "rhypo", "vs30", "luf", "pga", "pgv", "pgd", "ia", "d575", "d595", "cav"}
INTEGER = {"rsn", "year"}
MISSING_TEXT = {"", "-", "nan", "NaN", "N/A", "NA", "null"}

# A spectral-acceleration column header such as "T0.010S", "PSA_T0.01", "Sa(0.2)" or "0.5".
_PSA_HEADER = re.compile(r"^(?:p?sa)?[_\s(]*t?[_\s=]*(\d*\.?\d+)\s*(?:s|sec)?\)?$")


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def regime_from_text(value: str) -> str | None:
    """Recognise a tectonic regime written as text.

    Args:
        value: A tectonic-type value from a flatfile, e.g. "Interface" or "Intraslab".

    Returns:
        ``crustal``, ``interface``, ``intraslab``, or None when the text (e.g. a numeric code) is not
        recognised.
    """
    v = str(value).lower()
    if "interface" in v:
        return "interface"
    if "slab" in v or "intra" in v:
        return "intraslab"
    if "crust" in v or "shallow" in v or "active" in v:
        return "crustal"
    return None


def _cells(row: tuple) -> list[str]:
    return ["" if v is None else str(v) for v in row]


def _excel_rows(source: str | Path | io.BytesIO) -> Iterator[list[str]]:
    """Rows of the first worksheet that has a recognisable header row, read lazily.

    Workbooks are streamed (openpyxl read-only mode), so a 21 000-row flatfile is never held in memory.
    """
    workbook = openpyxl.load_workbook(source, read_only=True, data_only=True)
    try:
        for sheet in workbook.worksheets:
            rows = sheet.iter_rows(values_only=True)
            head = [_cells(r) for r in islice(rows, HEADER_SEARCH_ROWS)]
            if _find_header(head)[0] is not None:
                yield from head
                for r in rows:
                    yield _cells(r)
                return
    finally:
        workbook.close()


def read_rows(data: bytes | str, filename: str = "") -> Iterable[list[str]]:
    """Read a CSV file or an Excel workbook as rows of strings.

    For a workbook, the first sheet that contains a recognisable header row is used.

    Args:
        data: File contents (bytes for Excel; bytes or text for CSV).
        filename: Original file name, used to recognise ``.xlsx`` files.

    Returns:
        The rows, every cell as a string (empty cells as "").
    """
    if isinstance(data, bytes) and (filename.lower().endswith((".xlsx", ".xlsm")) or data[:2] == b"PK"):
        return _excel_rows(io.BytesIO(data))
    text = data.decode(errors="replace") if isinstance(data, bytes) else data
    return csv.reader(io.StringIO(text))


def read_rows_path(path: str | Path) -> Iterator[list[str]]:
    """Read a CSV or Excel flatfile from disk as rows of strings, lazily.

    Args:
        path: The flatfile.

    Yields:
        The rows.
    """
    p = Path(path)
    if p.suffix.lower() in {".xlsx", ".xlsm"}:
        yield from _excel_rows(p)
        return
    with p.open(newline="", errors="replace") as f:
        yield from csv.reader(f)


def _map_columns(header: list[str]) -> dict[str, int]:
    norm = [_norm(h) for h in header]
    out: dict[str, int] = {}
    for fld, names in SYNONYMS.items():
        for name in names:
            if name in norm:
                out[fld] = norm.index(name)
                break
    return out


def _find_header(rows: list[list[str]]) -> tuple[int | None, dict[str, int] | None]:
    for i, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        cols = _map_columns(row)
        if "rsn" in cols or ("h1file" in cols and "h2file" in cols):
            return i, cols
    return None, None


def _psa_columns(header: list[str], used: set[int]) -> tuple[np.ndarray, list[int], bool]:
    """Period columns of the first spectral-acceleration block, sorted by period.

    Returns:
        Periods (s), their column indices, and whether a second block (e.g. RotD100) was found.
    """
    found = []
    for j, h in enumerate(header):
        if j in used:
            continue
        m = _PSA_HEADER.match(str(h).strip().lower())
        if m and 0 < float(m.group(1)) <= MAX_PSA_PERIOD_S:
            found.append((j, float(m.group(1))))
    if len(found) < MIN_PSA_COLUMNS:
        return np.array([]), [], False
    periods, cols, seen, multiple = [], [], set(), False
    for j, t in found:
        if t in seen:
            multiple = True  # a second block starts here; keep only the first
            break
        seen.add(t)
        periods.append(t)
        cols.append(j)
    order = np.argsort(periods)
    return np.asarray(periods)[order], [cols[k] for k in order], multiple


@dataclass
class Flatfile:
    """A parsed flatfile.

    Attributes:
        records: One dict per row with canonical keys; ``psa`` (g, on ``periods``) when the file has
            spectra, ``regime`` when the tectonic type was recognised or mapped.
        periods: Periods (s) of the PSA columns (empty if none).
        mapping: Field -> the column header it was read from.
        regime_counts: Raw tectonic-type value -> number of rows.
        warnings: Problems the user should know about.
    """

    records: list[dict] = field(default_factory=list)
    periods: np.ndarray = field(default_factory=lambda: np.array([]))
    mapping: dict[str, str] = field(default_factory=dict)
    regime_counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def report(self) -> dict:
        """Summary of how the file was read, for the page and the importer."""
        psa = None
        if self.periods.size:
            psa = [float(self.periods.min()), float(self.periods.max()), int(self.periods.size)]
        return {
            "n_records": len(self.records),
            "columns": self.mapping,
            "psa_periods": psa,
            "regime_values": self.regime_counts,
            "warnings": self.warnings,
        }


def _cell_value(fld: str, text: str) -> float | int | str | None:
    """Convert one cell; None for missing values (blank, '-', NaN or -999)."""
    if text in MISSING_TEXT:
        return None
    if fld not in NUMERIC:
        return text
    try:
        num = float(text)
    except ValueError:
        return None
    if num == MISSING_VALUE_CODE or not np.isfinite(num):
        return None
    return int(num) if fld in INTEGER else num


def _row_psa(row: list[str], psa_cols: list[int]) -> np.ndarray | None:
    vals = np.full(len(psa_cols), np.nan)
    for k, j in enumerate(psa_cols):
        try:
            v = float(row[j])
        except ValueError, IndexError:
            continue
        vals[k] = v if v > 0 else np.nan
    return vals if np.isfinite(vals).sum() >= MIN_FINITE_PSA_VALUES else None


def _clean_code(raw: str) -> str:
    """'1.0' (as Excel stores integers) -> '1'."""
    return raw[:-2] if raw.endswith(".0") else raw


def parse_flatfile(rows: Iterable[list[str]], regime_map: dict[str, str] | None = None) -> Flatfile:
    """Parse flatfile rows into records.

    Args:
        rows: The file as rows of strings (see ``read_rows``); read once, in order, so it can be a stream.
        regime_map: Raw tectonic-type value -> ``crustal``, ``interface`` or ``intraslab``, e.g.
            ``{"0": "interface", "1": "intraslab"}``. Text values such as "Interface" are recognised
            without a map.

    Returns:
        The parsed flatfile. The table ends at the first blank row (PEER search files have more
        tables below).

    Raises:
        ValueError: If no header row with a record id or H1/H2 file-name columns is found.
    """
    stream = iter(rows)
    head = list(islice(stream, HEADER_SEARCH_ROWS))
    start, cols = _find_header(head)
    if start is None or cols is None:
        raise ValueError(
            "No header row with a record id (RSN) or H1/H2 file-name columns was found in the metadata file."
        )
    header = head[start]
    ff = Flatfile(mapping={f: str(header[j]).strip() for f, j in cols.items()})
    ff.periods, psa_cols, multiple = _psa_columns(header, set(cols.values()))
    if ff.periods.size:
        ff.mapping["psa"] = f"{header[psa_cols[0]]} … {header[psa_cols[-1]]} ({ff.periods.size} periods)"
    if multiple:
        ff.warnings.append(
            f"Several spectral-acceleration blocks were found; the first ({header[psa_cols[0]]} …) is used. "
            "Check that it is RotD50."
        )
    rmap = {str(k).strip(): v for k, v in (regime_map or {}).items()}
    counts: Counter = Counter()

    for row in chain(head[start + 1 :], stream):
        if not row or all(not str(x).strip() for x in row):
            break
        rec = {}
        for fld, j in cols.items():
            value = _cell_value(fld, str(row[j]).strip()) if j < len(row) else None
            if value is not None:
                rec[fld] = value
        if not rec:
            continue
        if "regime_raw" in rec:
            code = _clean_code(rec["regime_raw"])
            counts[code] += 1
            regime = rmap.get(code) or regime_from_text(rec["regime_raw"])
            if regime:
                rec["regime"] = regime
        if psa_cols:
            psa = _row_psa(row, psa_cols)
            if psa is not None:
                rec["psa"] = psa
        ff.records.append(rec)

    ff.regime_counts = dict(counts.most_common())
    unmapped = sum(1 for r in ff.records if "regime_raw" in r and "regime" not in r)
    if counts and unmapped == sum(counts.values()):
        ff.warnings.append(
            f"The tectonic-type column '{ff.mapping['regime_raw']}' has values {list(counts)[:8]} that need a "
            "mapping to crustal, interface or intraslab (map them in the app, or with --regime-map)."
        )
    elif unmapped:
        ff.warnings.append(
            f"{unmapped} record(s) have tectonic-type values with no mapping; they use the database's default regime."
        )
    return ff
