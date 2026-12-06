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
from german import convert_dataframe_numbers, looks_like_identifier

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
    if not result.tables and not any(s["content"].strip() for s in result.sections):
        raise IngestError("empty", "no text or tables found")
    return result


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


def _clean_table(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = _unique_columns(list(df.columns))
    for col in df.columns:
        if pd.api.types.is_object_dtype(df[col]) or pd.api.types.is_string_dtype(df[col]):
            df[col] = df[col].map(lambda v: np.nan if isinstance(v, str) and not v.strip() else v)
    df = df.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)
    # Mark "Summe" rows first: the label may sit in a number column, and
    # number conversion would turn it into an empty cell.
    df = _mark_total_rows(df)
    numeric_targets = [
        c for c in df.columns
        if c not in ("source_page", "is_total_row") and not _IDENTIFIER_NAME.search(str(c)) and not looks_like_identifier(df[c])
    ]
    df = convert_dataframe_numbers(df, columns=numeric_targets)
    for col in df.columns:
        if _IDENTIFIER_NAME.search(str(col)) and pd.api.types.is_numeric_dtype(df[col]) and col != "is_total_row":
            # Excel stored the article number as a number: show it as text
            # without ".0", it is never summed.
            df[col] = df[col].map(lambda v: v if pd.isna(v) else (str(int(v)) if float(v).is_integer() else str(v)))
        elif pd.api.types.is_float_dtype(df[col]) and df[col].dropna().map(float.is_integer).all() and df[col].notna().any():
            df[col] = df[col].astype("Int64")
    return df


# --- Spreadsheets and CSV: finding the tables inside a sheet ------------------

def _is_header_row(row: list) -> bool:
    filled = [v for v in row if not _blank(v)]
    if len(filled) < 2:
        return False
    texts = [v for v in filled if isinstance(v, str) and not _NUMBER_LIKE.match(v.strip())]
    return len(texts) / len(filled) >= 0.6


def _grid_blocks(grid: list[list]) -> list[list[list]]:
    """Split a sheet into blocks of rows separated by empty rows."""
    blocks: list[list[list]] = []
    current: list[list] = []
    for row in grid:
        if all(_blank(v) for v in row):
            if current:
                blocks.append(current)
                current = []
        else:
            current.append(row)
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

    for block in _grid_blocks(grid):
        width = max(len(r) for r in block)
        block = [list(r) + [None] * (width - len(r)) for r in block]
        keep_cols = [c for c in range(width) if any(not _blank(r[c]) for r in block)]
        block = [[r[c] for c in keep_cols] for r in block]

        header_at = next((i for i, r in enumerate(block[:10]) if _is_header_row(r) and i + 1 < len(block)), None)
        title_rows = block[:header_at] if header_at is not None else []
        if header_at is None:
            multi = [r for r in block if sum(not _blank(v) for v in r) >= 2]
            if len(multi) < 2:
                lines = [" ".join(str(v) for v in r if not _blank(v)) for r in block]
                notes.extend(lines)
                pending_title = lines[-2:]
                continue
            header, body = [None] * len(block[0]), block
        else:
            header, body = block[header_at], block[header_at + 1:]

        title_lines = [" ".join(str(v) for v in r if not _blank(v)) for r in title_rows] or pending_title
        pending_title = []
        df = _clean_table(pd.DataFrame(body, columns=_unique_columns(header)).infer_objects())
        if df.empty:
            continue
        name = base_name if not tables else f"{base_name}_{len(tables) + 1}"
        info = {"where": where, "heading": " / ".join(t for t in title_lines if t)[:200]}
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
    for sheet_name, raw in sheets.items():
        grid = raw.where(pd.notna(raw), None).values.tolist()
        found, notes = _tables_from_grid(grid, _safe_name(sheet_name), f'sheet "{sheet_name}"')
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
    result.metadata = {"file_name": path.name, "sheet_count": len(sheets), "warnings": []}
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
    return "" if value is None else " ".join(str(value).split())


def _looks_like_header(row: list[str]) -> bool:
    filled = [c for c in row if c]
    return bool(filled) and not any(_NUMBER_LIKE.match(c) for c in filled)


def _merge_page_tables(found: list[dict]) -> list[tuple[pd.DataFrame, dict]]:
    """Join tables that continue across pages.

    `found` holds dicts with page, index_on_page, rows (header row first if
    the table has one) and heading, in document order. The first table on a
    page continues the previous table when that table ended on the previous
    page and both have the same number of columns.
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
        if continues and rows[0] == last["header"]:
            rows = rows[1:]  # header repeated on the new page
        elif continues and _looks_like_header(rows[0]) and any(last["header"]):
            continues = False  # a different table that happens to be as wide

        if continues:
            last["rows"].extend((page_no, r) for r in rows)
            last["last_page"] = page_no
            continue

        if _looks_like_header(rows[0]):
            header, body = rows[0], rows[1:]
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
        df = _clean_table(df)
        if df.empty or len(df.columns) <= 1:
            continue
        pages = (
            f"page {group['first_page']}"
            if group["first_page"] == group["last_page"]
            else f"pages {group['first_page']}-{group['last_page']}"
        )
        tables.append((df, {"where": pages, "heading": group["heading"][:200]}))
    return tables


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
    found_tables.sort(key=lambda t: (t["page"], t["index_on_page"]))

    result = IngestResult(source_type="office" if suffix in OFFICE_SUFFIXES else "pdf")
    for n, (df, info) in enumerate(_merge_page_tables(found_tables), 1):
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
