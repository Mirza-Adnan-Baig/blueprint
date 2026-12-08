"""
The File Doctor.

Turns any uploaded file into one standard shape before anything else
touches it:

  tables      named pandas DataFrames, each with a short description
              (sheet or pages, the heading above it)
  sections    the document's text in reading order, split at headings,
              each with its page numbers
  metadata    file name, page count, OCR use, warnings

Nothing downstream needs to know what the source file type was.

Routing:

  .xlsx .xlsm .xls        pandas. Every sheet is split into its separate
  .csv .tsv               tables (blocks separated by empty rows), each with
                          its own header row and the title lines above it.
  .pdf                    Docling: layout analysis finds headings, text and
  .png .jpg .tif ...      tables, including tables without ruling lines.
  .docx .pptx             Scanned pages and photos are read with OCR (Apple's
  .txt .md                own text recognition on a Mac). No AI model reads
                          the numbers: they come from the file's text layer
                          or from OCR.

Tables that continue over several PDF pages are joined back into one
table: a header repeated at the top of each page is dropped, and a
continuation page's first row is kept as data. Every PDF table row records
the page it came from in a `source_page` column, so answers can say where
a number is.

Rows like "Summe", "Gesamt" or "Zwischensumme" are kept but marked in an
`is_total_row` column, so a sum over the table doesn't count them twice.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import pymupdf

import config
from cell_split import flatten_lines, split_group_line, split_two_values
from german import looks_like_identifier, to_numeric_german_aware
from table_check import cell_text, digit_count, is_long_number, notice_summary, profile_table, storable

logger = logging.getLogger("pipeline")

SPREADSHEET_SUFFIXES = {".xlsx", ".xlsm", ".xls"}
CSV_SUFFIXES = {".csv", ".tsv"}
PDF_SUFFIXES = {".pdf"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif", ".heic"}
OFFICE_SUFFIXES = {".docx", ".pptx"}
TEXT_SUFFIXES = {".txt", ".md"}
SUPPORTED_SUFFIXES = SPREADSHEET_SUFFIXES | CSV_SUFFIXES | PDF_SUFFIXES | IMAGE_SUFFIXES | OFFICE_SUFFIXES | TEXT_SUFFIXES

# Old Office formats need LibreOffice, which isn't installed. The user gets
# a clear message asking for the modern format instead.
OLD_OFFICE_SUFFIXES = {".doc", ".ppt", ".ods", ".odt", ".rtf", ".numbers", ".pages"}

MIN_TEXT_CHARS_PER_PAGE = 40
SECTION_MAX_CHARS = 3000

_NUMBER_LIKE = re.compile(r"^[-+]?[\d.,\s ]+(€|%|EUR)?$", re.IGNORECASE)
_TOTAL_ROW = re.compile(
    r"^\s*(summe|gesamtsumme|gesamt|zwischensumme|endsumme|total|subtotal|übertrag|uebertrag|"
    r"summe netto|summe brutto|rechnungsbetrag|gesamtbetrag)\b",
    re.IGNORECASE,
)


# Column names that mean "identifier": numbers in them are never summed or
# reformatted (Artikelnr, Art.-Nr., Kundennummer, EAN, PLZ, IBAN, ID ...).
_IDENTIFIER_NAME = re.compile(
    r"(nr\b|nr\.|nummer|number|\bno\b|\bid\b|ean|gtin|sku|plz|postleitzahl|iban|bic|code\b|artikel(?!.*(menge|preis)))",
    re.IGNORECASE,
)


class IngestError(Exception):
    """A file that can't be read, with a code the API turns into a clear
    message for the user: password, too_big, too_many_pages, empty,
    unsupported, old_format, broken."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail


@dataclass
class IngestResult:
    source_type: str  # spreadsheet | csv | pdf | scan | image | office | text
    tables: dict[str, pd.DataFrame] = field(default_factory=dict)
    table_info: dict[str, dict] = field(default_factory=dict)
    sections: list[dict] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)


def ingest_file(path: str | Path) -> IngestResult:
    path = Path(path)
    suffix = path.suffix.lower()
    size_mb = path.stat().st_size / 1024**2
    if size_mb == 0:
        raise IngestError("empty", "the file is empty")
    if size_mb > config.MAX_UPLOAD_MB:
        raise IngestError("too_big", f"{size_mb:.0f} MB (limit {config.MAX_UPLOAD_MB:g} MB)")
    if suffix in OLD_OFFICE_SUFFIXES:
        raise IngestError("old_format", suffix)
    if suffix not in SUPPORTED_SUFFIXES:
        raise IngestError("unsupported", suffix or "(no extension)")

    if suffix in SPREADSHEET_SUFFIXES:
        result = _ingest_spreadsheet(path)
    elif suffix in CSV_SUFFIXES:
        result = _ingest_csv(path)
    elif suffix in TEXT_SUFFIXES and suffix == ".txt":
        result = _ingest_plain_text(path)
    else:
        result = _ingest_with_docling(path)

    result.metadata.setdefault("file_name", path.name)
    result.metadata.setdefault("warnings", [])
    _collect_notices(result)
    if not result.tables and not any(s["content"].strip() for s in result.sections):
        raise IngestError("empty", "no text or tables found")
    return result


def _collect_notices(result: IngestResult) -> None:
    """All table notices in one list (each with its table), plus a short
    English line per notice in the warnings the model sees."""
    notices = list(result.metadata.get("notices") or [])
    several = len(result.tables) > 1
    for name, info in result.table_info.items():
        for notice in info.get("notices", []):
            label = f" ({info.get('where') or name})" if several else ""
            notices.append({**notice, "table": name, "table_label": label})
    result.metadata["notices"] = notices
    result.metadata["warnings"] = list(result.metadata.get("warnings") or []) + [notice_summary(n) for n in notices]


# --- Tables: shared cleaning ---------------------------------------------------

def _unique_columns(names: list) -> list[str]:
    """Blank headers get a position name, duplicates get a suffix. Merged
    header cells produce exactly these, and duplicate column names break
    both pandas and DuckDB."""
    result: list[str] = []
    seen: set[str] = set()
    for i, raw in enumerate(names):
        text = "" if raw is None or (isinstance(raw, float) and np.isnan(raw)) else " ".join(str(raw).split())
        if text in ("", "None", "nan", "NaN") or re.fullmatch(r"\d+", text) and str(raw) == str(i):
            text = f"column_{i + 1}"
        name, n = text, 1
        while name.lower() in seen:
            n += 1
            name = f"{text}_{n}"
        seen.add(name.lower())
        result.append(name)
    return result


def _blank(value) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and np.isnan(value):
        return True
    return isinstance(value, str) and not value.strip()


def _mark_total_rows(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    data_cols = [c for c in df.columns if c != "source_page"]
    flags = df[data_cols].apply(
        lambda row: any(isinstance(v, str) and _TOTAL_ROW.match(v) for v in row), axis=1
    ).astype(bool)
    # A last row that is mostly empty and holds only a number or two, under
    # rows that are well filled, is a total line whose label got lost
    # (common in PDFs, where "Summe" sits outside the table's columns).
    if len(df) >= 4 and len(data_cols) >= 3:
        filled = df[data_cols].notna().sum(axis=1)
        last = df.index[-1]
        body_median = filled.iloc[:-1].median()
        if filled[last] <= max(2, body_median / 2) and body_median >= 3:
            flags[last] = True
    if flags.any():
        df = df.copy()
        df["is_total_row"] = flags.astype(bool)
    return df


def _to_numbers(df: pd.DataFrame, col: str) -> tuple[pd.DataFrame, list[dict], list]:
    """Turn a text column into numbers when nearly every cell is one.

    Cells that aren't numbers ("n.v.", "-", a serial number) are not thrown
    away: they move to a companion column "<name>_text" in the same row,
    so sums work on the numbers and nothing from the file is lost. Returns
    the table, notices about long numbers, and the rows they are in."""
    series = df[col]
    if not (pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)):
        return df, [], []
    filled = series[series.map(lambda v: not _blank(v))]
    if filled.empty or filled.map(lambda v: isinstance(v, (bool, np.bool_))).all():
        return df, [], []  # nothing to convert, or a yes/no column (stays yes/no, not 1/0)
    long_cells = series.map(is_long_number)
    converted = to_numeric_german_aware(series.where(~long_cells))
    ok = converted[filled.index].notna()
    # A text column ("Beschreibung") must not be wiped out: only convert
    # when nearly every filled cell really is a number.
    if ok.mean() < 0.9:
        return df, [], []
    df = df.copy()
    df[col] = converted
    leftover = filled.index[~ok.to_numpy()]
    if len(leftover) == 0:
        return df, [], []
    text_col = f"{col}_text"
    n = 2
    while text_col in df.columns:
        text_col = f"{col}_text_{n}"
        n += 1
    df.insert(df.columns.get_loc(col) + 1, text_col, pd.Series([None] * len(df), index=df.index, dtype=object))
    df.loc[leftover, text_col] = [cell_text(v) for v in filled[leftover]]
    long_rows = [i for i in leftover if long_cells[i]]
    notices = []
    if long_rows:
        notices.append({
            "kind": "long_number", "column": col, "count": len(long_rows),
            "digits": max(digit_count(series[i]) for i in long_rows),
        })
    return df, notices, long_rows


def _clean_table(
    df: pd.DataFrame, rows: list | None = None, group_name: str | None = None, flatten: bool = False,
) -> tuple[pd.DataFrame, list | None, list[dict]]:
    """Tidy one table without losing a value. Returns the table, the sheet
    row number of each of its rows (when known) and notices for the user.

    Every step works on one column and is allowed to fail: a column it
    can't tidy simply stays as it was. One odd cell must never stop a file.

    group_name: also split a short group line off the first column (PDF
    tables, cell_split.py). flatten: join the lines of multi-line cells
    afterwards (PDF cells keep their line breaks only for these splits)."""
    df = df.copy()
    df.columns = _unique_columns(list(df.columns))
    df.index = list(rows) if rows is not None else list(range(len(df)))
    for col in df.columns:
        if pd.api.types.is_object_dtype(df[col]) or pd.api.types.is_string_dtype(df[col]):
            df[col] = df[col].map(lambda v: np.nan if isinstance(v, str) and not v.strip() else v)
    df = df.dropna(how="all")
    df = df[[c for c in df.columns if c == "source_page" or df[c].notna().any()]]
    if df.empty:
        return df.reset_index(drop=True), [] if rows is not None else None, []
    # Two values in one cell ("2 St. 33,10 €") become two columns before any
    # number is read; a short group line on top of a PDF cell its own column.
    for col in [c for c in df.columns if c != "source_page"]:
        try:
            df = split_two_values(df, col)
        except Exception as e:
            logger.warning("two-value check skipped for column %r: %s", col, e)
    if group_name and len(df.columns):
        try:
            df = split_group_line(df, df.columns[0], group_name)
        except Exception as e:
            logger.warning("group line check skipped: %s", e)
    if flatten:
        for col in df.columns:
            if pd.api.types.is_object_dtype(df[col]) or pd.api.types.is_string_dtype(df[col]):
                df[col] = df[col].map(flatten_lines)
    # Numbers longer than 15 digits (serial and SIM numbers) become text
    # first, digit for digit: as numbers they would lose their last digits.
    for col in df.columns:
        if col == "source_page":
            continue
        try:
            if df[col].map(is_long_number).any():
                df[col] = df[col].map(lambda v: cell_text(v) if is_long_number(v) else v).astype(object)
        except Exception as e:
            logger.warning("long number check skipped for column %r: %s", col, e)
    # Mark "Summe" rows first: the label may sit in a number column, and
    # number conversion would move it out of that column.
    try:
        df = _mark_total_rows(df)
    except Exception as e:
        logger.warning("total row check skipped: %s", e)

    notices: list[dict] = []
    for col in [c for c in df.columns if c not in ("source_page", "is_total_row")]:
        try:
            if _IDENTIFIER_NAME.search(str(col)) or looks_like_identifier(df[col]):
                continue
            df, found, long_rows = _to_numbers(df, col)
            for notice in found:
                notice["where"] = _where_text(df, long_rows, rows is not None)
            notices += found
        except Exception as e:
            logger.warning("number conversion skipped for column %r: %s", col, e)

    for col in df.columns:
        if col in ("source_page", "is_total_row"):
            continue
        try:
            if _IDENTIFIER_NAME.search(str(col)):
                # Excel stored the article number as a number: show it as text
                # without ".0", it is never summed.
                if df[col].map(lambda v: not _blank(v) and not isinstance(v, str)).any():
                    df[col] = df[col].map(lambda v: None if _blank(v) else cell_text(v)).astype(object)
            elif pd.api.types.is_float_dtype(df[col]) and df[col].notna().any():
                values = df[col].dropna()
                if np.isfinite(values).all() and values.abs().max() < 2**53 and values.map(float.is_integer).all():
                    df[col] = df[col].astype("Int64")
        except Exception as e:
            logger.warning("number tidying skipped for column %r: %s", col, e)

    df = storable(df)
    kept_rows = list(df.index) if rows is not None else None
    return df.reset_index(drop=True), kept_rows, notices


def _where_text(df: pd.DataFrame, index: list, has_rows: bool) -> str:
    if not index:
        return ""
    if has_rows:
        shown = ", ".join(str(r) for r in index[:3])
        more = f" and {len(index) - 3} more" if len(index) > 3 else ""
        return f"{'row' if len(index) == 1 else 'rows'} {shown}{more}"
    if "source_page" in df.columns:
        pages = sorted({int(df.loc[i, "source_page"]) for i in index if pd.notna(df.loc[i, "source_page"])})[:3]
        return f"{'page' if len(pages) == 1 else 'pages'} {', '.join(str(p) for p in pages)}" if pages else ""
    return ""


def _raw_table(df: pd.DataFrame, rows: list | None) -> tuple[pd.DataFrame, list | None]:
    """The last resort when tidying fails: every cell as text, exactly as in
    the file, only empty rows and columns removed."""
    df = df.copy()
    df.columns = _unique_columns(list(df.columns))
    df.index = list(rows) if rows is not None else list(range(len(df)))
    df = df.map(lambda v: None if _blank(v) else cell_text(v))
    df = df.dropna(how="all")
    df = df[[c for c in df.columns if df[c].notna().any()]]
    kept = list(df.index) if rows is not None else None
    return df.reset_index(drop=True), kept


def _checked_table(
    df: pd.DataFrame, rows: list | None, where: str, group_name: str | None = None, flatten: bool = False,
) -> tuple[pd.DataFrame, dict]:
    """Tidy a table, describe its columns, collect the notices. Never raises
    for a table's content: worst case the table is kept as plain text."""
    try:
        clean, kept, notices = _clean_table(df, rows, group_name, flatten)
    except Exception as e:
        logger.exception("table in %s could not be tidied, kept as text", where)
        clean, kept = _raw_table(df, rows)
        notices = [{"kind": "raw_table", "detail": f"{type(e).__name__}: {e}"}]
    try:
        profiles, table_notes, found = profile_table(clean, kept)
    except Exception:
        logger.exception("table in %s could not be described", where)
        profiles, table_notes, found = {}, [], []
    seen = {(n.get("kind"), n.get("column")) for n in notices}
    notices += [n for n in found if (n.get("kind"), n.get("column")) not in seen]
    # A column computed from others (a formula column) repeats their odd
    # values: one notice about the source column is enough.
    derived = {n["column"] for n in notices if n.get("kind") == "unnamed" and n.get("relation")}
    notices = [n for n in notices if not (n.get("kind") in ("outlier", "long_number") and n.get("column") in derived)]
    return clean, {"profiles": profiles, "table_notes": table_notes, "notices": notices}


# --- Spreadsheets and CSV: finding the tables inside a sheet ------------------

def _is_header_row(row: list) -> bool:
    filled = [v for v in row if not _blank(v)]
    if len(filled) < 2:
        return False
    texts = [v for v in filled if isinstance(v, str) and not _NUMBER_LIKE.match(v.strip())]
    return len(texts) / len(filled) >= 0.6


def _two_row_header(block: list[list], header_at: int) -> tuple[int, list]:
    """A group row over the real header row, as Excel reports have it:

        |          |         | Erwartet (merged) | Gezählt (merged) |
        | Artikel  | EAN     | St.     | €       | St.     | €      |

    The first row only names groups, the second names every column. The
    second row is the header then; a group name goes in front of its
    columns' names when they don't already start with it ("Erwartet St.").
    Returns the row index of the header and its names."""
    first = block[header_at]
    if header_at + 2 >= len(block) or not _is_header_row(block[header_at + 1]):
        return header_at, first
    second = block[header_at + 1]
    filled_first = [c for c, v in enumerate(first) if not _blank(v)]
    filled_second = [c for c, v in enumerate(second) if not _blank(v)]
    # A group row looks merged: few labels, each followed by a blank cell
    # (the rest of its merged range). A header row with one empty corner
    # (",Name,Ort" from pandas) or a text-heavy first data row doesn't.
    merged_look = all(c + 1 < len(first) and _blank(first[c + 1]) for c in filled_first)
    if len(filled_second) <= len(filled_first) or len(filled_first) * 2 > len(filled_second) or not merged_look:
        return header_at, first
    names = [cell_text(v) if not _blank(v) else None for v in second]
    span = min((b - a for a, b in zip(filled_first, filled_first[1:])), default=1) or 1
    for c in filled_first:
        group = cell_text(first[c]).strip()
        for column in range(c, min(c + span, len(names))):
            own = names[column] or ""
            if not own.lower().startswith(group.lower().rstrip(".")):
                names[column] = f"{group} {own}".strip()
    return header_at + 1, names


def _grid_blocks(grid: list[list]) -> list[list[tuple[int, list]]]:
    """Split a sheet into blocks of rows separated by empty rows. Each row
    keeps its row number in the sheet (1 = first row), so notices can say
    where to look."""
    blocks: list[list[tuple[int, list]]] = []
    current: list[tuple[int, list]] = []
    for number, row in enumerate(grid, start=1):
        if all(_blank(v) for v in row):
            if current:
                blocks.append(current)
                current = []
        else:
            current.append((number, row))
    if current:
        blocks.append(current)
    return blocks


def _tables_from_grid(grid: list[list], base_name: str, where: str) -> tuple[list[tuple[str, pd.DataFrame, dict]], list[str]]:
    """Tables (and loose text lines) found in one sheet or CSV file.

    A block with a header row becomes a table; the lines above its header
    (or a one-line block right before it) become its title. Blocks without
    a header row with several columns of data still become a table with
    generic column names. One-cell lines on their own become notes.
    """
    tables: list[tuple[str, pd.DataFrame, dict]] = []
    notes: list[str] = []
    pending_title: list[str] = []

    for numbered in _grid_blocks(grid):
        numbers = [n for n, _ in numbered]
        block = [r for _, r in numbered]
        width = max(len(r) for r in block)
        block = [list(r) + [None] * (width - len(r)) for r in block]
        keep_cols = [c for c in range(width) if any(not _blank(r[c]) for r in block)]
        block = [[r[c] for c in keep_cols] for r in block]

        header_at = next((i for i, r in enumerate(block[:10]) if _is_header_row(r) and i + 1 < len(block)), None)
        title_rows = block[:header_at] if header_at is not None else []
        if header_at is None:
            multi = [r for r in block if sum(not _blank(v) for v in r) >= 2]
            if len(multi) < 2:
                lines = [" ".join(cell_text(v) for v in r if not _blank(v)) for r in block]
                notes.extend(lines)
                pending_title = lines[-2:]
                continue
            header, body, rows = [None] * len(block[0]), block, numbers
        else:
            header_at, header = _two_row_header(block, header_at)
            body, rows = block[header_at + 1:], numbers[header_at + 1:]

        title_lines = [" ".join(cell_text(v) for v in r if not _blank(v)) for r in title_rows] or pending_title
        pending_title = []
        # No type guessing here (pandas would turn a column holding a 20-digit
        # serial number into rounded decimals): _clean_table decides per column.
        raw = pd.DataFrame(body, columns=_unique_columns(header), dtype=object)
        df, info = _checked_table(raw, rows, where)
        if df.empty:
            continue
        name = base_name if not tables else f"{base_name}_{len(tables) + 1}"
        info.update({"where": where, "heading": " / ".join(t for t in title_lines if t)[:200]})
        tables.append((name, df, info))
    return tables, notes


def _safe_name(name: str) -> str:
    cleaned = "".join(c if c.isalnum() else "_" for c in str(name).strip()).strip("_")
    cleaned = re.sub(r"_+", "_", cleaned) or "table"
    return cleaned if not cleaned[0].isdigit() else f"t_{cleaned}"


def _ingest_spreadsheet(path: Path) -> IngestResult:
    # dtype=object keeps Excel's own types: real numbers stay exact numbers,
    # dates stay dates, and text cells like "1.234" are not turned into the
    # number 1.234 (US reading) before German parsing ever sees them.
    try:
        sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=object)
    except Exception as e:
        message = str(e).lower()
        if "encrypt" in message or "password" in message:
            raise IngestError("password", str(e)) from e
        raise IngestError("broken", str(e)) from e

    result = IngestResult(source_type="spreadsheet")
    used: set[str] = set()
    skipped: list[dict] = []
    for sheet_name, raw in sheets.items():
        # One sheet that can't be read must not cost the others.
        try:
            grid = raw.astype(object).where(pd.notna(raw), None).values.tolist()
            found, notes = _tables_from_grid(grid, _safe_name(sheet_name), f'sheet "{sheet_name}"')
        except Exception:
            logger.exception("sheet %r of %s could not be read", sheet_name, path.name)
            skipped.append({"kind": "skipped_sheet", "sheet": str(sheet_name)})
            continue
        for name, df, info in found:
            unique = name
            n = 2
            while unique.lower() in used:
                unique = f"{name}_{n}"
                n += 1
            used.add(unique.lower())
            result.tables[unique] = df
            result.table_info[unique] = info
        if notes:
            result.sections.append(
                {"page_from": None, "page_to": None, "heading": f"sheet {sheet_name}", "content": "\n".join(notes)}
            )
    if skipped and len(skipped) == len(sheets):
        raise IngestError("broken", "no sheet could be read")
    result.metadata = {"file_name": path.name, "sheet_count": len(sheets), "warnings": [], "notices": skipped}
    return result


def _decode_text(raw: bytes) -> str:
    # UTF-8 first (with or without BOM). Excel on Windows saves "CSV" as
    # Windows-1252, which is where German umlauts would otherwise fail.
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def _guess_delimiter(text: str) -> str:
    sample = "\n".join(line for line in text.splitlines()[:50] if line.strip())
    try:
        return csv.Sniffer().sniff(sample, delimiters=";,\t|").delimiter
    except csv.Error:
        first_line = next((line for line in text.splitlines() if line.strip()), "")
        counts = {sep: first_line.count(sep) for sep in (";", "\t", ",", "|")}
        best = max(counts, key=counts.get)
        return best if counts[best] > 0 else ","


def _ingest_csv(path: Path) -> IngestResult:
    text = _decode_text(path.read_bytes())
    delimiter = "\t" if path.suffix.lower() == ".tsv" else _guess_delimiter(text)
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    width = max((len(r) for r in rows), default=0)
    grid = [[(v if v.strip() else None) for v in r] + [None] * (width - len(r)) for r in rows]
    found, notes = _tables_from_grid(grid, "data", "file")
    result = IngestResult(source_type="csv")
    for name, df, info in found:
        result.tables[name] = df
        result.table_info[name] = info
    if notes:
        result.sections.append({"page_from": None, "page_to": None, "heading": "notes", "content": "\n".join(notes)})
    result.metadata = {"file_name": path.name, "delimiter": delimiter, "warnings": []}
    return result


def _ingest_plain_text(path: Path) -> IngestResult:
    text = _decode_text(path.read_bytes())
    result = IngestResult(source_type="text")
    result.sections = _split_long({"page_from": None, "page_to": None, "heading": "", "content": text})
    result.metadata = {"file_name": path.name, "warnings": []}
    return result


# --- PDF, images, Word, PowerPoint: Docling -----------------------------------

_converter = None
_converter_lock = threading.Lock()


def _get_converter():
    """One Docling converter for the life of the service: loading its
    layout and table models takes a few seconds, so it happens once."""
    global _converter
    with _converter_lock:
        if _converter is not None:
            return _converter
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import (
            OcrAutoOptions,
            PdfPipelineOptions,
            TableFormerMode,
        )
        from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption

        options = PdfPipelineOptions()
        options.do_table_structure = True
        options.table_structure_options.mode = TableFormerMode.ACCURATE
        options.table_structure_options.do_cell_matching = True
        options.do_ocr = config.OCR_MODE != "off"
        if sys.platform == "darwin":
            from docling.datamodel.pipeline_options import OcrMacOptions

            options.ocr_options = OcrMacOptions(lang=config.OCR_LANGUAGES)
        else:
            options.ocr_options = OcrAutoOptions()
        # Keep each page's positioned text lines (from the text layer or
        # from OCR) for the aligned-text safety net below.
        options.generate_parsed_pages = True
        # Model files are downloaded once by the setup script; never fetch
        # anything at question time.
        options.enable_remote_services = False

        _converter = DocumentConverter(
            allowed_formats=[InputFormat.PDF, InputFormat.IMAGE, InputFormat.DOCX, InputFormat.PPTX, InputFormat.MD],
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=options),
                InputFormat.IMAGE: ImageFormatOption(pipeline_options=options),
            },
        )
        return _converter


def warm_converter() -> None:
    try:
        _get_converter()
    except Exception:
        logger.exception("could not prepare Docling")


def _pdf_precheck(path: Path) -> tuple[int, int]:
    """Page count and number of pages without a text layer (scans)."""
    try:
        doc = pymupdf.open(path)
    except Exception as e:
        raise IngestError("broken", str(e)) from e
    with doc:
        if doc.needs_pass:
            raise IngestError("password", "the PDF is password-protected")
        pages = doc.page_count
        if pages == 0:
            raise IngestError("empty", "the PDF has no pages")
        if pages > config.MAX_PDF_PAGES:
            raise IngestError("too_many_pages", f"{pages} pages (limit {config.MAX_PDF_PAGES})")
        scanned = sum(1 for page in doc if len(page.get_text().strip()) < MIN_TEXT_CHARS_PER_PAGE)
    return pages, scanned


def _as_png(path: Path) -> Path:
    """Formats the layout model may not read (GIF, HEIC, WebP) become PNG."""
    if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"):
        return path
    try:
        from PIL import Image

        target = path.with_suffix(".png")
        with Image.open(path) as image:
            image.convert("RGB").save(target)
        return target
    except Exception as e:
        raise IngestError("broken", f"image could not be opened: {e}") from e


def _cell(value) -> str:
    """Cell text with tidy spaces. Line breaks inside a cell are kept (they
    separate "2 St." from "33,10 €"); cell_split.py uses them, then joins."""
    if value is None:
        return ""
    lines = (" ".join(line.split()) for line in str(value).splitlines())
    return "\n".join(line for line in lines if line)


def _flat(value: str) -> str:
    return " ".join(str(value).split())


def _looks_like_header(row: list[str]) -> bool:
    filled = [_flat(c) for c in row if c]
    return bool(filled) and not any(_NUMBER_LIKE.match(c) for c in filled)


def _same_header(a: list[str], b: list[str]) -> bool:
    """The same header, repeated on a new page, allowing for how a page was
    read: "Artikel." for "Artikel", a stray number glued on, a cell missing."""
    def norm(text: str) -> str:
        return re.sub(r"[\s.]+", "", text).lower()
    if len(a) != len(b):
        return False
    pairs = [(norm(x), norm(y)) for x, y in zip(a, b) if norm(x) and norm(y)]
    if len(pairs) < max(2, 0.6 * len(a)):
        return False
    return all(x == y or x.startswith(y) or y.startswith(x) for x, y in pairs)


def _usual_columns(rows: list[list[str]]) -> set[int]:
    """Columns filled in nearly every row so far."""
    if len(rows) < 3:
        return set()
    width = len(rows[0])
    return {c for c in range(width) if sum(bool(r[c]) for r in rows) >= 0.9 * len(rows)}


def _is_piece(row: list[str], previous: list[str], usual: set[int], usual_lines: list[int] | None = None,
              lists: set[int] | None = None) -> bool:
    """Is the first row on a new page the rest of the row the page break cut?

    Report generators split a long row across two pages: the top lines stay
    on the old page, the rest ("Screens - black", the article number, more
    serial numbers) starts the new one. That piece belongs to the row
    above. `usual` are the columns nearly every row fills.

    Never a piece: a row with its own value where the row above has a
    different, complete one in a usual column (two complete rows, a price list whose
    last row on the page lacks the optional discount). Otherwise a piece:
      - it fills at most a third of the usual columns, or
      - the row above lacks usual values and this row has exactly those, or
      - this row lacks usual values the row above has (the amounts stayed
        on the old page; the article number may be printed on both).
    """
    if not usual or not any(row):
        return False
    def complete(c: int) -> bool:
        # A cell above with its column's usual number of lines is finished.
        # Fewer lines: cut by the break ("3 St." here, "11,82 €" on the next page).
        # More: a list (serial numbers) that may go on.
        expected = usual_lines[c] if usual_lines and c < len(usual_lines) else 1
        return len(previous[c].split(chr(10))) == expected

    checked = [c for c in usual if c != 0 and c not in (lists or set())]  # a list (serial numbers) may go on
    if any(row[c] and previous[c] and complete(c) and _flat(row[c]) != _flat(previous[c]) for c in checked):
        return False
    if sum(bool(row[c]) for c in usual) <= len(usual) / 3:
        return True
    missing_above = [c for c in usual if not previous[c]]
    if missing_above and all(row[c] for c in missing_above):
        return True
    return any(previous[c] and not row[c] for c in usual)


_SPILL = re.compile(r"^_?\d{4,14}_?$")


def _usual_lines(rows: list[list[str]]) -> list[int]:
    """How many lines a cell of each column usually has (the median)."""
    if not rows:
        return []
    counts = []
    for c in range(len(rows[0])):
        lines = sorted(len(r[c].split("\n")) for r in rows if c < len(r) and r[c])
        counts.append(lines[len(lines) // 2] if lines else 1)
    return counts


def _list_columns(rows: list[list[str]], usual_lines: list[int]) -> set[int]:
    """Columns that hold lists: in at least 1 row of 10, a cell has more
    lines than the column usually has (serial numbers, several IMEIs)."""
    out = set()
    for c, usual in enumerate(usual_lines):
        longer = sum(1 for r in rows if c < len(r) and r[c] and len(r[c].split(chr(10))) > usual)
        if rows and longer >= 0.1 * len(rows):
            out.add(c)
    return out


def _join_piece(previous: list[str], piece: list[str], following: list[str] | None,
                usual_lines: list[int] | None = None) -> None:
    """Add a cut-off piece to the row above (in place). A value printed on
    both pages (the article number again) is kept once.

    A barcode text that spilled into the next row ("63178" above "55642")
    goes back as well, but only when it is clearly extra: a number-only
    line that the row above already has, in a cell with more lines than
    that column usually has. "Zubehör" or "1 St." starting the next row are
    that row's own values, even when the row above has them too."""
    for c, value in enumerate(piece):
        if not value or _flat(value) == _flat(previous[c]):
            continue
        previous[c] = f"{previous[c]}\n{value}" if previous[c] else value
    if following is None:
        return
    for c, value in enumerate(following):
        lines = value.split("\n")
        usual = usual_lines[c] if usual_lines and c < len(usual_lines) else 1
        if len(lines) > max(usual, 1) and _SPILL.match(lines[0]) and lines[0] in previous[c].split("\n"):
            following[c] = "\n".join(lines[1:])


def _merge_page_tables(found: list[dict], group_name: str | None = None) -> list[tuple[pd.DataFrame, dict]]:
    """Join tables that continue across pages.

    `found` holds dicts with page, index_on_page, rows (header row first if
    the table has one) and heading, in document order. The first table on a
    page continues the previous table when that table ended on the previous
    page and both have the same number of columns. A header repeated on the
    new page is dropped, and a row the page break cut in two is joined again.
    """
    groups: list[dict] = []
    for item in found:
        page_no, index_on_page = item["page"], item["index_on_page"]
        rows = [[_cell(c) for c in r] for r in item["rows"]]
        rows = [r for r in rows if any(r)]
        if not rows:
            continue

        last = groups[-1] if groups else None
        width = len(rows[0])
        continues = (
            last is not None
            and index_on_page == 0
            and page_no == last["last_page"] + 1
            and width == len(last["header"])
        )
        flat_first = [_flat(c) for c in rows[0]]
        if continues and (flat_first == last["header"] or (any(last["header"]) and _same_header(flat_first, last["header"]))):
            rows = rows[1:]  # header repeated on the new page
        elif continues and _looks_like_header(rows[0]) and any(last["header"]):
            continues = False  # a different table that happens to be as wide

        if continues:
            body = [r for _, r in last["rows"]]
            lines = _usual_lines(body)
            if rows and body and _is_piece(rows[0], body[-1], _usual_columns(body), lines, _list_columns(body, lines)):
                _join_piece(body[-1], rows[0], rows[1] if len(rows) > 1 else None, _usual_lines(body))
                rows = rows[1:]
            last["rows"].extend((page_no, r) for r in rows)
            last["last_page"] = page_no
            continue

        if _looks_like_header(rows[0]):
            header, body = flat_first, rows[1:]
        else:
            header, body = [""] * width, rows
        groups.append({
            "header": header,
            "rows": [(page_no, r) for r in body],
            "first_page": page_no,
            "last_page": page_no,
            "heading": item.get("heading", ""),
        })

    tables: list[tuple[pd.DataFrame, dict]] = []
    for group in groups:
        width = len(group["header"])
        data = [(r + [""] * width)[:width] + [page] for page, r in group["rows"]]
        if not data:
            continue
        df = pd.DataFrame(data, columns=_unique_columns(group["header"]) + ["source_page"])
        pages = (
            f"page {group['first_page']}"
            if group["first_page"] == group["last_page"]
            else f"pages {group['first_page']}-{group['last_page']}"
        )
        df, info = _checked_table(df, None, pages, group_name=group_name, flatten=True)
        if df.empty or len(df.columns) <= 1:
            continue
        info.update({"where": pages, "heading": group["heading"][:200]})
        tables.append((df, info))
    return tables


def _rows_of(table) -> list[list[str]]:
    rows = [[c or "" for c in r] for r in table.extract()]
    if table.header is not None and table.header.external and table.header.names:
        rows.insert(0, [n or "" for n in table.header.names])
    return [r for r in rows if any(c.strip() for c in r)]


def _ruled_rows(page, table) -> list[list[str]] | None:
    """One ruled table's rows, or None if it isn't a usable table.

    Reports often draw only the lines between rows. PyMuPDF then sees one
    wide cell per row; the header row still shows where the columns are, so
    the table is read again with those column edges."""
    rows = _rows_of(table)
    if len(rows) < 2 or not 2 <= table.col_count <= 30:
        return None
    body = rows[1:]
    named = [c for c in rows[0] if c.strip()]
    one_column = sum(1 for r in body if r[0].strip() and not any(c.strip() for c in r[1:])) >= 0.8 * len(body)
    if one_column and len(named) >= 3 and table.header is not None and table.header.cells:
        edges = sorted({round(cell[0], 1) for cell in table.header.cells if cell} | {round(table.bbox[2], 1)})
        again = page.find_tables(
            clip=table.bbox, vertical_strategy="explicit", vertical_lines=edges, horizontal_strategy="lines",
        ).tables
        if again:
            rows = _rows_of(again[0])
    width = len(rows[0])
    used = sum(1 for c in range(width) if any(r[c].strip() for r in rows[1:]))
    return rows if used >= 2 else None


def _words(rows: list[list]) -> set[str]:
    return {w for r in rows for c in r for w in str(c or "").lower().split() if len(w) > 1}


def _covered_by_ruled(table: dict, ruled: list[dict]) -> bool:
    """Is this table (from Docling or the text layout) the same table a
    ruled table on its page already holds? Then the ruled one is kept, it
    is exact. Other tables on that page (an items table without lines
    under a ruled address box) stay."""
    same_page = [t for t in ruled if t["page"] == table["page"]]
    if not same_page:
        return False
    words = _words(table["rows"])
    if not words:
        return True
    ruled_words = set().union(*(_words(t["rows"]) for t in same_page))
    return len(words & ruled_words) >= 0.6 * len(words)


def _heading_above(page, box) -> str:
    """The short line right above a table ("Differenzliste"), if any."""
    best, best_bottom = "", -1.0
    for x0, y0, x1, y1, text, *_ in page.get_text("blocks"):
        line = _flat(text)
        if line and len(line) <= 80 and box[1] - 40 <= y1 <= box[1] + 2 and y1 > best_bottom:
            best, best_bottom = line, y1
    return best


def _ruled_tables(path: Path) -> list[dict]:
    """Tables drawn with lines in a PDF's own text layer, read by PyMuPDF.

    For printed reports (inventory lists, price lists, statements) this is
    exact: the text is the file's own, rows follow the drawn lines, and a
    cell keeps its line breaks. Pages without such tables (scans, layouts
    without lines) are left to Docling."""
    found: list[dict] = []
    try:
        with pymupdf.open(path) as doc:
            for page in doc:
                if len(page.get_text().strip()) < MIN_TEXT_CHARS_PER_PAGE:
                    continue
                index = 0
                for table in page.find_tables().tables:
                    rows = _ruled_rows(page, table)
                    if rows is None:
                        continue
                    found.append({
                        "page": page.number + 1,
                        "index_on_page": index,
                        "rows": rows,
                        "heading": _heading_above(page, table.bbox),
                    })
                    index += 1
    except Exception:
        logger.exception("ruled tables of %s could not be read, using Docling's", path.name)
        return []
    return found


def _aligned_text_tables(cells: list[dict]) -> list[dict]:
    """Tables built from text that is laid out in rows and columns.

    A safety net for pages where Docling's layout model saw only loose text
    (typical for exported invoices without ruling lines, and for some
    scans: OCR text has positions too). `cells` are the page's text pieces
    with top-left-origin boxes. A table needs at least 3 consecutive rows
    with 3 or more pieces each, the same column positions, and at least one
    column of numbers. A one-piece line right above it whose words match
    the column count becomes the header ("Artikelnr Bezeichnung Lager").
    """
    if len(cells) < 9:
        return []
    heights = sorted(c["b"] - c["t"] for c in cells if c["b"] > c["t"])
    tolerance = (heights[len(heights) // 2] if heights else 8) * 0.6
    rows: list[list[dict]] = []
    for cell in sorted(cells, key=lambda c: (c["t"] + c["b"]) / 2):
        middle = (cell["t"] + cell["b"]) / 2
        if rows and abs(rows[-1][0]["_mid"] - middle) <= tolerance:
            rows[-1].append({**cell, "_mid": rows[-1][0]["_mid"]})
        else:
            rows.append([{**cell, "_mid": middle}])
    rows = [sorted(r, key=lambda c: c["l"]) for r in rows]

    found: list[dict] = []
    i = 0
    while i < len(rows):
        if len(rows[i]) < 3:
            i += 1
            continue
        j = i
        while j + 1 < len(rows) and abs(len(rows[j + 1]) - len(rows[i])) <= 1 and len(rows[j + 1]) >= 3:
            j += 1
        run = rows[i:j + 1]
        if len(run) >= 3:
            # Column positions: left edges of the widest rows, merged when close.
            width = max(len(r) for r in run)
            anchors = sorted(c["l"] for r in run if len(r) == width for c in r)
            columns: list[float] = []
            for x in anchors:
                if not columns or x - columns[-1] > tolerance * 4:
                    columns.append(x)
            table = []
            for r in run:
                line = [""] * len(columns)
                for c in r:
                    col = min(range(len(columns)), key=lambda k: abs(columns[k] - c["l"]) if c["l"] >= columns[k] - tolerance * 4 else 1e9)
                    line[col] = (line[col] + " " + c["text"]).strip()
                table.append(line)
            numeric_cols = sum(
                1 for k in range(len(columns))
                if sum(bool(_NUMBER_LIKE.match(row[k])) for row in table if row[k]) >= 0.8 * len(table)
            )
            if numeric_cols and len(columns) >= 3:
                header_row = rows[i - 1] if i > 0 and len(rows[i - 1]) == 1 else None
                if header_row and len(header_row[0]["text"].split()) == len(columns):
                    table.insert(0, header_row[0]["text"].split())
                found.append({"rows": table})
        i = j + 1
    return found


def _split_long(section: dict) -> list[dict]:
    text = section["content"]
    if len(text) <= SECTION_MAX_CHARS:
        return [section]
    parts, current = [], ""
    for paragraph in text.split("\n"):
        if current and len(current) + len(paragraph) > SECTION_MAX_CHARS:
            parts.append(current)
            current = ""
        current += paragraph + "\n"
    if current.strip():
        parts.append(current)
    return [{**section, "content": p} for p in parts]


def _ingest_with_docling(path: Path) -> IngestResult:
    from docling.datamodel.base_models import ConversionStatus
    from docling_core.types.doc import DocItemLabel, SectionHeaderItem, TableItem, TextItem, TitleItem

    suffix = path.suffix.lower()
    page_count, scanned_pages = (None, 0)
    if suffix in PDF_SUFFIXES:
        page_count, scanned_pages = _pdf_precheck(path)
    source = _as_png(path) if suffix in IMAGE_SUFFIXES else path

    try:
        conversion = _get_converter().convert(source, raises_on_error=False)
    except Exception as e:
        raise IngestError("broken", str(e)) from e
    if conversion.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
        detail = "; ".join(str(getattr(err, "error_message", err)) for err in conversion.errors) or str(conversion.status)
        raise IngestError("broken", detail)

    doc = conversion.document
    warnings: list[str] = []
    if conversion.status == ConversionStatus.PARTIAL_SUCCESS:
        warnings.append("some pages could not be read completely")

    skip_labels = {DocItemLabel.PAGE_HEADER, DocItemLabel.PAGE_FOOTER}
    found_tables: list[dict] = []
    sections: list[dict] = []
    heading = ""
    current = {"page_from": None, "page_to": None, "heading": "", "content": ""}
    tables_on_page: dict[int, int] = {}
    page_headings: dict[int, str] = {}

    def flush():
        if current["content"].strip():
            sections.extend(_split_long(dict(current)))

    for item, _level in doc.iterate_items():
        page = item.prov[0].page_no if getattr(item, "prov", None) else None
        if isinstance(item, TableItem):
            try:
                frame = item.export_to_dataframe(doc=doc)
            except Exception:
                logger.exception("table export failed in %s", path.name)
                continue
            has_header = not all(isinstance(c, (int, np.integer)) for c in frame.columns)
            rows = ([list(map(str, frame.columns))] if has_header else []) + frame.astype(str).values.tolist()
            caption = ""
            try:
                caption = item.caption_text(doc) or ""
            except Exception:
                pass
            index = tables_on_page.get(page or 0, 0)
            tables_on_page[page or 0] = index + 1
            found_tables.append({
                "page": page or 1,
                "index_on_page": index,
                "rows": rows,
                "heading": caption or heading,
            })
            continue
        if not isinstance(item, TextItem) or item.label in skip_labels:
            continue
        text = (item.text or "").strip()
        if not text:
            continue
        if isinstance(item, (SectionHeaderItem, TitleItem)):
            flush()
            heading = text
            if page is not None:
                page_headings.setdefault(page, text)
            current = {"page_from": page, "page_to": page, "heading": text, "content": ""}
            continue
        if current["page_from"] is None:
            current["page_from"] = page
        current["page_to"] = page or current["page_to"]
        current["content"] += text + "\n"
    flush()

    # Safety net for pages where the layout model found no table.
    for parsed in conversion.pages or []:
        page = parsed.page_no
        segmented = getattr(parsed, "parsed_page", None)
        if page in tables_on_page or segmented is None:
            continue
        cells = []
        for cell in segmented.textline_cells:
            text = (cell.text or "").strip()
            if not text:
                continue
            box = cell.rect.to_bounding_box()
            if str(box.coord_origin).endswith("BOTTOMLEFT"):
                box = box.to_top_left_origin(page_height=parsed.size.height)
            cells.append({"l": box.l, "t": box.t, "r": box.r, "b": box.b, "text": text})
        for index, extra in enumerate(_aligned_text_tables(cells)):
            found_tables.append({
                "page": page,
                "index_on_page": index,
                "rows": extra["rows"],
                "heading": page_headings.get(page, ""),
            })
    # Tables drawn with lines are read from the PDF's own text layer instead:
    # exact cell borders and line breaks (Docling's layout model can shift
    # values between rows when cells hold barcodes or several lines).
    if suffix in PDF_SUFFIXES and scanned_pages < (page_count or 0):
        ruled = _ruled_tables(path)
        found_tables = [t for t in found_tables if not _covered_by_ruled(t, ruled)] + ruled
    found_tables.sort(key=lambda t: (t["page"], t["index_on_page"]))
    all_text = " ".join(s["content"] + " " + s["heading"] for s in sections) + " " + " ".join(
        t.get("heading", "") for t in found_tables)
    group_name = "Warengruppe" if "warengruppe" in all_text.lower() else "Gruppe"

    result = IngestResult(source_type="office" if suffix in OFFICE_SUFFIXES else "pdf")
    for n, (df, info) in enumerate(_merge_page_tables(found_tables, group_name), 1):
        name = f"table{n}"
        result.tables[name] = df
        result.table_info[name] = info
    result.sections = sections

    if suffix in IMAGE_SUFFIXES:
        result.source_type = "image"
    elif scanned_pages:
        result.source_type = "scan" if scanned_pages == page_count else "pdf"
        warnings.append(f"{scanned_pages} of {page_count} pages are scans and were read with OCR")

    grade = getattr(getattr(conversion, "confidence", None), "mean_grade", None)
    grade_name = str(getattr(grade, "value", grade) or "").lower()
    if grade_name in ("poor", "fair") and (scanned_pages or suffix in IMAGE_SUFFIXES):
        warnings.append("the scan quality is low, so some characters may be misread")

    result.metadata = {
        "file_name": path.name,
        "page_count": page_count or (len(doc.pages) if getattr(doc, "pages", None) else None),
        "scanned_pages": scanned_pages,
        "warnings": warnings,
    }
    return result
