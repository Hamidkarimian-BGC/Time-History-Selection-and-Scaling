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

Open http://localhost:8000 and drop PEER NGA `.AT2` files onto the sidebar.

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

## Current features (step 1)

- PEER NGA `.AT2` reader (new and old header formats)
- Elastic response spectra (SD, PSV, PSA) – exact piecewise-linear
  Nigam & Jennings (1969) solution, any damping ratio
- Interactive spectra overlay and acceleration trace

## API

| Method | Path          | Description                                       |
|--------|---------------|---------------------------------------------------|
| GET    | `/api/health` | Engine status and version                          |
| POST   | `/api/record` | Upload `.AT2` (`file`, `damping`) → time history + spectrum |
