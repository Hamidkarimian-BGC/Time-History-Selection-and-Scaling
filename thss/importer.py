"""Index a downloaded ground-motion database into the app's server library.

Examples
--------
NGA-West2 (crustal) – flatfile only (select first, download records later)::

    python -m thss.importer --name "NGA-West2" --regime crustal \\
        --flatfile Updated_NGA_West2_Flatfile_RotD50_d050_public_version.xlsx

NGA-West2 with a folder of downloaded PEER .AT2 files::

    python -m thss.importer --name "NGA-West2" --regime crustal \\
        --flatfile NGA_West2_flatfile.xlsx --records /data/ngaw2/records

NGA-Sub (interface + intraslab in one flatfile)::

    python -m thss.importer --name "NGA-Sub" --regime interface \\
        --flatfile NGAsub_flatfile.csv --records /data/ngasub/records \\
        --regime-map 0=interface 1=intraslab 2=crustal

First run ``--inspect`` to see which columns were recognised and which
tectonic-type codes the flatfile uses, then run again with ``--regime-map``.
Source files are read in place (never copied or modified).  The processed
spectra are cached in ``$THSS_DATA_DIR`` (default ./data).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from .database import DEFAULT_RSN_REGEX, REGIMES, Registry, import_folder
from .metadata import parse_flatfile, read_rows_path


def _parse_map(items: list[str] | None) -> dict[str, str] | None:
    if not items:
        return None
    out = {}
    for it in items:
        if "=" not in it:
            raise SystemExit(f"--regime-map entries look like CODE=REGIME, got {it!r}")
        k, v = it.split("=", 1)
        if v not in REGIMES:
            raise SystemExit(f"Regime must be one of {REGIMES}, got {v!r}")
        out[k.strip()] = v
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m thss.importer", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", required=True, help="Database name shown in the app")
    ap.add_argument("--regime", required=True, choices=REGIMES,
                    help="Default regime for records without a tectonic-type value")
    ap.add_argument("--flatfile", help="Flatfile (.csv or .xlsx)")
    ap.add_argument("--records", help="Folder with time-series files (searched recursively)")
    ap.add_argument("--regime-map", nargs="*", metavar="CODE=REGIME",
                    help="Map tectonic-type codes, e.g. 0=interface 1=intraslab")
    ap.add_argument("--rsn-regex", default=DEFAULT_RSN_REGEX,
                    help="Regex with one group extracting the RSN from file names "
                         f"(default {DEFAULT_RSN_REGEX!r})")
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--data-dir", default=os.environ.get("THSS_DATA_DIR", "data"))
    ap.add_argument("--inspect", action="store_true",
                    help="Only report how the flatfile is read; import nothing")
    a = ap.parse_args(argv)
    if not a.flatfile and not a.records:
        ap.error("give --flatfile and/or --records")
    regime_map = _parse_map(a.regime_map)

    if a.flatfile:
        t = time.time()
        ff = parse_flatfile(read_rows_path(a.flatfile), regime_map)
        rep = ff.report()
        print(f"Flatfile: {a.flatfile}  ({rep['n_records']} rows, {time.time() - t:.1f} s)")
        print("Recognised columns:")
        for k, v in rep["columns"].items():
            print(f"  {k:10s} <- {v}")
        if rep["regime_values"]:
            mapped = {}
            for r in ff.records:
                if "regime_raw" in r:
                    raw = r["regime_raw"][:-2] if r["regime_raw"].endswith(".0") else r["regime_raw"]
                    mapped[raw] = r.get("regime", "-> default (" + a.regime + ")")
            print("Tectonic-type values:")
            for v, n in rep["regime_values"].items():
                print(f"  {v!s:>12}: {n:6d} records  -> {mapped.get(v)}")
        for w in rep["warnings"]:
            print("WARNING:", w)
        if a.inspect:
            return 0
    elif a.inspect:
        ap.error("--inspect needs --flatfile")

    t = time.time()
    last = [0.0]

    def progress(i, n):
        if time.time() - last[0] > 2 or i == n:
            last[0] = time.time()
            print(f"\r  processing time series {i}/{n}", end="", file=sys.stderr, flush=True)

    db = import_folder(a.name, a.regime, a.records, a.flatfile, regime_map=regime_map,
                       rsn_regex=a.rsn_regex, workers=a.workers, progress=progress)
    print(file=sys.stderr)
    Registry(Path(a.data_dir)).add_imported(db)
    summ = db.summary()
    print(f"Imported '{db.name}' as {db.id} in {time.time() - t:.1f} s")
    print(json.dumps({k: summ[k] for k in ("n_pairs", "n_with_ts", "n_with_metadata", "n_by_regime")},
                     indent=2))
    if summ["n_warnings"]:
        print(f"{summ['n_warnings']} warning(s), first ones:")
        for w in summ["warnings"][:10]:
            print("  -", w)
    print(f"Restart the app (or its container) to load it from {Path(a.data_dir).resolve()}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
