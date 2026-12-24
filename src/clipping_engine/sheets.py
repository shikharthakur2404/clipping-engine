"""Read the hand-edited CSV files in data/, however Excel or Numbers saved them."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterator
from pathlib import Path

CAMPAIGN_COLUMNS = (
    "platform,creator_or_brand,niche,cpm_usd,min_views,clip_cap_usd,pool_remaining_pct,"
    "source_url_or_path,brief_rules,min_sec,max_sec,required_hashtags,credit_note,campaign_url,status"
)


def _open_sheet(csv_path: Path) -> tuple[str, str, str]:
    """Return the file's text, encoding and column separator.

    German Excel separates columns with semicolons, and Excel on Windows can save names like "Mád"
    in its own encoding instead of UTF-8.
    """
    raw = csv_path.read_bytes()
    encoding = "utf-8-sig"
    try:
        text = raw.decode(encoding)
    except UnicodeDecodeError:
        encoding = "cp1252"
        text = raw.decode(encoding, errors="replace")
    header = text.split("\n", 1)[0]
    return text, encoding, max(",;\t", key=header.count)


def read_rows(csv_path: Path) -> Iterator[tuple[int, dict[str, str]]]:
    """Yield (line number, row) for each row, or nothing if the file does not exist."""
    if not csv_path.is_file():
        return
    text, _encoding, separator = _open_sheet(csv_path)
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=separator)
    for row in reader:
        yield reader.line_num, {k: (v or "").strip() for k, v in row.items() if k}


def add_row(csv_path: Path, values: dict[str, str]) -> None:
    """Append one campaign without touching what is already in the file.

    Values for columns the file does not have are dropped.
    """
    if not csv_path.is_file():
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        csv_path.write_text(CAMPAIGN_COLUMNS + "\n", encoding="utf-8")
    text, encoding, separator = _open_sheet(csv_path)
    newline = "\r\n" if "\r\n" in text else "\n"
    columns = next(csv.reader(io.StringIO(text, newline=""), delimiter=separator))
    line = io.StringIO(newline="")
    csv.writer(line, delimiter=separator, lineterminator=newline).writerow(
        [values.get(column.strip(), "") for column in columns]
    )
    gap = "" if text.endswith("\n") else newline
    # Plain utf-8 here: utf-8-sig would write a second byte-order mark into the middle.
    encoding = "utf-8" if encoding == "utf-8-sig" else encoding
    with csv_path.open("ab") as fh:
        fh.write((gap + line.getvalue()).encode(encoding, errors="replace"))


def parse_number(text: str) -> float:
    """Read "1.50", "1,50" or "45%". Raises ValueError where a guess could be off by 1000x."""
    value = text.strip(" %$€")
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", value):
        raise ValueError(f"'{text}' could mean two different numbers")
    if re.fullmatch(r"\d+,\d+", value):
        value = value.replace(",", ".")
    return float(value)
