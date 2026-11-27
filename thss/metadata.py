"""Read record metadata from PEER "_SearchResults.csv" files or generic flatfiles."""

from __future__ import annotations

import csv
import io
import re

# canonical field -> accepted (normalised) column names
SYNONYMS: dict[str, list[str]] = {
    "rsn": ["recordsequencenumber", "rsn", "recordid"],
    "event": ["earthquakename", "eqname", "event", "eventname", "earthquake"],
    "year": ["year"],
    "station": ["stationname", "station", "stationcode"],
    "mw": ["magnitude", "mw", "earthquakemagnitude", "mag", "momentmagnitude"],
    "mechanism": ["mechanism", "mechanismbasedonrakeangle", "faultmechanism"],
    "rrup": ["rrupkm", "rrup", "clstdkm", "closestdistance", "rupturedistance"],
    "rjb": ["rjbkm", "rjb"],
    "vs30": ["vs30msec", "vs30ms", "vs30", "vs30msselectedforanalysis"],
    "h1file": ["horizontal1accfilename", "h1accfilename", "h1file", "h1filename", "h1"],
    "h2file": ["horizontal2accfilename", "h2accfilename", "h2file", "h2filename", "h2"],
    "vfile": ["verticalaccfilename", "vaccfilename", "vfile", "vfilename"],
}
NUMERIC = {"rsn", "year", "mw", "rrup", "rjb", "vs30"}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _map_columns(header: list[str]) -> dict[str, int]:
    norm = [_norm(h) for h in header]
    out: dict[str, int] = {}
    for field, names in SYNONYMS.items():
        for name in names:
            if name in norm:
                out[field] = norm.index(name)
                break
    return out


def parse_metadata(text: str) -> list[dict]:
    """Return one dict per record with canonical keys (missing -> absent).

    The header row is located automatically, so PEER search-result files
    (which have a long preamble and several tables) can be used directly.
    """
    rows = list(csv.reader(io.StringIO(text)))
    start = cols = None
    for i, row in enumerate(rows):
        c = _map_columns(row)
        if "rsn" in c or ("h1file" in c and "h2file" in c):
            start, cols = i, c
            break
    if start is None:
        raise ValueError("No header row with a record id (RSN) or H1/H2 file "
                         "name columns was found in the metadata file.")
    out = []
    for row in rows[start + 1:]:
        if not row or all(not x.strip() for x in row):
            break  # end of table
        rec = {}
        for field, j in cols.items():
            if j >= len(row):
                continue
            val = row[j].strip()
            if not val or val in {"-", "-999", "NaN", "nan"}:
                continue
            if field in NUMERIC:
                try:
                    num = float(val)
                except ValueError:
                    continue
                rec[field] = int(num) if field in {"rsn", "year"} else num
            else:
                rec[field] = val
        if rec:
            out.append(rec)
    return out
