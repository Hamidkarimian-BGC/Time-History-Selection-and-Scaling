"""Synthetic ground-motion records and PEER-style metadata for tests/demos."""

import numpy as np

from tests.conftest import make_at2


def synthetic_motion(seed, dt=0.01, dur=20.0, f0=2.0, pga=0.3):
    rng = np.random.default_rng(seed)
    t = np.arange(0, dur, dt)
    env = (t / 3) ** 2 * np.exp(-t / 3)
    n = max(1, int(1 / (f0 * dt)))
    a = np.convolve(rng.normal(size=t.size), np.ones(n) / n, "same") * env
    return a * pga / np.abs(a).max()


def synthetic_database(n_records=8, dt=0.01, seed0=0):
    """Return ({filename: text}, metadata_csv_text)."""
    files, rows = {}, []
    for i in range(n_records):
        rsn = 100 + i
        f0 = 0.6 + 0.4 * i
        h1 = synthetic_motion(seed0 + 2 * i, dt, f0=f0, pga=0.15 + 0.05 * i)
        h2 = synthetic_motion(seed0 + 2 * i + 1, dt, f0=f0 * 1.1, pga=0.12 + 0.05 * i)
        v = 0.5 * synthetic_motion(seed0 + 99 + i, dt, f0=3 * f0)
        stem = f"RSN{rsn}_EVT{i // 3}_STA{i}"
        files[f"{stem}000.AT2"] = make_at2(h1, dt)
        files[f"{stem}090.AT2"] = make_at2(h2, dt)
        files[f"{stem}-UP.AT2"] = make_at2(v, dt)
        rows.append([str(i + 1), str(rsn), f'"Event {i // 3}"', "2000", f'"Station {i}"',
                     f"{5.5 + 0.25 * i:.2f}", "Reverse", f"{10 + 8 * i:.1f}",
                     f"{12 + 8 * i:.1f}", f"{250 + 40 * i:.0f}",
                     f"{stem}000.AT2", f"{stem}090.AT2", f"{stem}-UP.AT2"])
    header = [" Result ID", " Record Sequence Number", " Earthquake Name", " Year",
              " Station Name", " Magnitude", " Mechanism", " Rjb (km)", " Rrup (km)",
              " Vs30 (m/sec)", " Horizontal-1 Acc. Filename", " Horizontal-2 Acc. Filename",
              " Vertical Acc. Filename"]
    csv = ["PEER Ground Motion Database - search results", "", ",".join(header)]
    csv += [",".join(r) for r in rows]
    csv += ["", "Some other table,with,columns"]
    return files, "\n".join(csv) + "\n"
