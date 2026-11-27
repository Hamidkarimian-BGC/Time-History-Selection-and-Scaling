"""Synthetic ground-motion records and PEER-style metadata, for tests only (no real data)."""

import numpy as np

from tests.conftest import make_at2

DURATION_S = 20.0


def synthetic_motion(seed: int, dt_s: float = 0.01, freq_hz: float = 2.0, pga_g: float = 0.3) -> np.ndarray:
    """20 s of filtered white noise in a build-up/decay envelope, scaled to a given PGA.

    Args:
        seed: Random seed.
        dt_s: Time step (s).
        freq_hz: Rough dominant frequency (Hz).
        pga_g: Peak acceleration (g).

    Returns:
        Acceleration (g).
    """
    rng = np.random.default_rng(seed)
    t = np.arange(0, DURATION_S, dt_s)
    envelope = (t / 3) ** 2 * np.exp(-t / 3)
    n = max(1, int(1 / (freq_hz * dt_s)))
    a = np.convolve(rng.normal(size=t.size), np.ones(n) / n, "same") * envelope
    return a * pga_g / np.abs(a).max()


def synthetic_database(n_records: int = 8, dt_s: float = 0.01) -> tuple[dict[str, str], str]:
    """Horizontal pairs and verticals in PEER naming, plus a PEER-style search-results CSV.

    Record i has RSN 100+i, Mw 5.5+0.25i, Rrup 12+8i km, Vs30 250+40i m/s; three records per event.

    Args:
        n_records: Number of records.
        dt_s: Time step (s).

    Returns:
        ({file name: AT2 text}, metadata CSV text).
    """
    files, rows = {}, []
    for i in range(n_records):
        rsn, f0 = 100 + i, 0.6 + 0.4 * i
        h1 = synthetic_motion(2 * i, dt_s, freq_hz=f0, pga_g=0.15 + 0.05 * i)
        h2 = synthetic_motion(2 * i + 1, dt_s, freq_hz=f0 * 1.1, pga_g=0.12 + 0.05 * i)
        v = 0.5 * synthetic_motion(99 + i, dt_s, freq_hz=3 * f0)
        stem = f"RSN{rsn}_EVT{i // 3}_STA{i}"
        files[f"{stem}000.AT2"] = make_at2(h1, dt_s)
        files[f"{stem}090.AT2"] = make_at2(h2, dt_s)
        files[f"{stem}-UP.AT2"] = make_at2(v, dt_s)
        rows.append(
            [str(i + 1), str(rsn), f'"Event {i // 3}"', "2000", f'"Station {i}"', f"{5.5 + 0.25 * i:.2f}", "Reverse",
             f"{10 + 8 * i:.1f}", f"{12 + 8 * i:.1f}", f"{250 + 40 * i:.0f}", f"{stem}000.AT2", f"{stem}090.AT2",
             f"{stem}-UP.AT2"]
        )  # fmt: skip
    header = [" Result ID", " Record Sequence Number", " Earthquake Name", " Year", " Station Name", " Magnitude",
              " Mechanism", " Rjb (km)", " Rrup (km)", " Vs30 (m/sec)", " Horizontal-1 Acc. Filename",
              " Horizontal-2 Acc. Filename", " Vertical Acc. Filename"]  # fmt: skip
    csv = ["PEER Ground Motion Database - search results", "", ",".join(header), *(",".join(r) for r in rows)]
    csv += ["", "Some other table,with,columns"]
    return files, "\n".join(csv) + "\n"
