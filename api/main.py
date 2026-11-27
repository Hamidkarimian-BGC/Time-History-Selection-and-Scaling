"""FastAPI backend: exposes the THSS engine as a JSON API and serves the web UI."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import thss
from thss.spectra import default_periods

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
MAX_PLOT_POINTS = 20000

app = FastAPI(title="THSS - Time History Selection & Scaling", version=thss.__version__)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "version": thss.__version__}


def _decimate(t: np.ndarray, a: np.ndarray) -> tuple[list, list]:
    step = max(1, int(np.ceil(t.size / MAX_PLOT_POINTS)))
    return t[::step].round(5).tolist(), a[::step].tolist()


@app.post("/api/record")
async def analyse_record(
    file: UploadFile = File(...),
    damping: float = Form(0.05),
) -> dict:
    """Parse an uploaded PEER .AT2 file; return its time history and spectrum."""
    if not 0.0 <= damping < 1.0:
        raise HTTPException(422, "Damping ratio must be in [0, 1).")
    text = (await file.read()).decode(errors="replace")
    name = Path(file.filename or "record").stem
    try:
        rec = thss.parse_at2(text, name=name)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    spec = thss.response_spectrum(rec.acc, rec.dt, default_periods(), damping)
    t, a = _decimate(rec.time, rec.acc)
    return {
        "name": rec.name,
        "dt": rec.dt,
        "npts": rec.npts,
        "duration": rec.duration,
        "pga": rec.pga,
        "meta": rec.meta,
        "time": t,
        "acc": a,
        "spectrum": {
            "damping": damping,
            "period": spec["period"].tolist(),
            "psa": spec["psa"].tolist(),
        },
    }


@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
