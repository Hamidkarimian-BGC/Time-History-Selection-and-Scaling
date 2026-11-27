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

## Loading NGA-West2 and NGA-Sub

The databases need a (free) PEER login to download and must not be
redistributed, so the app indexes copies kept in BGC's own storage.

**1. Inspect the flatfile** – shows which columns were recognised and the
tectonic-type codes it uses:

```bash
python -m thss.importer --name "NGA-Sub" --regime interface --flatfile NGAsub_flatfile.csv --inspect
```

**2. Import** (source files are read in place, never copied or changed):

```bash
# NGA-West2: flatfile only - select from flatfile RotD50 spectra, download records later
python -m thss.importer --name "NGA-West2" --regime crustal --flatfile NGA_West2_flatfile.xlsx

# NGA-West2 with downloaded PEER .AT2 files
python -m thss.importer --name "NGA-West2" --regime crustal --flatfile NGA_West2_flatfile.xlsx --records /data/ngaw2

# NGA-Sub: map the flatfile's tectonic-type codes (check the NGA-Sub documentation)
python -m thss.importer --name "NGA-Sub" --regime interface --flatfile NGAsub_flatfile.csv \
    --records /data/ngasub --regime-map 0=interface 1=intraslab
```

Smaller sets can also be added in the app (*Add database*): the flatfile is
inspected on selection and its tectonic-type values can be mapped there.

**How records are used**

- Each flatfile row is a record. Records are matched to time-series files by
  `RSN<number>` in the file name (`--rsn-regex` to change) or by the flatfile's
  H1/H2 file-name columns.
- Records without time series use the flatfile RotD50 spectrum, so they can
  be selected with *Mean definition = RotD50*; *Copy RSN list* gives the RSNs
  to download from PEER. Geometric mean, RotD100 and the 2D mode need time series.
- Each record's regime comes from the flatfile's tectonic-type column; the
  database's regime is the default for records without one.
- Records are excluded when T<sub>max</sub> exceeds the usable period 1/LUF
  (lowest usable frequency from the flatfile).
- Time-series units are read from the header (g, cm/s², gal, m/s²) and
  converted to g; files without units are assumed to be in g and flagged.

Column names are matched flexibly (case, spacing, punctuation and units
ignored). The NGA-Sub column names and codes have **not yet been checked
against the real files** – run `--inspect` on the actual flatfile first.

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
| POST | `/api/flatfile/inspect` | Report recognised flatfile columns and tectonic-type values |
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
