r"""Index a downloaded ground-motion database into the app's server library.

Examples::

    # 1. See how a flatfile is read (recognised columns, tectonic-type codes). Imports nothing.
    earthquake-record-import --name "NGA-Sub" --regime interface --flatfile NGAsub_flatfile.csv --inspect

    # 2. NGA-West2, flatfile only: select from flatfile RotD50 spectra, download records later
    earthquake-record-import --name "NGA-West2" --regime crustal --flatfile NGA_West2_flatfile.xlsx

    # 3. NGA-Sub with its records, mapping the flatfile's tectonic-type codes
    earthquake-record-import --name "NGA-Sub" --regime interface --flatfile NGAsub_flatfile.csv \\
        --records /data/ngasub --regime-map 0=interface 1=intraslab

Source files are read in place, never copied or changed. Processed spectra are cached in
``$RECORD_DATA_DIR`` (default ``./data``); restart the app to load a new database.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

from earthquake_record_selection.constants import DEFAULT_RSN_REGEX, REGIMES
from earthquake_record_selection.database import BuildOptions, DatabaseSpec, Registry, SourceFolders, import_folder
from earthquake_record_selection.metadata import Flatfile, parse_flatfile, read_rows_path

PROGRESS_INTERVAL_S = 2.0
WARNINGS_SHOWN = 10


def _say(text: str = "") -> None:
    sys.stdout.write(text + "\n")


def parse_regime_map(items: list[str] | None) -> dict[str, str] | None:
    """Turn ``CODE=REGIME`` arguments into a dict.

    Args:
        items: e.g. ``["0=interface", "1=intraslab"]``.

    Returns:
        ``{"0": "interface", "1": "intraslab"}``, or None when no items are given.

    Raises:
        ValueError: If an item has no ``=`` or names an unknown regime.
    """
    if not items:
        return None
    out = {}
    for item in items:
        code, sep, regime = item.partition("=")
        if not sep or regime not in REGIMES:
            raise ValueError(f"--regime-map entries look like CODE=REGIME with REGIME one of {REGIMES}; got {item!r}.")
        out[code.strip()] = regime
    return out


def _report(ff: Flatfile, default_regime: str) -> None:
    rep = ff.report()
    _say(f"{rep['n_records']} rows. Recognised columns:")
    for fld, column in rep["columns"].items():
        _say(f"  {fld:10s} <- {column}")
    if rep["regime_values"]:
        mapped: dict[str, str] = {}
        for r in ff.records:
            if "regime_raw" in r:
                raw = r["regime_raw"][:-2] if r["regime_raw"].endswith(".0") else r["regime_raw"]
                mapped[raw] = r.get("regime", f"default ({default_regime})")
        _say("Tectonic-type values:")
        for value, n in rep["regime_values"].items():
            _say(f"  {value!s:>12}: {n:6d} records -> {mapped.get(value)}")
    for warning in rep["warnings"]:
        _say(f"WARNING: {warning}")


def _arguments() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="earthquake-record-import", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--name", required=True, help="Database name shown in the app")
    ap.add_argument("--regime", required=True, choices=REGIMES, help="Regime for records without a tectonic type")
    ap.add_argument("--flatfile", help="Flatfile (.csv or .xlsx)")
    ap.add_argument("--records", help="Folder of time-series files (searched recursively)")
    ap.add_argument("--regime-map", nargs="*", metavar="CODE=REGIME", help="e.g. 0=interface 1=intraslab")
    ap.add_argument("--rsn-regex", default=DEFAULT_RSN_REGEX, help="Regex with one group: the RSN in file names")
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--data-dir", default=os.environ.get("RECORD_DATA_DIR", "data"))
    ap.add_argument("--inspect", action="store_true", help="Only report how the flatfile is read")
    return ap


def main(argv: list[str] | None = None) -> int:
    """Run the importer.

    Args:
        argv: Command-line arguments (default: ``sys.argv[1:]``).

    Returns:
        The exit code (0 on success).
    """
    ap = _arguments()
    a = ap.parse_args(argv)
    if not a.flatfile and not a.records:
        ap.error("give --flatfile and/or --records")
    if a.inspect and not a.flatfile:
        ap.error("--inspect needs --flatfile")
    try:
        spec = DatabaseSpec(a.name, a.regime, parse_regime_map(a.regime_map), a.rsn_regex)
    except ValueError as exc:
        ap.error(str(exc))
    if a.flatfile:
        _say(f"Flatfile: {a.flatfile}")
        _report(parse_flatfile(read_rows_path(a.flatfile), spec.regime_map), a.regime)
        if a.inspect:
            return 0

    started, last = time.time(), [0.0]

    def progress(done: int, total: int) -> None:
        if time.time() - last[0] > PROGRESS_INTERVAL_S or done == total:
            last[0] = time.time()
            sys.stderr.write(f"\r  processing time series {done}/{total}")

    db = import_folder(spec, SourceFolders(a.records, a.flatfile), BuildOptions(workers=a.workers, progress=progress))
    sys.stderr.write("\n")
    Registry(Path(a.data_dir)).add_imported(db)
    summary = db.summary()
    _say(f"Imported '{db.name}' as {db.id} in {time.time() - started:.1f} s")
    _say(json.dumps({k: summary[k] for k in ("n_records", "n_with_time_series", "n_by_regime")}, indent=2))
    for warning in summary["warnings"][:WARNINGS_SHOWN]:
        _say(f"  - {warning}")
    _say(f"Restart the app to load it from {Path(a.data_dir).resolve()}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
