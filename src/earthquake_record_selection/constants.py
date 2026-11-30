"""Every constant and limit the tool uses, in one place, with units and sources."""

import numpy as np

# ── physical constants and unit conversions ──
STANDARD_GRAVITY_M_PER_S2 = 9.80665  # m/s², standard gravity (3rd CGPM, 1901)
CM_PER_M = 100.0
CM_PER_S2_PER_G = STANDARD_GRAVITY_M_PER_S2 * CM_PER_M  # 980.665 cm/s² (= gal) per g

# ── response spectra ──
DEFAULT_DAMPING_RATIO = 0.05  # fraction of critical damping; 5 % is the usual design value
SPECTRUM_PERIOD_MIN_S = 0.01
SPECTRUM_PERIOD_MAX_S = 10.0
SPECTRUM_PERIOD_COUNT = 200
# Periods (s) every spectrum is computed and stored on: log-spaced from 0.01 s to 10 s.
SPECTRUM_PERIODS_S = np.geomspace(SPECTRUM_PERIOD_MIN_S, SPECTRUM_PERIOD_MAX_S, SPECTRUM_PERIOD_COUNT)
# RotD50 / RotD100: peak response over horizontal rotation angles 0° to 179° in 1° steps (Boore, 2010,
# "Orientation-independent, nongeometric-mean measures of seismic intensity", BSSA 100(4)).
ROTD_ANGLE_STEP_DEG = 1.0
ROTD_ANGLE_RANGE_DEG = 180.0
ROTD_CHUNK_SAMPLES = 256  # time steps evaluated per batch while pruning the RotD search

# ── significant duration (Trifunac and Brady, 1975): fractions of the total Arias intensity ──
HUSID_START = 0.05
HUSID_75 = 0.75
HUSID_95 = 0.95

# ── reading time-series files ──
HEADER_SEARCH_LINES = 80  # the numeric data block must start within this many lines
MAX_TIME_STEP_S = 1.0  # a DT at or above this is treated as a parse error
MIN_SAMPLES_FOR_COUNT_LINE = 2  # a bare "npts dt" line must announce more samples than this
TWO_COLUMNS = 2  # (time, acceleration) files
UNIFORM_STEP_TOLERANCE = 1e-6  # relative spread allowed in the time column of two-column files

# ── reading flatfiles ──
HEADER_SEARCH_ROWS = 200  # the header row must be within this many rows
MIN_PSA_COLUMNS = 5  # fewer period columns than this is not treated as a spectrum
MAX_PSA_PERIOD_S = 20.0
MIN_FINITE_PSA_VALUES = 3  # a flatfile row needs this many valid PSA values to keep its spectrum
MISSING_VALUE_CODE = -999.0  # PEER flatfiles mark missing values with -999
MIN_POINTS_TO_INTERPOLATE = 2

# ── database building ──
PARALLEL_MIN_RECORDS = 20  # below this, records are processed in one process
PARALLEL_CHUNK_SIZE = 8
CACHE_VERSION = 4  # bump when the cached database format changes
TIME_SERIES_EXTENSIONS = (".at2", ".txt", ".acc", ".dat", ".asc")
DEFAULT_RSN_REGEX = r"RSN\s*(\d+)"
MAX_UNZIPPED_BYTES = 1_000_000_000  # 1 GB: largest uploaded .zip contents accepted

# ── tectonic regimes records are grouped by ──
REGIMES = ("crustal", "interface", "intraslab")

# ── selection and scaling ──
DEFAULT_SF_MIN = 0.5
DEFAULT_SF_MAX = 4.0
DEFAULT_MAX_PER_EVENT = 3
N_ALTERNATES = 10  # next-best candidates returned after the selected records
MIN_TARGET_POINTS = 2  # target spectrum points with T > 0 needed to interpolate
SA_FLOOR_G = 1e-12  # guards log(0) for spectra that are exactly zero
RELATIVE_EDGE_TOLERANCE = 1e-9  # period-range edges are compared with this relative tolerance
