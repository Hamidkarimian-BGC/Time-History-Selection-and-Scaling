# Time History Selection & Scaling (THSS)

Web-based interactive tool for developing and scaling earthquake acceleration
time histories for seismic analysis.

## Architecture

```
thss/   Python calculation engine (pure NumPy/SciPy, no UI code)
api/    FastAPI backend – exposes the engine as a JSON API and serves the web UI
web/    Front end – plain HTML/CSS/JavaScript, interactive plots with Plotly.js
tests/  pytest suite (closed-form SDOF checks, parser, API)
```

The browser does the plotting and interaction; all engineering calculations
run in Python on the server. Plotly.js is vendored in `web/vendor/` so the
app needs no external network access when deployed.

## Run locally

```bash
pip install -r requirements-dev.txt
uvicorn api.main:app --reload
```

Open http://localhost:8000.

## Tests

```bash
python -m pytest
```

## Deploy (Docker)

```bash
docker build -t thss .
docker run -p 8000:8000 thss
```

The container listens on `$PORT` (default 8000).

## Workflow

**Tab 1 – Input Parameters**
- Target spectrum: paste two columns (Period, Sa) from Excel or edit the table.
- Selection criteria with *use* tick box, target value and min/max range:
  - Primary: Mw, Rrup, Vs30 (from record metadata)
  - Secondary: PGA, PGV, Arias intensity, D5-75, D5-95, CAV (computed from the
    records). Amplitude-dependent measures are checked on the *scaled* record
    (PGA, PGV, CAV ∝ SF; Ia ∝ SF²).

**Tab 2 – Linear Scaling of H Components**
- Period range of interest, number of records per tectonic regime, scale-factor
  limits, max records per event.
- Mode:
  - *Mean H → scale H1 & H2* (3D): one SF per record fitted to the geometric
    mean, RotD50 or RotD100 spectrum.
  - *Single H component* (2D): each component is a candidate; at most one
    component per record.
- Databases: upload PEER `.AT2` files or a PEER download `.zip`, plus optional
  metadata (PEER `_SearchResults.csv` or a flatfile). Each database is assigned
  to crustal / interface / intraslab.
- Results: selection funnel, interactive plot of scaled spectra vs. target with
  live suite mean, tick boxes to swap in alternates, CSV export.

Scale factors minimise the mean squared log misfit over the period range:
ln SF = mean(ln Sa_target − ln Sa_record); records are ranked by the RMS of the
remaining log residual.

Project inputs auto-save in the browser and can be saved/opened as JSON.

## Data storage

Uploaded databases are stored under `$THSS_DATA_DIR` (default `./data`), one
folder per database with the original files and a cache of computed spectra.
Mount a persistent volume there when deploying.

## API

| Method | Path | Description |
|---|---|---|
| GET | `/api/health` | Engine status and version |
| GET | `/api/config` | Criteria definitions, regimes, mean definitions |
| GET / POST | `/api/databases` | List / upload a database (multipart) |
| PATCH / DELETE | `/api/databases/{id}` | Rename, change regime / delete |
| GET | `/api/databases/{id}/records` | Records and metadata in a database |
| POST | `/api/select` | Run selection and linear scaling |

## Engine verification (tests)

- Response spectra: closed-form step-load peak response (0–20 % damping),
  SciPy `lsim` cross-check, PSA→PGA at short period.
- RotD50/RotD100: analytical identities and brute-force comparison.
- Intensity measures: closed-form results for constant acceleration.
- Selection: exact recovery of a known scale factor, criteria, per-event limits.

## Roadmap

Fling-step option · vertical component · spectral matching · target spectrum
from UHRS including directivity · export of scaled time histories.

## Browser-only demo

`demo/` builds a single self-contained HTML page that runs without the Python
server, for sharing previews. It reuses `web/` unchanged and swaps the API for
`demo/engine.js`, a JavaScript port of the engine, preloaded with synthetic
records (stochastic point-source motions, clearly labelled as synthetic).

```bash
python demo/build_demo.py          # -> demo/dist/thss_demo.html
python demo/verify_engine.py       # checks the JS port against the Python engine
```

The Python package remains the reference implementation.
