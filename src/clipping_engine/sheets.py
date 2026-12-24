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


METRIC_COLUMNS = (
    "week,platform,account_handle,campaign,clip_title,post_url,views,eligible_views,payout_usd,"
    "hook_type,notes"
)


_FORMULA = ("=", "+", "-", "@")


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
        yield reader.line_num, {k: _value((v or "").strip()) for k, v in row.items() if k}


def _cell(value: str, separator: str) -> str:
    """Stop Excel from running text that came from a video or website as a formula."""
    value = " ".join(value.split())
    if value[:1] in _FORMULA:
        return "'" + value
    # German Excel starts a new cell at every semicolon, even in a file separated by commas.
    value = re.sub(r";(?=[\s\"]*[=+@-])", ",", value)
    # A sheet with semicolons belongs to an Excel that writes 1,50 and would read 1.50 as a date.
    return value.replace(".", ",") if separator == ";" and re.fullmatch(r"\d+\.\d+", value) else value


def _value(cell: str) -> str:
    """Undo what _cell did to a formula."""
    return cell[1:] if cell[:1] == "'" and cell[1:2] in _FORMULA else cell


def save_row(
    csv_path: Path, values: dict[str, str], key: str = "", columns: str = CAMPAIGN_COLUMNS
) -> None:
    """Add a row, or update the row whose ``key`` column already holds the same value.

    Everything else in the file stays as it is. Values for columns it does not have are dropped.
    """
    if not csv_path.is_file() or not csv_path.stat().st_size:
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        csv_path.write_text(columns + "\n", encoding="utf-8")
    text, encoding, separator = _open_sheet(csv_path)
    newline = "\r\n" if "\r\n" in text else "\n"
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=separator))
    names = [name.strip() for name in rows[0]]
    cells = {name: _cell(value, separator) for name, value in values.items()}

    def write(some: list[list[str]]) -> bytes:
        out = io.StringIO(newline="")
        csv.writer(out, delimiter=separator, lineterminator=newline).writerows(some)
        return out.getvalue().encode("utf-8" if encoding == "utf-8-sig" else encoding, "replace")

    at = names.index(key) if key in names else -1
    old = next((r for r in rows[1:] if 0 <= at < len(r) and r[at].strip() == cells[key]), None)
    if old is None:
        gap = b"" if text.endswith("\n") else newline.encode()
        with csv_path.open("ab") as fh:
            fh.write(gap + write([[cells.get(name, "") for name in names]]))
        return
    old += [""] * (len(names) - len(old))
    old[: len(names)] = [cells.get(name, cell) for name, cell in zip(names, old)]
    # Write a full copy first, so a crash cannot leave half a file.
    mark = b"\xef\xbb\xbf" if csv_path.read_bytes().startswith(b"\xef\xbb\xbf") else b""
    copy = csv_path.with_suffix(".tmp")
    copy.write_bytes(mark + write(rows))
    copy.replace(csv_path)


def parse_number(text: str) -> float:
    """Read "1.50", "1,50" or "45%". Raises ValueError where a guess could be off by 1000x."""
    value = text.strip(" %$€")
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", value):
        raise ValueError(f"'{text}' could mean two different numbers")
    if re.fullmatch(r"\d+,\d+", value):
        value = value.replace(",", ".")
    return float(value)
