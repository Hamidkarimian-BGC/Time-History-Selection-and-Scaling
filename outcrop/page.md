## What it does

Dynamic analyses of slopes, dams, foundations and structures need a suite of earthquake acceleration records whose spectra match a target spectrum over the periods that matter. Finding suitable records in large databases and scaling them by hand in spreadsheets is slow and hard to check.

This tool searches ground-motion databases for records that meet your criteria, scales each one to your target spectrum, and ranks them by how well they fit. NGA-West2 (crustal) and NGA-Sub (interface and intraslab) are built in, using their RotD50 flatfiles, and you can add records you upload yourself.

Each record's scale factor minimises the log misfit between its spectrum and the target over your period range. You can tick records in and out and see the suite mean and its ratio to the target update straight away.

## Who it's for

- Geotechnical and civil engineers preparing input motions for 2D or 3D dynamic analysis
- Engineers who need crustal, interface and intraslab records for sites near subduction zones
- Anyone who wants a quick, documented first selection before detailed record processing

## How to use it

1. Click **Open app** and sign in with your BGC account.
2. On **Input parameters**, paste your target spectrum from Excel (period in seconds, Sa in g) or type it into the table.
3. Tick the selection criteria the records must meet (for example magnitude, rupture distance, Vs30 or significant duration) and enter their ranges.
4. On **Linear scaling of H components**, set the period range, how many records you need for each regime, and the scale-factor limits.
5. Choose the scaling mode: mean horizontal spectrum with H1 and H2 scaled together (3D), or a single component (2D). For 3D, choose the mean definition: geometric mean, RotD50 or RotD100.
6. Tick the databases to search. NGA-West2 and NGA-Sub are built in. To add your own, choose a flatfile and/or record files, check the recognised columns and map any tectonic-type codes, then press **Upload and process**.
7. Press **Run selection and scaling**. Review the screening counts, the chart and the table, and tick records in or out.
8. Use **Export table (CSV)** to keep the selection and scale factors, and **Copy RSN list** to download any records you still need from PEER.

## Inputs and outputs

| You provide | You get back |
|---|---|
| A target spectrum: period (s) and Sa (g), pasted or typed | The selected records for each regime, ranked by misfit, plus up to 10 alternates |
| Selection criteria with ranges: Mw, Rrup (km), Vs30 (m/s), PGA (g), PGV (cm/s), Arias intensity (m/s), D5-75 and D5-95 (s), CAV (g·s) | Each record's scale factor, log misfit and scaled intensity measures |
| Period range, number of records per regime, scale-factor limits, records per event | Counts of how many candidates failed each check |
| Databases: flatfiles (.csv, .xlsx) and records (PEER .AT2 files or the PEER .zip) | The suite mean spectrum and its lowest and highest ratio to the target over the period range |
| | A CSV of the selection and a list of RSNs to download |

## Limits and known issues

> **Check every selection.** The tool screens and scales records; it does not check compliance with ASCE 7, NBCC or any other code. Review the records, the suite mean and the code's requirements yourself before using the motions.

- Scaling is linear (one factor per record). Spectral matching, vertical components and fling-step records are not covered yet.
- The tool does not write scaled time histories. Multiply each record by its scale factor in your analysis software.
- One target spectrum is used for all regimes in a run.
- The target value in each criterion is for reference only; records are filtered by the minimum and maximum, and ranked by spectral misfit.
- Records known only from a flatfile have the flatfile's RotD50 spectrum. Select them with the RotD50 mean definition, then download their time series; the geometric mean, RotD100 and the 2D mode need the records themselves.
- Records are excluded when the longest period of interest is beyond their usable period (1 / lowest usable frequency, when the flatfile gives it).
- The built-in databases come from their flatfiles, so their records have RotD50 spectra only until you download the time series. Choose RotD50 as the mean definition to search them.
- Record files whose header names no units are read as g, and a warning is shown.
- Databases you upload are stored on the app's server and can be seen by everyone who uses the tool. Don't upload client-confidential records.

## Getting help

Contact the tool owner, Hamid Karimian, through Outcrop.

## What's new

- **0.1.0** (2026-11-27): First release on Outcrop.
