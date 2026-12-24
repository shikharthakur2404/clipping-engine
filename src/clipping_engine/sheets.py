"""Read the hand-edited CSV files in data/, however Excel or Numbers saved them."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterator
from pathlib import Path


def read_rows(csv_path: Path) -> Iterator[tuple[int, dict[str, str]]]:
    """Yield (line number, row) for each row, or nothing if the file does not exist.

    German Excel separates columns with semicolons, and Excel on Windows can save names like "Mád"
    in its own encoding instead of UTF-8.
    """
    if not csv_path.is_file():
        return
    raw = csv_path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    header = text.split("\n", 1)[0]
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=max(",;\t", key=header.count))
    for row in reader:
        yield reader.line_num, {k: (v or "").strip() for k, v in row.items() if k}


def parse_number(text: str) -> float:
    """Read "1.50", "1,50" or "45%". Raises ValueError where a guess could be off by 1000x."""
    value = text.strip(" %$€")
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", value):
        raise ValueError(f"'{text}' could mean two different numbers")
    if re.fullmatch(r"\d+,\d+", value):
        value = value.replace(",", ".")
    return float(value)
