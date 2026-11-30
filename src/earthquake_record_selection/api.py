"""The web API and the page. Routes validate input and call the package; they never do maths themselves."""

import io
import os
import zipfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.resources import files
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.staticfiles import StaticFiles
from loguru import logger
from pydantic import BaseModel, Field, ValidationError

from earthquake_record_selection import __version__
from earthquake_record_selection.constants import (
    DEFAULT_MAX_PER_EVENT,
    DEFAULT_SF_MAX,
    DEFAULT_SF_MIN,
    MAX_UNZIPPED_BYTES,
    REGIMES,
)
from earthquake_record_selection.database import DatabaseSpec, Registry, Upload
from earthquake_record_selection.metadata import parse_flatfile, read_rows, regime_from_text
from earthquake_record_selection.selection import (
    CRITERIA,
    MEASURES,
    Criterion,
    ScalingSettings,
    TargetSpectrum,
    select_and_scale,
    suite_statistics,
)
from earthquake_record_selection.sources import SourceLoader, read_sources
from earthquake_record_selection.target import clean_target_rows, parse_pasted_text

STATIC_DIR = str(files("earthquake_record_selection") / "static")
UNPROCESSABLE = 422
NOT_FOUND = 404
TOO_LARGE = 413

DATA_DIR = Path(os.environ.get("RECORD_DATA_DIR", "data"))
registry = Registry(DATA_DIR)
loader = SourceLoader(registry, [])


def _sources_file() -> Path | None:
    """The built-in databases' sources file: $RECORD_SOURCES, else sources.json in the data folder."""
    path = Path(os.environ.get("RECORD_SOURCES", DATA_DIR / "sources.json"))
    return path if path.is_file() else None


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Start loading the built-in databases in the background when the app starts."""
    global loader  # noqa: PLW0603 - one loader per app process
    path = _sources_file()
    if path is not None:
        try:
            loader = SourceLoader(registry, read_sources(path))
        except ValueError as exc:
            logger.error("Built-in databases not loaded: {}", exc)
        else:
            loader.start()
    yield


app = FastAPI(title="Earthquake Record Selection and Scaling", version=__version__, lifespan=lifespan)


def _bad_input(message: str) -> HTTPException:
    return HTTPException(status_code=UNPROCESSABLE, detail=message)


# ───────────────────────────────────────────────────────────── general
@app.get("/api/health")
def health() -> dict[str, str]:
    """Report that the service is up, for IT's hosting checks.

    Returns:
        Status and app version.
    """
    return {"status": "ok", "version": __version__}


@app.get("/api/config")
def config() -> dict:
    """The selection criteria, regimes and mean definitions the page offers.

    Returns:
        ``criteria``, ``regimes`` and ``measures``.
    """
    return {"criteria": CRITERIA, "regimes": list(REGIMES), "measures": MEASURES}


# ─────────────────────────────────────────────────────────── databases
@app.get("/api/databases")
def list_databases() -> list[dict]:
    """Every database the app holds, with built-in ones that are still loading listed first.

    Returns:
        One summary per database (``status`` is ``ready``, ``waiting``, ``loading`` or ``error``).
    """
    pending = loader.pending()
    pending_ids = {p["id"] for p in pending}
    return pending + [db.summary() for db in registry.dbs.values() if db.id not in pending_ids]


def _read_zip(name: str, data: bytes, upload: Upload) -> None:
    """Add a .zip's .AT2 files (and its first .csv/.xlsx, if no flatfile yet) to the upload."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        if sum(i.file_size for i in zf.infolist()) > MAX_UNZIPPED_BYTES:
            raise HTTPException(status_code=TOO_LARGE, detail=f"{name}: the archive is too large when extracted.")
        for info in zf.infolist():
            inner = Path(info.filename).name
            if inner.lower().endswith(".at2"):
                upload.time_series[inner] = zf.read(info).decode(errors="replace")
            elif inner.lower().endswith((".csv", ".xlsx")) and upload.metadata is None:
                upload.metadata, upload.metadata_filename = zf.read(info), inner


def _collect_upload(uploaded: list[UploadFile], metadata: UploadFile | None) -> Upload:
    """Sort uploaded files into time series and a flatfile."""
    upload = Upload()
    if metadata is not None:
        upload.metadata, upload.metadata_filename = metadata.file.read(), metadata.filename or ""
    for f in uploaded:
        name = Path(f.filename or "").name
        data = f.file.read()
        low = name.lower()
        if low.endswith(".zip"):
            try:
                _read_zip(name, data, upload)
            except zipfile.BadZipFile as exc:
                raise _bad_input(f"{name} is not a valid .zip file.") from exc
        elif low.endswith(".at2"):
            upload.time_series[name] = data.decode(errors="replace")
        elif low.endswith((".csv", ".xlsx")) and upload.metadata is None:
            upload.metadata, upload.metadata_filename = data, name
    return upload


class DatabaseForm(BaseModel):
    """Name, default regime and regime map of a new database (sent as one JSON form field)."""

    name: str = "Database"
    regime: Literal["crustal", "interface", "intraslab"]
    regime_map: dict[str, str] | None = None


@app.post("/api/flatfile/inspect")
def inspect_flatfile(metadata: UploadFile = File(...)) -> dict:  # noqa: B008 - FastAPI's form declaration
    """Report how a flatfile will be read before it is uploaded.

    Args:
        metadata: The flatfile (.csv or .xlsx).

    Returns:
        Recognised columns, PSA periods, tectonic-type values and a guessed regime for each.

    Raises:
        HTTPException: 422 when no header row is found.
    """
    try:
        flatfile = parse_flatfile(read_rows(metadata.file.read(), metadata.filename or ""))
    except ValueError as exc:
        raise _bad_input(str(exc)) from exc
    report = flatfile.report()
    report["regime_guess"] = {v: regime_from_text(v) for v in report["regime_values"]}
    return report


@app.post("/api/databases")
def create_database(
    spec: str = Form(...),
    uploaded: list[UploadFile] = File(default=[], alias="files"),  # noqa: B008 - FastAPI's form declaration
    metadata: UploadFile | None = File(None),  # noqa: B008 - FastAPI's form declaration
) -> dict:
    """Create a database from uploaded time series and/or a flatfile.

    Args:
        spec: JSON with ``name``, ``regime`` (default for records without a tectonic type) and an
            optional ``regime_map`` from flatfile tectonic-type values to regimes.
        uploaded: .AT2 files or a PEER .zip.
        metadata: Flatfile (.csv or .xlsx).

    Returns:
        The new database's summary.

    Raises:
        HTTPException: 422 with a plain message for unusable input.
    """
    try:
        form = DatabaseForm.model_validate_json(spec)
    except ValidationError as exc:
        raise _bad_input("Give the database a name and a regime of crustal, interface or intraslab.") from exc
    upload = _collect_upload(uploaded, metadata)
    if not upload.time_series and upload.metadata is None:
        raise _bad_input("Upload time-series files (.AT2 or .zip) and/or a flatfile (.csv or .xlsx).")
    try:
        db = registry.add(DatabaseSpec(form.name.strip() or "Database", form.regime, form.regime_map), upload)
    except ValueError as exc:
        raise _bad_input(str(exc)) from exc
    if not db.records:
        registry.remove(db.id)
        raise _bad_input("No usable records were found. " + "; ".join(db.warnings[:5]))
    logger.info("Added database {} ({} records)", db.id, len(db.records))
    return db.summary()


class DatabaseUpdate(BaseModel):
    """A new name and/or default regime for a database."""

    name: str | None = None
    regime: Literal["crustal", "interface", "intraslab"] | None = None


def _database_or_404(db_id: str) -> None:
    if db_id not in registry.dbs:
        raise HTTPException(status_code=NOT_FOUND, detail="Database not found.")


@app.patch("/api/databases/{db_id}")
def update_database(db_id: str, body: DatabaseUpdate) -> dict:
    """Rename a database or change its default regime.

    Args:
        db_id: The database.
        body: The new values.

    Returns:
        The updated summary.
    """
    _database_or_404(db_id)
    try:
        return registry.update(db_id, body.name, body.regime).summary()
    except ValueError as exc:
        raise _bad_input(str(exc)) from exc


@app.delete("/api/databases/{db_id}")
def delete_database(db_id: str) -> dict[str, str]:
    """Delete a database (source files of imported databases are never touched).

    Args:
        db_id: The database.

    Returns:
        The deleted id.
    """
    _database_or_404(db_id)
    try:
        registry.remove(db_id)
    except ValueError as exc:
        raise _bad_input(str(exc)) from exc
    return {"deleted": db_id}


@app.get("/api/databases/{db_id}/records")
def database_records(db_id: str) -> list[dict]:
    """The records of one database, with their metadata.

    Args:
        db_id: The database.

    Returns:
        One summary per record.
    """
    _database_or_404(db_id)
    return [r.summary() for r in registry.dbs[db_id].records]


# ─────────────────────────────────────────────────────────── selection
class TargetIn(BaseModel):
    """A target spectrum: periods (s) and spectral accelerations (g)."""

    period_s: list[float]
    sa_g: list[float]


class CriterionIn(BaseModel):
    """One selection criterion as the page sends it."""

    key: str
    enabled: bool = False
    target: float | None = None
    min: float | None = None
    max: float | None = None


class SelectRequest(BaseModel):
    """Everything a selection run needs."""

    target: TargetIn
    criteria: list[CriterionIn] = []
    tmin_s: float = Field(gt=0)
    tmax_s: float = Field(gt=0)
    mode: Literal["mean", "single"] = "mean"
    measure: Literal["geomean", "rotd50", "rotd100"] = "geomean"
    n_required: dict[str, int] = {}
    database_ids: list[str] = []
    sf_min: float = DEFAULT_SF_MIN
    sf_max: float = DEFAULT_SF_MAX
    max_per_event: int | None = DEFAULT_MAX_PER_EVENT


@app.post("/api/select")
def select(request: SelectRequest) -> dict:
    """Select and scale records.

    Args:
        request: Target, criteria, scaling settings and the databases to search.

    Returns:
        Per regime: the screening counts, the selected records and alternates with their scale factors.

    Raises:
        HTTPException: 422 with a plain message for an invalid target or settings.
    """
    try:
        target = TargetSpectrum(request.target.period_s, request.target.sa_g)
        settings = ScalingSettings(
            tmin_s=request.tmin_s,
            tmax_s=request.tmax_s,
            mode=request.mode,
            measure=request.measure,
            n_required=request.n_required,
            sf_min=request.sf_min,
            sf_max=request.sf_max,
            max_per_event=request.max_per_event or None,
        )
        criteria = [Criterion(**c.model_dump()) for c in request.criteria]
        dbs = [registry.dbs[i] for i in request.database_ids if i in registry.dbs]
        return select_and_scale(target, criteria, settings, dbs)
    except ValueError as exc:
        raise _bad_input(str(exc)) from exc


class SuiteRequest(BaseModel):
    """The scaled spectra of the records the user has ticked."""

    target: TargetIn
    spectra_g: list[list[float | None]]
    tmin_s: float = Field(gt=0)
    tmax_s: float = Field(gt=0)


@app.post("/api/suite")
def suite(request: SuiteRequest) -> dict:
    """Mean spectrum of the ticked records and its ratio to the target over the period range.

    Args:
        request: Target, scaled spectra and period range.

    Returns:
        See ``suite_statistics``.

    Raises:
        HTTPException: 422 with a plain message for an invalid target or spectra.
    """
    try:
        target = TargetSpectrum(request.target.period_s, request.target.sa_g)
        return suite_statistics(target, request.spectra_g, request.tmin_s, request.tmax_s)
    except ValueError as exc:
        raise _bad_input(str(exc)) from exc


class TargetRowsIn(BaseModel):
    """A target spectrum as pasted text, or as table rows of [period (s), Sa (g)]."""

    text: str | None = None
    rows: list[list[float | None]] | None = None


@app.post("/api/target")
def target_rows(request: TargetRowsIn) -> dict:
    """Read pasted text or table rows into a clean target spectrum.

    Args:
        request: Pasted text, or rows from the page's table.

    Returns:
        ``rows`` sorted by period and ``messages`` about rows that were dropped.

    Raises:
        HTTPException: 422 when pasted text has no (period, Sa) pairs.
    """
    rows = parse_pasted_text(request.text) if request.text is not None else (request.rows or [])
    if request.text is not None and not rows:
        raise _bad_input("No (period, Sa) number pairs were found in the pasted text.")
    cleaned, messages = clean_target_rows(rows)
    return {"rows": cleaned, "messages": messages}


# Mounted last, so the /api routes above take precedence over the page files.
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="page")
