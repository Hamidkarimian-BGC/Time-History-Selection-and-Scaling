"""Read a target spectrum pasted from a spreadsheet or typed into the page's table."""

import re

import numpy as np

_SEPARATORS = re.compile(r"[\t,;]+|\s+")
TWO_COLUMNS = 2


def parse_pasted_text(text: str) -> list[list[float]]:
    """Pull (period, Sa) pairs out of text pasted from Excel or a text file.

    Each line's first two numbers are used; lines that don't start with two numbers (headers, notes,
    blank lines) are skipped. Columns may be separated by tabs, commas, semicolons or spaces.

    Args:
        text: The pasted text.

    Returns:
        [period (s), Sa (g)] pairs in the order they appear.
    """
    rows = []
    for line in text.splitlines():
        parts = [p for p in _SEPARATORS.split(line.strip()) if p]
        try:
            values = [float(p) for p in parts[:TWO_COLUMNS]]
        except ValueError:
            continue
        if len(values) == TWO_COLUMNS:
            rows.append(values)
    return rows


def clean_target_rows(rows: list[list[float | None]]) -> tuple[list[list[float]], list[str]]:
    """Sort a target spectrum by period and drop rows that can't be used, saying why.

    A row is dropped when either value is blank or not finite, the period is negative or Sa is not
    positive. When a period appears more than once, the last row given for it is kept.

    Args:
        rows: [period (s), Sa (g)] pairs as entered.

    Returns:
        (rows sorted by period, messages describing what was dropped).
    """
    kept: dict[float, float] = {}
    dropped_invalid, duplicates = 0, 0
    for row in rows:
        period, sa = (list(row) + [None, None])[:TWO_COLUMNS]
        if period is None or sa is None or not (np.isfinite(period) and np.isfinite(sa)) or period < 0 or sa <= 0:
            dropped_invalid += 1
            continue
        duplicates += period in kept
        kept[float(period)] = float(sa)
    messages = []
    if dropped_invalid:
        messages.append(f"{dropped_invalid} row(s) dropped: blank, negative period or Sa not above 0.")
    if duplicates:
        messages.append(f"{duplicates} repeated period(s): the last value given for each was kept.")
    return [[t, kept[t]] for t in sorted(kept)], messages
