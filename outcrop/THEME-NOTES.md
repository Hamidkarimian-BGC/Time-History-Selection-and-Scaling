# Theme notes

## What changed for the Outcrop look

- The page uses **outcrop-ui 0.2.3** (pinned) from `https://outcrop.bgcengineering.ca/kit/ui/0.2.3/`:
  `<outcrop-header>` and `<outcrop-footer>` are the only header and footer, and the header's Night / Golden hour
  switch is the only theme switch. The app's own title bar and theme button were removed.
- Tab title is `Earthquake Record Selection and Scaling · Outcrop`; the favicon is the Outcrop mark.
- Colours, fonts (Inter, Archivo, JetBrains Mono), cards, buttons, form fields, tables, badges and alerts all come
  from outcrop-ui's `--oc-*` variables and `.oc-*` classes. `static/app.css` only arranges them (grid, spacing,
  table widths). One primary button: **Run selection and scaling**.
- The two steps are tabs drawn with outcrop-ui's segmented switch (`.oc-seg`), with `role="tab"` for screen readers.
- Charts (Plotly) read their colours from the theme variables and redraw on the `outcrop-theme` event:
  surface-coloured background, faint grid, left-aligned title, text in the text colours.
  - Target: series colour 1. Suite mean: series colour 2, dashed.
  - Individual records share one muted colour with one legend entry ("Scaled records (n)"), because a suite can have
    more than six records and Outcrop's chart rules say never to cycle series colours. Hovering a line names the record.
  - No dual axes and no colour maps.
- Messages are `.oc-alert`s with a word ("Error:", "Warning:", "Done:") as well as colour.

No calculation, data handling or result changed with the restyle. Calculations that used to run in the page
(the suite mean and its ratio to the target, and reading a pasted target spectrum) moved to the Python package with
tests, so the page only collects input and shows what the API returns.

## How to run it

```bash
uv sync
uv run uvicorn earthquake_record_selection.api:app --reload
```

Then open <http://127.0.0.1:8000>. With Docker:

```bash
docker build -t earthquake-record-selection .
docker run -p 8000:8000 -v earthquake-records:/data earthquake-record-selection
```

| Setting | Value |
|---|---|
| Port | 8000 |
| `RECORD_DATA_DIR` | Folder for databases and their processed-spectra cache. `/data` in the container (a volume); `./data` locally. Mount persistent storage here. |
| Health check | `GET /api/health` |

**Built-in databases:** NGA-West2 and NGA-Sub are listed in `/data/sources.json` (example in
`deploy/sources.example.json`) with their flatfiles copied to `/data/sources/`. The app loads them in the
background at start and caches them; see "Built-in databases" in the README. `RECORD_SOURCES` can point to the
sources file elsewhere.

## Compromises and notes for IT

- **Plotly** (basic build 2.35.2) is served from the app itself (`static/vendor/`), not a CDN, so the version is
  pinned with the code.
- **outcrop-ui** is loaded from `outcrop.bgcengineering.ca`, as the kit asks. The browser must be able to reach it;
  fonts come from Google Fonts through outcrop-ui.
- The header asks `/.auth/me` for the signed-in person. That route comes from Azure sign-in, so it returns 404 when
  the app runs locally; the header then shows no name.
- Uploaded databases are written to `RECORD_DATA_DIR` and are shared by everyone who uses the app.
- Screenshots were taken at 1600 × 1000 (device scale 1.25, so 2000 × 1250 PNG) in the Night theme, with synthetic
  sample records generated for the purpose. No real or client data is shown.
