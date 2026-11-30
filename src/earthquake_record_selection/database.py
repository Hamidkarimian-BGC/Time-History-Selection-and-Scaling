"""Ground-motion databases.

A database is a list of records. Each record comes from a flatfile row, a pair of horizontal
time-series files, or both:

* flatfile only: metadata and the RotD50 spectrum from the flatfile. Its time series can be
  downloaded later for the records that get selected (``has_time_series`` is False).
* time series: H1, H2, geometric-mean, RotD50 and RotD100 spectra and intensity measures are
  computed here (``has_time_series`` is True).

Every spectrum is stored on ``SPECTRUM_PERIODS_S``, with NaN where it is not available.
"""

import json
import os
import pickle
import re
import shutil
import uuid
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from loguru import logger

from earthquake_record_selection.constants import (
    CACHE_VERSION,
    DEFAULT_DAMPING_RATIO,
    DEFAULT_RSN_REGEX,
    MIN_POINTS_TO_INTERPOLATE,
    PARALLEL_CHUNK_SIZE,
    PARALLEL_MIN_RECORDS,
    REGIMES,
    SPECTRUM_PERIODS_S,
    TIME_SERIES_EXTENSIONS,
)
from earthquake_record_selection.intensity import intensity_measures
from earthquake_record_selection.metadata import Flatfile, parse_flatfile, read_rows, read_rows_path
from earthquake_record_selection.records import parse_record
from earthquake_record_selection.spectra import pair_spectra, response_spectrum

_VERTICAL = re.compile(r"(^|[-_.])(UP|DWN|DN|DOWN|V|Z|VER|VERT|HNZ|BHZ|HHZ)$", re.IGNORECASE)

# Source of one time-series file: its text, or a path to read it from.
Source = str | Path


@dataclass
class DatabaseRecord:
    """One record: a horizontal pair, or a lone component.

    Attributes:
        id: Unique id within the app (``<database id>:<index>``).
        h1: File name (no extension) of the first horizontal component, if known.
        h2: File name of the second horizontal component, if known.
        dt_s: Time step (s) of the time series, None without time series.
        npts: Number of samples, None without time series.
        meta: Metadata from the flatfile (rsn, event, year, station, mw, rrup, vs30, luf, …).
        spectra: Measure (``h1``, ``h2``, ``geomean``, ``rotd50``, ``rotd100``) -> PSA (g) on
            ``SPECTRUM_PERIODS_S``, float32, NaN where not available.
        im: Intensity measures per component (``{"h1": {...}, "h2": {...}}``); empty without time series.
        regime: Tectonic regime from the flatfile; None means the database's default.
        has_time_series: Whether the time series were loaded.
    """

    id: str
    h1: str | None
    h2: str | None
    dt_s: float | None
    npts: int | None
    meta: dict
    spectra: dict
    im: dict
    regime: str | None = None
    has_time_series: bool = False

    def summary(self) -> dict:
        """JSON-friendly description, for the records list."""
        meta = {k: v for k, v in self.meta.items() if not isinstance(v, np.ndarray)}
        return {
            "id": self.id,
            "h1": self.h1,
            "h2": self.h2,
            "dt_s": self.dt_s,
            "npts": self.npts,
            "regime": self.regime,
            "has_time_series": self.has_time_series,
            **meta,
        }


@dataclass
class DatabaseSpec:
    """What a database is called and how its files are read.

    Attributes:
        name: Name shown in the app.
        regime: Default regime for records without a tectonic type in the flatfile.
        regime_map: Flatfile tectonic-type value -> regime.
        rsn_regex: Regex with one group that extracts the RSN from a file name.
        damping: Damping ratio for computed spectra.
    """

    name: str
    regime: str
    regime_map: dict[str, str] | None = None
    rsn_regex: str = DEFAULT_RSN_REGEX
    damping: float = DEFAULT_DAMPING_RATIO

    def __post_init__(self) -> None:
        """Check the regime names.

        Raises:
            ValueError: If a regime is not crustal, interface or intraslab.
        """
        for r in [self.regime, *(self.regime_map or {}).values()]:
            if r not in REGIMES:
                raise ValueError(f"Regime must be one of {', '.join(REGIMES)}; got {r!r}.")


@dataclass
class BuildOptions:
    """How to process the time series.

    Attributes:
        workers: Processes to use (1 = no parallel processing).
        progress: Called with (done, total) as records are processed.
        db_id: Id to give the database (a new one by default).
    """

    workers: int = 1
    progress: Callable[[int, int], None] | None = None
    db_id: str | None = None


@dataclass
class Database:
    """A named collection of records.

    Attributes:
        id: Unique id.
        name: Name shown in the app.
        regime: Default regime for records without one.
        records: The records.
        warnings: Problems found while building it.
        flatfile_report: How the flatfile was read (see ``Flatfile.report``).
        source: For imported databases, where the files live (never copied or changed).
        managed: Built in (listed in the sources file); can't be changed or deleted from the page.
    """

    id: str
    name: str
    regime: str
    records: list[DatabaseRecord] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    flatfile_report: dict | None = None
    source: dict | None = None
    managed: bool = False

    def summary(self) -> dict:
        """Counts and warnings, for the databases table."""
        by_regime: dict[str, int] = {}
        for r in self.records:
            key = r.regime or self.regime
            by_regime[key] = by_regime.get(key, 0) + 1
        return {
            "id": self.id,
            "name": self.name,
            "regime": self.regime,
            "n_records": len(self.records),
            "n_with_metadata": sum(1 for r in self.records if "mw" in r.meta),
            "n_with_time_series": sum(r.has_time_series for r in self.records),
            "n_by_regime": by_regime,
            "managed": self.managed,
            "status": "ready",
            "flatfile": self.flatfile_report,
            "warnings": self.warnings[:50],
            "n_warnings": len(self.warnings),
        }


# ─────────────────────────────────────────────────────────────── helpers
def _is_vertical(stem: str) -> bool:
    return bool(_VERTICAL.search(stem))


def file_stem(name: str) -> str:
    r"""File name without folders and without a time-series extension.

    PEER names contain dots (``RSN6_IMPVALL.I_I-ELC180.AT2``), so only known extensions are removed.

    Args:
        name: A file name or path, with ``/`` or ``\\`` separators.

    Returns:
        The stem.
    """
    base = re.split(r"[\\/]", str(name))[-1]
    for ext in TIME_SERIES_EXTENSIONS:
        if base.lower().endswith(ext):
            return base[: -len(ext)]
    return base


def _group_key(stem: str, rsn_rx: re.Pattern) -> str:
    m = rsn_rx.search(stem)
    return f"RSN{int(m.group(1))}" if m else re.split(r"[-_.](?=[^-_.]*$)", stem)[0]


def _load(src: Source) -> str:
    return src.read_text(errors="replace") if isinstance(src, Path) else src


@dataclass
class _Task:
    """One record's time-series work, sent to a worker process."""

    name1: str
    src1: Source
    name2: str | None
    src2: Source | None
    damping: float


def _process(task: _Task) -> tuple[dict | None, str | None]:
    """Compute spectra and intensity measures for one record (runs in worker processes).

    Returns:
        (result, None) on success, or (None, warning) when a file can't be used.
    """
    try:
        r1 = parse_record(_load(task.src1), name=task.name1)
        r2 = parse_record(_load(task.src2), name=task.name2) if task.src2 is not None else None
        if r2 is not None:
            spec = pair_spectra(r1, r2, SPECTRUM_PERIODS_S, task.damping)
            im = {"h1": intensity_measures(r1.acc_g, r1.dt_s), "h2": intensity_measures(r2.acc_g, r2.dt_s)}
        else:
            spec = {"h1": response_spectrum(r1.acc_g, r1.dt_s, SPECTRUM_PERIODS_S, task.damping)}
            im = {"h1": intensity_measures(r1.acc_g, r1.dt_s)}
    except ValueError as exc:
        return None, f"{task.name1}: {exc}"
    result = {
        "spectra": {k: np.asarray(v, dtype=np.float32) for k, v in spec.items()},
        "im": im,
        "dt_s": r1.dt_s,
        "npts": max(r1.npts, r2.npts if r2 else 0),
        "event": r1.meta.get("description", "").split(",")[0].strip() or None,
        "units_assumed": "units_assumed" in r1.meta or (r2 is not None and "units_assumed" in r2.meta),
    }
    return result, None


def flatfile_spectrum(periods_s: np.ndarray, psa_g: np.ndarray) -> np.ndarray:
    """Log-log interpolate a flatfile PSA row onto ``SPECTRUM_PERIODS_S``.

    Args:
        periods_s: The flatfile's PSA periods (s).
        psa_g: One row's PSA (g), NaN where missing.

    Returns:
        PSA (g) on ``SPECTRUM_PERIODS_S``, NaN outside the flatfile's period range.
    """
    ok = np.isfinite(psa_g) & (psa_g > 0)
    out = np.full(SPECTRUM_PERIODS_S.size, np.nan, dtype=np.float32)
    if ok.sum() < MIN_POINTS_TO_INTERPOLATE:
        return out
    t, s = periods_s[ok], psa_g[ok]
    inside = (SPECTRUM_PERIODS_S >= t.min()) & (SPECTRUM_PERIODS_S <= t.max())
    out[inside] = np.exp(np.interp(np.log(SPECTRUM_PERIODS_S[inside]), np.log(t), np.log(s)))
    return out


# ─────────────────────────────────────────────────────────────── build
@dataclass
class _Plan:
    """A record to create: its flatfile row and the keys of its time-series files."""

    meta: dict
    key1: str | None = None
    key2: str | None = None


class _Builder:
    """Matches flatfile rows to time-series files and builds the database."""

    def __init__(self, spec: DatabaseSpec, files: dict[str, Source], options: BuildOptions) -> None:
        self.spec = spec
        self.options = options
        self.db = Database(id=options.db_id or uuid.uuid4().hex[:10], name=spec.name, regime=spec.regime)
        self.rsn_rx = re.compile(spec.rsn_regex, re.IGNORECASE)
        self.stems = {file_stem(f).upper(): (f, src) for f, src in files.items()}
        self.by_rsn: dict[int, list[str]] = {}
        for key in self.stems:
            m = self.rsn_rx.search(key)
            if m and not _is_vertical(key):
                self.by_rsn.setdefault(int(m.group(1)), []).append(key)

    def _pick_pair(self, keys: list[str], label: str) -> tuple[str, str | None]:
        keys = sorted(keys)
        if len(keys) > 2:  # noqa: PLR2004 - a pair has two horizontal components
            self.db.warnings.append(f"{label}: {len(keys)} horizontal files; the first two are used.")
        return keys[0], (keys[1] if len(keys) > 1 else None)

    def plan(self, flatfile: Flatfile | None) -> list[_Plan]:
        """One plan per flatfile row, then one per group of files no row claimed."""
        plans, used = [], set()
        for row in flatfile.records if flatfile else []:
            p = _Plan(meta=dict(row))
            f1, f2 = row.get("h1file"), row.get("h2file")
            if f1 and f2 and file_stem(f1).upper() in self.stems and file_stem(f2).upper() in self.stems:
                p.key1, p.key2 = file_stem(f1).upper(), file_stem(f2).upper()
            elif row.get("rsn") in self.by_rsn:
                p.key1, p.key2 = self._pick_pair(self.by_rsn[row["rsn"]], f"RSN{row['rsn']}")
            used.update(k for k in (p.key1, p.key2) if k)
            plans.append(p)
        groups: dict[str, list[str]] = {}
        for key in self.stems:
            if key not in used and not _is_vertical(key):
                groups.setdefault(_group_key(key, self.rsn_rx), []).append(key)
        for label, keys in sorted(groups.items()):
            m = self.rsn_rx.search(keys[0])
            if len(keys) == 1:
                self.db.warnings.append(f"{label}: only one horizontal file - used as a single component.")
            key1, key2 = self._pick_pair(keys, label)
            plans.append(_Plan(meta={"rsn": int(m.group(1))} if m else {}, key1=key1, key2=key2))
        return plans

    def process(self, plans: list[_Plan]) -> list[tuple[dict | None, str | None]]:
        """Compute spectra for every plan that has time series, in parallel for big imports."""
        tasks = [
            _Task(
                file_stem(self.stems[p.key1][0]),
                self.stems[p.key1][1],
                file_stem(self.stems[p.key2][0]) if p.key2 else None,
                self.stems[p.key2][1] if p.key2 else None,
                self.spec.damping,
            )
            for p in plans
            if p.key1
        ]
        progress = self.options.progress
        results = []
        if self.options.workers > 1 and len(tasks) > PARALLEL_MIN_RECORDS:
            with ProcessPoolExecutor(max_workers=self.options.workers) as pool:
                for i, res in enumerate(pool.map(_process, tasks, chunksize=PARALLEL_CHUNK_SIZE)):
                    results.append(res)
                    if progress:
                        progress(i + 1, len(tasks))
        else:
            for i, task in enumerate(tasks):
                results.append(_process(task))
                if progress:
                    progress(i + 1, len(tasks))
        return results

    def assemble(self, plans: list[_Plan], results: list, flatfile: Flatfile | None) -> Database:
        """Turn plans and processing results into database records."""
        it = iter(results)
        skipped = 0
        for p in plans:
            meta = p.meta
            psa = meta.pop("psa", None)
            regime = meta.pop("regime", None)
            meta.pop("regime_raw", None)
            h1 = file_stem(self.stems[p.key1][0]) if p.key1 else meta.get("h1file") and file_stem(meta["h1file"])
            h2 = file_stem(self.stems[p.key2][0]) if p.key2 else meta.get("h2file") and file_stem(meta["h2file"])
            for f in ("h1file", "h2file", "vfile"):
                meta.pop(f, None)
            rec = DatabaseRecord(
                id=f"{self.db.id}:{len(self.db.records)}",
                h1=h1 or None,
                h2=h2 or None,
                dt_s=None,
                npts=None,
                meta=meta,
                spectra={},
                im={},
                regime=regime,
            )
            if p.key1:
                result, warning = next(it)
                if warning:
                    self.db.warnings.append(warning)
                if result:
                    rec.spectra, rec.im = result["spectra"], result["im"]
                    rec.dt_s, rec.npts, rec.has_time_series = result["dt_s"], result["npts"], True
                    if result["units_assumed"]:
                        meta["units_assumed"] = "g"
                        self.db.warnings.append(f"{rec.h1}: no units in the file header; assumed to be g.")
                    if not meta.get("event") and result["event"]:
                        meta["event"] = result["event"]
            if psa is not None and flatfile is not None and "rotd50" not in rec.spectra:
                rec.spectra["rotd50"] = flatfile_spectrum(flatfile.periods, psa)
            if rec.spectra:
                self.db.records.append(rec)
            else:
                skipped += 1
        if skipped:
            self.db.warnings.append(
                f"{skipped} flatfile row(s) have neither time series nor spectra and were not added."
            )
        return self.db


def build_database(
    spec: DatabaseSpec,
    files: dict[str, Source],
    flatfile: Flatfile | None = None,
    options: BuildOptions | None = None,
) -> Database:
    """Create a database from time-series files and/or a parsed flatfile.

    Records are matched to files by ``RSN<number>`` in the file name (``spec.rsn_regex``) or by the
    flatfile's H1/H2 file-name columns. Vertical components are ignored.

    Args:
        spec: Name, default regime and how to read the files.
        files: File name -> file text, or a ``Path`` to read lazily.
        flatfile: The parsed flatfile, if there is one.
        options: Parallel processing, progress reporting and the database id.

    Returns:
        The database. Files that can't be read are listed in its warnings.
    """
    builder = _Builder(spec, files, options or BuildOptions())
    if flatfile is not None:
        builder.db.flatfile_report = flatfile.report()
        builder.db.warnings.extend(flatfile.warnings)
    plans = builder.plan(flatfile)
    return builder.assemble(plans, builder.process(plans), flatfile)


@dataclass
class SourceFolders:
    """Where a downloaded database lives on disk.

    Attributes:
        records_dir: Folder searched recursively for time-series files.
        flatfile: Flatfile (.csv or .xlsx).
    """

    records_dir: str | None = None
    flatfile: str | None = None


def import_folder(spec: DatabaseSpec, source: SourceFolders, options: BuildOptions | None = None) -> Database:
    """Index a downloaded database in place (files are never copied or changed).

    Args:
        spec: Name, default regime and how to read the files.
        source: The records folder and/or flatfile.
        options: Parallel processing, progress reporting and the database id.

    Returns:
        The database, with ``source`` recorded so it can be rebuilt.
    """
    files: dict[str, Source] = {}
    if source.records_dir:
        for p in Path(source.records_dir).rglob("*"):
            if p.is_file() and p.suffix.lower() in TIME_SERIES_EXTENSIONS:
                files[p.name] = p
    flatfile = parse_flatfile(read_rows_path(source.flatfile), spec.regime_map) if source.flatfile else None
    db = build_database(spec, files, flatfile, options)
    db.source = {
        "records_dir": str(Path(source.records_dir).resolve()) if source.records_dir else None,
        "flatfile": str(Path(source.flatfile).resolve()) if source.flatfile else None,
        "regime_map": spec.regime_map,
        "rsn_regex": spec.rsn_regex,
    }
    return db


# ─────────────────────────────────────────────────────────────── registry
@dataclass
class Upload:
    """Files uploaded through the app.

    Attributes:
        time_series: File name -> file text.
        metadata: Flatfile contents, if any.
        metadata_filename: The flatfile's original name (to tell Excel from CSV).
    """

    time_series: dict[str, str] = field(default_factory=dict)
    metadata: bytes | None = None
    metadata_filename: str = ""


class Registry:
    """The app's databases, kept in memory and, when ``root`` is set, on disk.

    On disk, ``root/<db id>/database.json`` holds the name, default regime and (for imported databases)
    where the source files live. Uploaded files are stored next to it. ``_processed.pkl`` caches the
    computed spectra so restarts are fast.
    """

    def __init__(self, root: Path | None = None) -> None:
        """Load every database found under ``root``.

        Args:
            root: Folder the databases live in; None keeps them in memory only.
        """
        self.root = Path(root) if root else None
        self.dbs: dict[str, Database] = {}
        if self.root:
            self.root.mkdir(parents=True, exist_ok=True)
            for folder in sorted(p for p in self.root.iterdir() if (p / "database.json").exists()):
                db = self._load(folder)
                if db is not None:
                    self.dbs[db.id] = db

    def _load(self, folder: Path) -> Database | None:
        info = json.loads((folder / "database.json").read_text())
        cache = folder / "_processed.pkl"
        if cache.exists():
            try:
                version, db = pickle.loads(cache.read_bytes())  # noqa: S301 - the app's own cache file
            except (pickle.UnpicklingError, EOFError, AttributeError, ValueError) as exc:
                logger.warning("Rebuilding {}: unreadable cache ({})", folder.name, exc)
            else:
                if version == CACHE_VERSION:
                    db.name, db.regime = info["name"], info["regime"]
                    return db
        if info.get("managed"):
            return None  # built-in: the source loader imports it again in the background
        spec = DatabaseSpec(
            info["name"], info["regime"], info.get("regime_map"), info.get("rsn_regex", DEFAULT_RSN_REGEX)
        )
        if info.get("source"):
            src = info["source"]
            options = BuildOptions(workers=os.cpu_count() or 1, db_id=folder.name)
            db = import_folder(spec, SourceFolders(src.get("records_dir"), src.get("flatfile")), options)
        else:
            files: dict[str, Source] = {
                p.name: p for p in folder.iterdir() if p.suffix.lower() in TIME_SERIES_EXTENSIONS
            }
            meta = next((p for p in folder.iterdir() if p.name.startswith("metadata.")), None)
            flatfile = parse_flatfile(read_rows(meta.read_bytes(), meta.name), spec.regime_map) if meta else None
            db = build_database(spec, files, flatfile, BuildOptions(db_id=folder.name))
        self._save_cache(db)
        return db

    def _save_cache(self, db: Database) -> None:
        if self.root:
            (self.root / db.id / "_processed.pkl").write_bytes(pickle.dumps((CACHE_VERSION, db)))

    def _write_info(self, db: Database, extra: dict | None = None) -> None:
        if not self.root:
            return
        folder = self.root / db.id
        folder.mkdir(exist_ok=True)
        path = folder / "database.json"
        info = json.loads(path.read_text()) if path.exists() else {}
        info.update({"name": db.name, "regime": db.regime, **(extra or {})})
        path.write_text(json.dumps(info, indent=2))

    def add(self, spec: DatabaseSpec, upload: Upload) -> Database:
        """Create a database from uploaded files and store it.

        Args:
            spec: Name, default regime and regime map.
            upload: The uploaded time series and flatfile.

        Returns:
            The new database.
        """
        flatfile = None
        if upload.metadata is not None:
            flatfile = parse_flatfile(read_rows(upload.metadata, upload.metadata_filename), spec.regime_map)
        db = build_database(spec, dict(upload.time_series), flatfile)
        self.dbs[db.id] = db
        if self.root:
            folder = self.root / db.id
            folder.mkdir()
            for fname, text in upload.time_series.items():
                (folder / Path(fname).name).write_text(text)
            if upload.metadata is not None:
                ext = Path(upload.metadata_filename).suffix.lower() or ".csv"
                (folder / f"metadata{ext}").write_bytes(upload.metadata)
            self._write_info(db, {"regime_map": spec.regime_map, "rsn_regex": spec.rsn_regex})
            self._save_cache(db)
        return db

    def add_imported(self, db: Database) -> Database:
        """Store a database built by ``import_folder``.

        Args:
            db: The database.

        Returns:
            The same database.
        """
        self.dbs[db.id] = db
        self._write_info(db, {"source": db.source})
        self._save_cache(db)
        return db

    def replace_managed(self, db: Database) -> None:
        """Store (or replace) a built-in database imported by the source loader.

        Args:
            db: The database, with ``managed`` set.
        """
        self.dbs[db.id] = db
        self._write_info(db, {"source": db.source, "managed": True})
        self._save_cache(db)

    def _check_editable(self, db_id: str) -> None:
        if self.dbs[db_id].managed:
            raise ValueError(f"{self.dbs[db_id].name} is a built-in database; it is set up in the app's sources file.")

    def update(self, db_id: str, name: str | None = None, regime: str | None = None) -> Database:
        """Rename a database or change its default regime.

        Args:
            db_id: The database.
            name: New name, or None to keep it.
            regime: New default regime, or None to keep it.

        Returns:
            The updated database.

        Raises:
            ValueError: If the regime is not crustal, interface or intraslab, or the database is built in.
        """
        self._check_editable(db_id)
        db = self.dbs[db_id]
        if regime is not None:
            if regime not in REGIMES:
                raise ValueError(f"Regime must be one of {', '.join(REGIMES)}.")
            db.regime = regime
        if name is not None:
            db.name = name
        if self.root and (self.root / db_id).exists():
            self._write_info(db)
            self._save_cache(db)
        return db

    def remove(self, db_id: str) -> None:
        """Delete a database from the app. Source files of imported databases are never touched.

        Args:
            db_id: The database.
        """
        self._check_editable(db_id)
        self.dbs.pop(db_id)
        if self.root and (self.root / db_id).exists():
            shutil.rmtree(self.root / db_id)
