"""Reading a pasted or typed target spectrum."""

from earthquake_record_selection.target import clean_target_rows, parse_pasted_text


def test_parse_excel_paste_skips_header_and_notes() -> None:
    """Tab, comma and space separated pairs are read; headers and text lines are skipped."""
    text = "Period (s)\tSa (g)\n0\t0.40\n0.1,0.82\n0.2 0.95  extra\nnote: from UHS\n\n1.0;0.5\n"
    assert parse_pasted_text(text) == [[0.0, 0.4], [0.1, 0.82], [0.2, 0.95], [1.0, 0.5]]


def test_clean_sorts_drops_and_deduplicates() -> None:
    """Rows are sorted; blanks, negative periods and non-positive Sa are dropped; the last duplicate wins."""
    rows, messages = clean_target_rows([[1.0, 0.5], [0.1, 0.8], [None, 0.3], [-0.1, 0.3], [0.5, 0.0], [1.0, 0.45]])
    assert rows == [[0.1, 0.8], [1.0, 0.45]]
    assert len(messages) == 2 and "3 row(s) dropped" in messages[0] and "1 repeated" in messages[1]


def test_clean_keeps_pga_row() -> None:
    """A T = 0 row (the PGA) is kept."""
    assert clean_target_rows([[0.0, 0.4], [0.2, 0.9]]) == ([[0.0, 0.4], [0.2, 0.9]], [])
