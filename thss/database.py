"""Ground-motion databases: pairing horizontal components, computing spectra
and intensity measures once, and holding the results in memory."""

from __future__ import annotations

import json
import pickle
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .intensity import intensity_measures
from .metadata import parse_metadata
from .records import Record, parse_at2
from .spectra import default_periods, pair_spectra

REGIMES = ("crustal", "interface", "intraslab")
CACHE_VERSION = 1
_VERTICAL = re.compile(r"(^|[-_.])(UP|DWN|DN|DOWN|V|Z|VER|VERT|HNZ|BHZ)$", re.IGNORECASE)
_RSN = re.compile(r"RSN\s*(\d+)", re.IGNORECASE)


@dataclass
class PairEntry:
    """A processed horizontal pair (or a lone component if unpaired)."""

    id: str
    h1: str
    h2: str | None
    dt: float
    npts: int
    meta: dict
    spectra: dict           # h1, h2, geomean, rotd50, rotd100 -> PSA (g) on PERIODS
    im: dict                # {"h1": {...}, "h2": {...}}

    def summary(self) -> dict:
        return {"id": self.id, "h1": self.h1, "h2": self.h2, "dt": self.dt,
                "npts": self.npts, **self.meta}


@dataclass
class Database:
    id: str
    name: str
    regime: str
    pairs: list[PairEntry] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    damping: float = 0.05

    def summary(self) -> dict:
        n_meta = sum(1 for p in self.pairs if "mw" in p.meta)
        return {"id": self.id, "name": self.name, "regime": self.regime,
                "n_pairs": len(self.pairs), "n_with_metadata": n_meta,
                "warnings": self.warnings[:50], "n_warnings": len(self.warnings)}


def _is_vertical(stem: str) -> bool:
    return bool(_VERTICAL.search(stem))


def _group_key(stem: str) -> str:
    m = _RSN.search(stem)
    if m:
        return f"RSN{int(m.group(1))}"
    return re.split(r"[-_.](?=[^-_.]*$)", stem)[0]


def _rsn_of(stem: str) -> int | None:
    m = _RSN.search(stem)
    return int(m.group(1)) if m else None


def build_database(
    name: str,
    regime: str,
    files: dict[str, str],
    metadata_text: str | None = None,
    damping: float = 0.05,
    db_id: str | None = None,
) -> Database:
    """Create a database from ``{filename: AT2 text}`` and optional metadata."""
    if regime not in REGIMES:
        raise ValueError(f"Regime must be one of {REGIMES}.")
    db = Database(id=db_id or uuid.uuid4().hex[:10], name=name, regime=regime, damping=damping)

    records: dict[str, Record] = {}
    for fname, text in files.items():
        stem = Path(fname).stem
        try:
            records[stem.upper()] = parse_at2(text, name=stem)
        except ValueError as exc:
            db.warnings.append(f"{fname}: {exc}")

    meta_rows: list[dict] = []
    if metadata_text:
        try:
            meta_rows = parse_metadata(metadata_text)
        except ValueError as exc:
            db.warnings.append(f"metadata: {exc}")

    # 1) pairs defined explicitly by file names in the metadata
    groups: list[tuple[str, str | None, dict]] = []
    used: set[str] = set()
    meta_by_rsn = {m["rsn"]: m for m in meta_rows if "rsn" in m}
    for m in meta_rows:
        if "h1file" in m and "h2file" in m:
            k1, k2 = Path(m["h1file"]).stem.upper(), Path(m["h2file"]).stem.upper()
            if k1 in records and k2 in records:
                groups.append((k1, k2, m))
                used |= {k1, k2}
    # 2) remaining files paired by RSN / file-name stem
    by_key: dict[str, list[str]] = {}
    for k, rec in records.items():
        if k in used or _is_vertical(rec.name):
            continue
        by_key.setdefault(_group_key(rec.name), []).append(k)
    for key, ks in sorted(by_key.items()):
        ks.sort()
        rsn = _rsn_of(records[ks[0]].name)
        meta = dict(meta_by_rsn.get(rsn, {})) if rsn is not None else {}
        if rsn is not None:
            meta.setdefault("rsn", rsn)
        if len(ks) == 2:
            groups.append((ks[0], ks[1], meta))
        else:
            db.warnings.append(f"{key}: found {len(ks)} horizontal file(s); expected 2 "
                               "- used as single components only.")
            for k in ks:
                groups.append((k, None, meta))

    T = default_periods()
    for k1, k2, meta in groups:
        r1 = records[k1]
        r2 = records[k2] if k2 else None
        if r2 is not None and not np.isclose(r1.dt, r2.dt):
            db.warnings.append(f"{r1.name}/{r2.name}: different time steps - skipped.")
            continue
        meta = {k: v for k, v in meta.items() if k not in {"h1file", "h2file", "vfile"}}
        meta.setdefault("event", r1.meta.get("description", "").split(",")[0].strip() or None)
        if r2 is not None:
            spec = pair_spectra(r1.acc, r2.acc, r1.dt, T, damping)
            im = {"h1": intensity_measures(r1.acc, r1.dt),
                  "h2": intensity_measures(r2.acc, r2.dt)}
        else:
            from .spectra import response_spectrum
            sa = response_spectrum(r1.acc, r1.dt, T, damping)["psa"]
            spec = {"h1": sa}
            im = {"h1": intensity_measures(r1.acc, r1.dt)}
        db.pairs.append(PairEntry(
            id=f"{db.id}:{len(db.pairs)}", h1=r1.name, h2=r2.name if r2 else None,
            dt=r1.dt, npts=max(r1.npts, r2.npts if r2 else 0), meta=meta,
            spectra={k: v for k, v in spec.items() if k != "period"}, im=im,
        ))
    return db


class Registry:
    """In-memory store of databases, optionally persisted under ``root``.

    Layout on disk: ``root/<db_id>/database.json`` (+ ``*.AT2``, optional
    ``metadata.csv``) and a ``_processed.pkl`` cache of computed spectra.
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
            files = {p.name: p.read_text(errors="replace")
                     for p in d.iterdir() if p.suffix.lower() == ".at2"}
            meta = d / "metadata.csv"
            db = build_database(info["name"], info["regime"], files,
                                meta.read_text(errors="replace") if meta.exists() else None,
                                db_id=d.name)
            self.dbs[db.id] = db
            cache.write_bytes(pickle.dumps((CACHE_VERSION, db)))

    def add(self, name, regime, files, metadata_text=None) -> Database:
        db = build_database(name, regime, files, metadata_text)
        self.dbs[db.id] = db
        if self.root:
            d = self.root / db.id
            d.mkdir()
            for fname, text in files.items():
                (d / Path(fname).name).write_text(text)
            if metadata_text:
                (d / "metadata.csv").write_text(metadata_text)
            (d / "database.json").write_text(json.dumps({"name": name, "regime": regime}))
            (d / "_processed.pkl").write_bytes(pickle.dumps((CACHE_VERSION, db)))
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
            (self.root / db_id / "database.json").write_text(
                json.dumps({"name": db.name, "regime": db.regime}))
        return db

    def remove(self, db_id):
        self.dbs.pop(db_id)
        if self.root and (self.root / db_id).exists():
            import shutil
            shutil.rmtree(self.root / db_id)
