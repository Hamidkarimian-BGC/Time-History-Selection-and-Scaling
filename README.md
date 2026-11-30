# Earthquake Record Selection and Scaling

Finds earthquake acceleration records in ground-motion databases (NGA-West2, NGA-Sub or your own records) that meet
your selection criteria, and linearly scales their horizontal components to a target spectrum for 2D or 3D dynamic
analysis.

This app follows the Outcrop FastAPI + JS starter: a Python package does every calculation and has tests, a FastAPI
server exposes it, and a plain JavaScript page in the Outcrop frame collects input and shows the results.

## Run it

You need [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pytest
uv run uvicorn earthquake_record_selection.api:app --reload
```

Then open <http://127.0.0.1:8000>. Databases are kept in `./data` (set `RECORD_DATA_DIR` to change it).
With Docker: `docker build -t earthquake-record-selection .` then
`docker run -p 8000:8000 -v earthquake-records:/data earthquake-record-selection`.

## Where things go

| File | What it holds |
|---|---|
| `src/earthquake_record_selection/records.py` | Reading time-series files (PEER .AT2 layouts, units converted to g) |
| `src/earthquake_record_selection/spectra.py` | Response spectra: Nigam and Jennings (1969) exact solution; geometric mean, RotD50, RotD100 |
| `src/earthquake_record_selection/intensity.py` | PGA, PGV, PGD, Arias intensity, significant durations, CAV |
| `src/earthquake_record_selection/metadata.py` | Reading flatfiles (CSV and Excel) and PEER search results |
| `src/earthquake_record_selection/database.py` | Building databases: matching flatfile rows to record files, caching spectra |
| `src/earthquake_record_selection/selection.py` | Screening, scale factors, ranking, suite mean and ratio to target |
| `src/earthquake_record_selection/target.py` | Reading a pasted or typed target spectrum |
| `src/earthquake_record_selection/importer.py` | The `earthquake-record-import` command for whole databases |
| `src/earthquake_record_selection/sources.py` | Built-in databases listed in a sources file, loaded in the background |
| `deploy/sources.example.json` | Example sources file for NGA-West2 and NGA-Sub |
| `src/earthquake_record_selection/constants.py` | Every constant and limit, with units and sources |
| `src/earthquake_record_selection/api.py` | The web routes. They validate input and call the package. |
| `src/earthquake_record_selection/static/` | The page. JavaScript collects input, calls the API and shows the result. It never calculates. |
| `tests/` | Tests with small synthetic inputs whose answers are known. Never client data. |
| `outcrop.yaml`, `outcrop/` | The Outcrop catalog card, page, screenshots and theme notes |
| `Dockerfile` | How IT runs the app |

## How it works

**Spectra.** 5 %-damped pseudo-spectral acceleration on 200 log-spaced periods from 0.01 s to 10 s, using the exact
piecewise-linear solution of Nigam and Jennings (1969). RotD50 and RotD100 follow Boore (2010): the median and
maximum over rotation angles 0° to 179° in 1° steps.

**Scaling.** For each candidate, ln SF = mean(ln Sa_target − ln Sa_record) over the period range (Tmin, the spectrum
periods inside the range, and Tmax), which minimises the squared log misfit. Candidates are ranked by the RMS of the
log residual left after scaling.

- *3D (mean H):* one factor per record, fitted to the geometric mean, RotD50 or RotD100 of H1 and H2, and applied to
  both components.
- *2D (single H):* each component is a candidate; at most one component per record is used.

**Screening,** in this order, counting the first check a candidate fails: H1/H2 pair present, spectrum available,
usable period (1 / lowest usable frequency) at least Tmax, unscaled criteria (Mw, Rrup, Vs30, durations),
scale-factor limits, scaled criteria (PGA, PGV and CAV × SF; Arias intensity × SF²). Then at most *n* records per
earthquake.

## Built-in databases (set up once by IT)

NGA-West2 and NGA-Sub are meant to be always available, so users don't upload anything. The databases
need a PEER login to download and must not be redistributed, so they are never put in this repository.

1. Copy the flatfiles into the app's storage (the `/data` volume), e.g. `/data/sources/`:
   - `NGA_West2_Flatfile_RotD50_d005_public_version.xlsx` (RotD50, 5 % damping)
   - `NGAsub_MegaFlatfile_RotD50_050_R211022_public.xlsx`
2. Copy `deploy/sources.example.json` to `/data/sources.json` and check the paths. (Or point
   `RECORD_SOURCES` at another file.)
3. Fill in the NGA-Sub `regime_map` with the meaning of its tectonic-type codes, e.g.
   `{"0": "interface", "1": "intraslab"}`. Check the codes first: run
   `earthquake-record-import --name NGA-Sub --regime interface --flatfile <file> --inspect` and the NGA-Sub
   documentation. **Without a map, every NGA-Sub record without a recognisable text value is treated as
   interface.**
4. Restart the app. It loads the databases in the background (a few minutes the first time; the page shows
   "Loading…") and caches them in `/data`, so later restarts are quick. Changing a file path or the
   `regime_map` re-imports that database.

Built-in databases are marked "Built in" in the page and can't be changed or deleted there. Each entry can also
have `records_dir` (a folder of downloaded .AT2 files) and `rsn_regex`.

## Loading NGA-West2 and NGA-Sub

The databases need a free PEER login to download and must not be redistributed, so the app indexes copies kept
in BGC's own storage. Source files are read in place and never copied or changed.

```bash
# See how a flatfile is read: recognised columns and tectonic-type codes. Imports nothing.
uv run earthquake-record-import --name "NGA-Sub" --regime interface --flatfile NGAsub_flatfile.csv --inspect

# NGA-West2, flatfile only: select from the flatfile's RotD50 spectra, download records later
uv run earthquake-record-import --name "NGA-West2" --regime crustal --flatfile NGA_West2_flatfile.xlsx

# NGA-Sub with its records, mapping tectonic-type codes (check them in the NGA-Sub documentation)
uv run earthquake-record-import --name "NGA-Sub" --regime interface --flatfile NGAsub_flatfile.csv \
    --records /data/ngasub --regime-map 0=interface 1=intraslab
```

Records are matched to files by `RSN<number>` in the file name (`--rsn-regex` to change it) or by the flatfile's
H1/H2 file-name columns. Column names are matched flexibly (case, spacing, punctuation and units are ignored).
**The NGA-Sub column names and codes have not yet been checked against the released files:** run `--inspect` on
the real flatfile first. Smaller sets can be added in the app.

## Tests and checks

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run vulture src tests
```

The tests check the engine against known answers: closed-form SDOF step response (0 to 20 % damping), SciPy's
`lsim`, PSA → PGA at short period, RotD identities and a brute-force RotD search, closed-form intensity measures,
exact recovery of a known scale factor, and suite statistics for records at known multiples of the target.

## Python version

Python 3.15, the newest release; NumPy and SciPy publish wheels for it. `requires-python`, `.python-version` and the
Dockerfile's `FROM` are kept on the same version.

## Building with an AI agent

Point it at `AGENTS.md`.
