"""FastAPI backend: exposes the THSS engine as a JSON API and serves the web UI."""

from __future__ import annotations

import io
import json
import os
import zipfile
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import thss
from thss.database import REGIMES, Registry
from thss.metadata import parse_flatfile, read_rows, regime_from_text
from thss.selection import CRITERIA, MEASURES, Criterion, ScalingSettings, select_and_scale

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
MAX_UNZIPPED_BYTES = 1_000_000_000

app = FastAPI(title="THSS - Time History Selection & Scaling", version=thss.__version__)
registry = Registry(Path(os.environ.get("THSS_DATA_DIR", ROOT / "data")))


# ---------------------------------------------------------------- general
@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "version": thss.__version__}


@app.get("/api/config")
def config() -> dict:
    return {"criteria": CRITERIA, "regimes": list(REGIMES), "measures": MEASURES}


# -------------------------------------------------------------- databases
@app.get("/api/databases")
def list_databases() -> list[dict]:
    return [db.summary() for db in registry.dbs.values()]


def _collect_uploads(files: list[UploadFile], metadata: UploadFile | None):
    """Return ({name: text} of time series, metadata bytes, metadata filename)."""
    ts: dict[str, str] = {}
    meta_bytes, meta_name = (metadata.file.read(), metadata.filename or "") if metadata else (None, "")
    for f in files:
        name = Path(f.filename or "").name
        data = f.file.read()
        low = name.lower()
        if low.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                if sum(i.file_size for i in zf.infolist()) > MAX_UNZIPPED_BYTES:
                    raise HTTPException(413, f"{name}: archive too large when extracted.")
                for info in zf.infolist():
                    inner = Path(info.filename).name
                    il = inner.lower()
                    if il.endswith(".at2"):
                        ts[inner] = zf.read(info).decode(errors="replace")
                    elif il.endswith((".csv", ".xlsx")) and meta_bytes is None:
                        meta_bytes, meta_name = zf.read(info), inner
        elif low.endswith(".at2"):
            ts[name] = data.decode(errors="replace")
        elif low.endswith((".csv", ".xlsx")) and meta_bytes is None:
            meta_bytes, meta_name = data, name
    return ts, meta_bytes, meta_name


def _regime_map(text: str | None) -> dict[str, str] | None:
    if not text:
        return None
    try:
        m = json.loads(text)
    except json.JSONDecodeError as exc:
        raise HTTPException(422, "regime_map must be JSON, e.g. {\"0\": \"interface\"}.") from exc
    bad = {v for v in m.values() if v not in REGIMES}
    if bad:
        raise HTTPException(422, f"Unknown regime(s) {sorted(bad)} in regime_map.")
    return {str(k): v for k, v in m.items()}


@app.post("/api/flatfile/inspect")
def inspect_flatfile(metadata: UploadFile = File(...)) -> dict:
    """Report how a flatfile will be read: recognised columns, PSA periods
    and the tectonic-type values that need mapping."""
    try:
        ff = parse_flatfile(read_rows(metadata.file.read(), metadata.filename or ""))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    rep = ff.report()
    rep["regime_guess"] = {v: regime_from_text(v) for v in rep["regime_values"]}
    return rep


@app.post("/api/databases")
def create_database(
    name: str = Form(...),
    regime: str = Form(...),
    files: list[UploadFile] = File(default=[]),
    metadata: UploadFile | None = File(None),
    regime_map: str | None = Form(None),
) -> dict:
    if regime not in REGIMES:
        raise HTTPException(422, f"Regime must be one of {list(REGIMES)}.")
    ts, meta_bytes, meta_name = _collect_uploads(files, metadata)
    if not ts and meta_bytes is None:
        raise HTTPException(422, "Upload time-series files (.AT2 / .zip) and/or a flatfile (.csv / .xlsx).")
    db = registry.add(name.strip() or "Database", regime, ts, meta_bytes,
                      metadata_filename=meta_name, regime_map=_regime_map(regime_map))
    if not db.pairs:
        registry.remove(db.id)
        raise HTTPException(422, "No usable records were found. " + "; ".join(db.warnings[:5]))
    return db.summary()


class DatabaseUpdate(BaseModel):
    name: str | None = None
    regime: Literal["crustal", "interface", "intraslab"] | None = None


@app.patch("/api/databases/{db_id}")
def update_database(db_id: str, body: DatabaseUpdate) -> dict:
    if db_id not in registry.dbs:
        raise HTTPException(404, "Database not found.")
    return registry.update(db_id, body.name, body.regime).summary()


@app.delete("/api/databases/{db_id}")
def delete_database(db_id: str) -> dict:
    if db_id not in registry.dbs:
        raise HTTPException(404, "Database not found.")
    registry.remove(db_id)
    return {"deleted": db_id}


@app.get("/api/databases/{db_id}/records")
def database_records(db_id: str) -> list[dict]:
    if db_id not in registry.dbs:
        raise HTTPException(404, "Database not found.")
    return [p.summary() for p in registry.dbs[db_id].pairs]


# -------------------------------------------------------------- selection
class TargetIn(BaseModel):
    periods: list[float]
    sa: list[float]


class CriterionIn(BaseModel):
    key: str
    enabled: bool = False
    target: float | None = None
    min: float | None = None
    max: float | None = None


class DatabaseChoice(BaseModel):
    id: str
    include: bool = True


class SelectRequest(BaseModel):
    target: TargetIn
    criteria: list[CriterionIn] = []
    tmin: float = Field(gt=0)
    tmax: float = Field(gt=0)
    mode: Literal["mean", "single"] = "mean"
    measure: Literal["geomean", "rotd50", "rotd100"] = "geomean"
    n_required: dict[str, int] = {}
    databases: list[DatabaseChoice] = []
    sf_min: float = 0.5
    sf_max: float = 4.0
    max_per_event: int | None = 3


@app.post("/api/select")
def select(req: SelectRequest) -> dict:
    if len(req.target.periods) != len(req.target.sa):
        raise HTTPException(422, "Target periods and Sa must have the same length.")
    dbs = [(registry.dbs[c.id], registry.dbs[c.id].regime)
           for c in req.databases if c.include and c.id in registry.dbs]
    settings = ScalingSettings(
        tmin=req.tmin, tmax=req.tmax, mode=req.mode, measure=req.measure,
        n_required=req.n_required, sf_min=req.sf_min, sf_max=req.sf_max,
        max_per_event=req.max_per_event or None,
    )
    try:
        return select_and_scale(req.target.periods, req.target.sa,
                                [Criterion(**c.model_dump()) for c in req.criteria],
                                settings, dbs)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


# --------------------------------------------------------------- web UI
@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
