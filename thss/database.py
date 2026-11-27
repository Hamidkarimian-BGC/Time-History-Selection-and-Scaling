"""Ground-motion databases.

A database is a list of records.  Each record comes from a flatfile row
and/or a pair of horizontal time-series files:

* flatfile only    -> metadata and RotD50 spectrum from the flatfile; the
                      time series can be downloaded later for the selected
                      records (``has_ts = False``)
* time series      -> H1, H2, geometric mean, RotD50 and RotD100 spectra and
                      intensity measures computed here (``has_ts = True``)

Spectra are stored on ``DEFAULT_PERIODS`` (NaN where not available).
"""

from __future__ import annotations

import json
import os
import pickle
import re
import shutil
import uuid
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .intensity import intensity_measures
from .metadata import Flatfile, parse_flatfile, read_rows, read_rows_path
from .records import parse_record
from .spectra import DEFAULT_PERIODS, pair_spectra, response_spectrum

REGIMES = ("crustal", "interface", "intraslab")
CACHE_VERSION = 2
TS_EXTENSIONS = (".at2", ".txt", ".acc", ".dat", ".asc")
_VERTICAL = re.compile(r"(^|[-_.])(UP|DWN|DN|DOWN|V|Z|VER|VERT|HNZ|BHZ|HHZ)$", re.IGNORECASE)
DEFAULT_RSN_REGEX = r"RSN\s*(\d+)"
_IM_KEYS = ("pga", "pgv", "pgd", "ia", "d575", "d595", "cav")


@dataclass
class PairEntry:
    """One record (a horizontal pair, or a lone component)."""

    id: str
    h1: str | None
    h2: str | None
    dt: float | None
    npts: int | None
    meta: dict
    spectra: dict            # measure -> PSA (g) on DEFAULT_PERIODS (float32, NaN = n/a)
    im: dict                 # {"h1": {...}, "h2": {...}} from time series, else {}
    regime: str | None = None  # from the flatfile; None -> database default
    has_ts: bool = False

    def summary(self) -> dict:
        return {"id": self.id, "h1": self.h1, "h2": self.h2, "dt": self.dt, "npts": self.npts,
                "regime": self.regime, "has_ts": self.has_ts,
                **{k: v for k, v in self.meta.items() if not isinstance(v, np.ndarray)}}


@dataclass
class Database:
    id: str
    name: str
    regime: str               # default regime for records without a classification
    pairs: list[PairEntry] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    damping: float = 0.05
    flatfile_report: dict | None = None
    source: dict | None = None  # where an imported database's files live

    def summary(self) -> dict:
        n_meta = sum(1 for p in self.pairs if "mw" in p.meta)
        by_regime: dict[str, int] = {}
        for p in self.pairs:
            r = p.regime or self.regime
            by_regime[r] = by_regime.get(r, 0) + 1
        return {"id": self.id, "name": self.name, "regime": self.regime,
                "n_pairs": len(self.pairs), "n_with_metadata": n_meta,
                "n_with_ts": sum(p.has_ts for p in self.pairs),
                "n_by_regime": by_regime,
                "has_record_regimes": any(p.regime for p in self.pairs),
                "flatfile": self.flatfile_report,
                "warnings": self.warnings[:50], "n_warnings": len(self.warnings)}


# ---------------------------------------------------------------- helpers
def _is_vertical(stem: str) -> bool:
    return bool(_VERTICAL.search(stem))


def _stem(name: str) -> str:
    """File name without folders and without a time-series extension.
    (PEER names contain dots, e.g. RSN6_IMPVALL.I_I-ELC180.AT2, so only known
    extensions are removed.)"""
    base = re.split(r"[\\/]", str(name))[-1]
    for ext in TS_EXTENSIONS:
        if base.lower().endswith(ext):
            return base[: -len(ext)]
    return base


def _group_key(stem: str, rsn_rx: re.Pattern) -> str:
    m = rsn_rx.search(stem)
    if m:
        return f"RSN{int(m.group(1))}"
    return re.split(r"[-_.](?=[^-_.]*$)", stem)[0]


def _load(src) -> str:
    return Path(src).read_text(errors="replace") if isinstance(src, Path) else src


def _process(task):
    """Compute spectra and IMs for one record (runs in worker processes)."""
    key1, src1, key2, src2, damping = task
    try:
        r1 = parse_record(_load(src1), name=key1)
        r2 = parse_record(_load(src2), name=key2) if src2 is not None else None
    except ValueError as exc:
        return None, f"{key1}: {exc}"
    if r2 is not None and not np.isclose(r1.dt, r2.dt):
        return None, f"{r1.name}/{r2.name}: different time steps - skipped."
    if r2 is not None:
        spec = pair_spectra(r1.acc, r2.acc, r1.dt, DEFAULT_PERIODS, damping)
        spec.pop("period")
        im = {"h1": intensity_measures(r1.acc, r1.dt), "h2": intensity_measures(r2.acc, r2.dt)}
    else:
        spec = {"h1": response_spectrum(r1.acc, r1.dt, DEFAULT_PERIODS, damping)["psa"]}
        im = {"h1": intensity_measures(r1.acc, r1.dt)}
    spec = {k: np.asarray(v, dtype=np.float32) for k, v in spec.items()}
    event = r1.meta.get("description", "").split(",")[0].strip() or None
    units = "assumed g" if "units_assumed" in r1.meta else None
    return {"spec": spec, "im": im, "dt": r1.dt, "npts": max(r1.npts, r2.npts if r2 else 0),
            "event": event, "units": units}, None


def _flatfile_spectrum(ff: Flatfile, psa: np.ndarray) -> np.ndarray:
    """Log-log interpolate a flatfile PSA row onto DEFAULT_PERIODS."""
    ok = np.isfinite(psa) & (psa > 0)
    out = np.full(DEFAULT_PERIODS.size, np.nan, dtype=np.float32)
    if ok.sum() < 2:
        return out
    T, S = ff.periods[ok], psa[ok]
    inside = (DEFAULT_PERIODS >= T.min()) & (DEFAULT_PERIODS <= T.max())
    out[inside] = np.exp(np.interp(np.log(DEFAULT_PERIODS[inside]), np.log(T), np.log(S)))
    return out


# ----------------------------------------------------------------- build
def build_database(
    name: str,
    regime: str,
    files: dict[str, str | Path],
    metadata: str | bytes | Flatfile | None = None,
    damping: float = 0.05,
    db_id: str | None = None,
    regime_map: dict[str, str] | None = None,
    rsn_regex: str = DEFAULT_RSN_REGEX,
    workers: int = 1,
    metadata_filename: str = "",
    progress=None,
) -> Database:
    """Create a database.

    ``files`` maps file names to their text or to a ``Path`` (read lazily).
    ``metadata`` is a flatfile (CSV text, Excel/CSV bytes, or parsed ``Flatfile``).
    Records are matched to files by RSN in the file name (``rsn_regex``) or by
    the H1/H2 file-name columns of the flatfile.
    """
    if regime not in REGIMES:
        raise ValueError(f"Regime must be one of {REGIMES}.")
    db = Database(id=db_id or uuid.uuid4().hex[:10], name=name, regime=regime, damping=damping)
    rsn_rx = re.compile(rsn_regex, re.IGNORECASE)

    ff: Flatfile | None = None
    if isinstance(metadata, Flatfile):
        ff = metadata
    elif metadata:
        try:
            ff = parse_flatfile(read_rows(metadata, metadata_filename), regime_map)
        except ValueError as exc:
            db.warnings.append(f"metadata: {exc}")
    if ff is not None:
        db.flatfile_report = ff.report()
        db.warnings.extend(ff.warnings)

    # index time-series files (horizontal only)
    stems = {_stem(f).upper(): (f, src) for f, src in files.items()}
    by_rsn: dict[int, list[str]] = {}
    for k in stems:
        if _is_vertical(k):
            continue
        m = rsn_rx.search(k)
        if m:
            by_rsn.setdefault(int(m.group(1)), []).append(k)
    used: set[str] = set()

    def pick_pair(keys: list[str], label: str) -> tuple[str, str | None]:
        keys = sorted(keys)
        if len(keys) > 2:
            db.warnings.append(f"{label}: {len(keys)} horizontal files; the first two are used.")
        return keys[0], (keys[1] if len(keys) > 1 else None)

    # 1) one record per flatfile row
    plan: list[tuple[dict, str | None, str | None]] = []  # (meta, key1, key2)
    for rec in (ff.records if ff else []):
        meta = dict(rec)
        k1 = k2 = None
        f1, f2 = meta.get("h1file"), meta.get("h2file")
        if f1 and f2 and _stem(f1).upper() in stems and _stem(f2).upper() in stems:
            k1, k2 = _stem(f1).upper(), _stem(f2).upper()
        elif meta.get("rsn") in by_rsn:
            k1, k2 = pick_pair(by_rsn[meta["rsn"]], f"RSN{meta['rsn']}")
        for k in (k1, k2):
            if k:
                used.add(k)
        plan.append((meta, k1, k2))

    # 2) files that no flatfile row claimed
    groups: dict[str, list[str]] = {}
    for k in stems:
        if k not in used and not _is_vertical(k):
            groups.setdefault(_group_key(k, rsn_rx), []).append(k)
    for gk, ks in sorted(groups.items()):
        m = rsn_rx.search(ks[0])
        meta = {"rsn": int(m.group(1))} if m else {}
        if len(ks) == 1:
            db.warnings.append(f"{gk}: only one horizontal file - used as a single component.")
        k1, k2 = pick_pair(ks, gk)
        plan.append((meta, k1, k2))

    # 3) process time series (in parallel for big imports)
    tasks = [(_stem(stems[k1][0]), stems[k1][1],
              _stem(stems[k2][0]) if k2 else None, stems[k2][1] if k2 else None, damping)
             for _, k1, k2 in plan if k1]
    results = []
    if workers > 1 and len(tasks) > 20:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            for i, res in enumerate(ex.map(_process, tasks, chunksize=8)):
                results.append(res)
                if progress:
                    progress(i + 1, len(tasks))
    else:
        for i, t in enumerate(tasks):
            results.append(_process(t))
            if progress:
                progress(i + 1, len(tasks))
    it = iter(results)
    skipped = 0

    for meta, k1, k2 in plan:
        psa = meta.pop("psa", None)
        reg = meta.pop("regime", None)
        meta.pop("regime_raw", None)
        h1name = _stem(stems[k1][0]) if k1 else _stem(meta["h1file"]) if meta.get("h1file") else None
        h2name = _stem(stems[k2][0]) if k2 else _stem(meta["h2file"]) if meta.get("h2file") else None
        for f in ("h1file", "h2file", "vfile"):
            meta.pop(f, None)
        entry = PairEntry(id=f"{db.id}:{len(db.pairs)}", h1=h1name, h2=h2name, dt=None, npts=None,
                          meta=meta, spectra={}, im={}, regime=reg)
        if k1:
            res, warn = next(it)
            if warn:
                db.warnings.append(warn)
            if res:
                entry.spectra, entry.im = res["spec"], res["im"]
                entry.dt, entry.npts, entry.has_ts = res["dt"], res["npts"], True
                if res["units"]:
                    meta["units"] = res["units"]
                if not meta.get("event") and res["event"]:
                    meta["event"] = res["event"]
        if psa is not None and "rotd50" not in entry.spectra:
            entry.spectra["rotd50"] = _flatfile_spectrum(ff, psa)
        if entry.spectra or entry.has_ts:
            db.pairs.append(entry)
        else:
            skipped += 1
    if skipped:
        db.warnings.append(f"{skipped} flatfile row(s) have neither time series nor spectra "
                           "and were not added.")
    return db


# --------------------------------------------------------------- registry
class Registry:
    """In-memory store of databases, optionally persisted under ``root``.

    ``root/<db_id>/database.json`` holds the name, default regime and (for
    imported databases) where the source files live; uploaded files are
    stored in the same folder.  ``_processed.pkl`` caches computed spectra.
    """

    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else None
        self.dbs: dict[str, Database] = {}
        if self.root:
            self.root.mkdir(parents=True, exist_ok=True)
            self._load_all()

    def _load_all(self):
        for d in sorted(p for p in self.root.iterdir() if p.is_dir()):
            info_path = d / "database.json"
            if not info_path.exists():
                continue
            info = json.loads(info_path.read_text())
            cache = d / "_processed.pkl"
            if cache.exists():
                try:
                    ver, db = pickle.loads(cache.read_bytes())
                    if ver == CACHE_VERSION:
                        db.name, db.regime = info["name"], info["regime"]
                        self.dbs[db.id] = db
                        continue
                except Exception:  # noqa: BLE001 - rebuild on any cache problem
                    pass
            src = info.get("source")
            if src:
                db = import_folder(info["name"], info["regime"], src.get("records_dir"),
                                   src.get("flatfile"), regime_map=src.get("regime_map"),
                                   rsn_regex=src.get("rsn_regex", DEFAULT_RSN_REGEX),
                                   db_id=d.name, workers=os.cpu_count() or 1)
            else:
                files = {p.name: p for p in d.iterdir() if p.suffix.lower() in TS_EXTENSIONS}
                meta = next((p for p in d.iterdir() if p.name.startswith("metadata.")), None)
                db = build_database(info["name"], info["regime"], files,
                                    meta.read_bytes() if meta else None,
                                    metadata_filename=meta.name if meta else "",
                                    regime_map=info.get("regime_map"), db_id=d.name)
            self.dbs[db.id] = db
            self._save_cache(db)

    def _save_cache(self, db: Database):
        if self.root:
            (self.root / db.id / "_processed.pkl").write_bytes(pickle.dumps((CACHE_VERSION, db)))

    def _write_info(self, db: Database, extra: dict | None = None):
        if not self.root:
            return
        d = self.root / db.id
        d.mkdir(exist_ok=True)
        info = {"name": db.name, "regime": db.regime}
        old = d / "database.json"
        if old.exists():
            info = {**json.loads(old.read_text()), **info}
        info.update(extra or {})
        old.write_text(json.dumps(info, indent=2))

    def add(self, name, regime, files, metadata=None, metadata_filename="",
            regime_map=None) -> Database:
        db = build_database(name, regime, files, metadata, regime_map=regime_map,
                            metadata_filename=metadata_filename)
        self.dbs[db.id] = db
        if self.root:
            d = self.root / db.id
            d.mkdir()
            for fname, text in files.items():
                (d / Path(fname).name).write_text(_load(text))
            if metadata:
                ext = Path(metadata_filename).suffix.lower() or ".csv"
                data = metadata if isinstance(metadata, bytes) else metadata.encode()
                (d / f"metadata{ext}").write_bytes(data)
            self._write_info(db, {"regime_map": regime_map} if regime_map else None)
            self._save_cache(db)
        return db

    def add_imported(self, db: Database) -> Database:
        self.dbs[db.id] = db
        self._write_info(db, {"source": db.source})
        self._save_cache(db)
        return db

    def update(self, db_id, name=None, regime=None) -> Database:
        db = self.dbs[db_id]
        if regime is not None:
            if regime not in REGIMES:
                raise ValueError(f"Regime must be one of {REGIMES}.")
            db.regime = regime
        if name is not None:
            db.name = name
        if self.root and (self.root / db_id).exists():
            self._write_info(db)
        return db

    def remove(self, db_id):
        self.dbs.pop(db_id)
        if self.root and (self.root / db_id).exists():
            shutil.rmtree(self.root / db_id)  # imported source files are never touched


# ----------------------------------------------------------------- import
def import_folder(name: str, regime: str, records_dir: str | None, flatfile: str | None,
                  regime_map: dict[str, str] | None = None, rsn_regex: str = DEFAULT_RSN_REGEX,
                  db_id: str | None = None, workers: int = 1, progress=None) -> Database:
    """Index a downloaded database (records folder and/or flatfile) in place."""
    files: dict[str, Path] = {}
    if records_dir:
        for p in Path(records_dir).rglob("*"):
            if p.is_file() and p.suffix.lower() in TS_EXTENSIONS:
                files[p.name] = p
    ff = parse_flatfile(read_rows_path(flatfile), regime_map) if flatfile else None
    db = build_database(name, regime, files, ff, db_id=db_id, regime_map=regime_map,
                        rsn_regex=rsn_regex, workers=workers, progress=progress)
    db.source = {"records_dir": str(Path(records_dir).resolve()) if records_dir else None,
                 "flatfile": str(Path(flatfile).resolve()) if flatfile else None,
                 "regime_map": regime_map, "rsn_regex": rsn_regex}
    return db
