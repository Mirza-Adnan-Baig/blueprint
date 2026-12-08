"""
Checks done by code on download files and answers, so they don't depend on
the model behaving.

A tester asked: "turn this inventory PDF into an Excel like my example
file". The model copied the 123 rows of the example instead of reading the
PDF, and the answer said the file came from the PDF. Code now checks where
the rows of a download file really come from:

  row_sources    for every document of the question, how many rows of the
                 file are found in its tables (by their values)
  template_alias which document the user gave as the template ("Vorlage",
                 "wie in der Excel"), if any
  next_export_name  file names chosen by code, numbered per chat
                 (Liste_export.xlsx, Liste_export_2.xlsx, ...), so a second
                 download is never confused with the first and the browser
                 doesn't add "(4)"
  plain_names    replaces internal names the model may still write (d1,
                 table4) with the file name and the table's heading and page
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

import pandas as pd

MAX_ROWS = 5000
MATCH_SHARE = 0.8   # share of a file row's values that must be found in one document row

# Words that make a file the layout template. Not "zum Beispiel", not
# "im Excel-Format", not a bare "so wie": those are everyday German.
_TEMPLATE_WORDS = re.compile(
    r"\b(vorlage\w*|template|muster(?:datei|tabelle|liste)?|beispieldatei|als beispiel|example file|"
    r"referenz(?:datei|tabelle)?|reference file|layout|"
    r"(?:gleichen|selben) (?:aufbau|spalten|format)|same (?:layout|columns|format)|"
    r"wie in (?:der|dem|meiner|meinem) (?:excel|datei|tabelle|liste|vorlage)|like (?:in )?(?:the|my) (?:excel|file|example))\b",
    re.IGNORECASE,
)

_counts: dict[tuple[str, str], int] = {}
_lock = threading.Lock()


def next_export_name(chat_id: str | None, stem: str, extension: str) -> str:
    key = (chat_id or "", f"{stem}.{extension}".lower())
    with _lock:
        if len(_counts) > 5000:  # a long-running service: forget old chats
            _counts.clear()
        _counts[key] = _counts.get(key, 0) + 1
        n = _counts[key]
    return f"{stem}_export.{extension}" if n == 1 else f"{stem}_export_{n}.{extension}"


def _number_text(x: float) -> str:
    """Exact enough to tell two EANs apart, loose enough that 4.5 and 4,50 match."""
    return str(int(x)) if float(x).is_integer() else f"{x:.2f}"


def _value(v) -> str | None:
    if v is None or v is pd.NA or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, (int, float)):
        return _number_text(float(v))
    text = " ".join(str(v).split()).lower()
    if not text:
        return None
    if re.fullmatch(r"-?\d+", text):
        return text if len(text) >= 8 else (text.lstrip("0") or "0")  # an EAN keeps its leading zero
    for candidate in (text.replace(".", "").replace(",", ".") if re.fullmatch(r"-?[\d.]*,\d+", text) else None, text):
        if candidate is None:
            continue
        try:
            return _number_text(float(candidate))
        except ValueError:
            pass
    return text


def _row_sets(df: pd.DataFrame, limit: int = MAX_ROWS) -> list[frozenset]:
    columns = [c for c in df.columns if c not in ("source_page", "is_total_row")]
    rows = []
    for record in df[columns].head(limit).itertuples(index=False):
        values = frozenset(v for v in (_value(x) for x in record) if v is not None)
        if values:
            rows.append(values)
    return rows


def read_export(path: str | Path) -> pd.DataFrame:
    path = Path(path)
    if path.suffix.lower() == ".xlsx":
        return pd.read_excel(path, dtype=object)
    return pd.read_csv(path, sep=";", decimal=",", dtype=object, encoding="utf-8-sig")


SAMPLE_ROWS = 400


def row_sources(export: pd.DataFrame, documents: dict[str, list[pd.DataFrame]]) -> dict[str, int]:
    """{alias: rows of the file found in that document}. A row counts for a
    document when most of its values (80 %) sit in one row there. Rows with
    fewer than 2 values are not counted (they would match anywhere). Big
    files are checked on an even sample of rows, scaled to the whole file."""
    rows = [r for r in _row_sets(export, limit=len(export)) if len(r) >= 2]
    if len(rows) > SAMPLE_ROWS:
        step = len(rows) / SAMPLE_ROWS
        sample = [rows[int(i * step)] for i in range(SAMPLE_ROWS)]
    else:
        sample = rows
    scale = len(rows) / len(sample) if sample else 0
    found = {}
    for alias, tables in documents.items():
        index: dict[str, list[int]] = {}
        for number, values in enumerate(r for df in tables for r in _row_sets(df)):
            for value in values:
                index.setdefault(value, []).append(number)
        hits = 0
        for values in sample:
            counts: dict[int, int] = {}
            for value in values:
                for number in index.get(value, ())[:2000]:
                    counts[number] = counts.get(number, 0) + 1
            if counts and max(counts.values()) >= MATCH_SHARE * len(values):
                hits += 1
        found[alias] = round(hits * scale)
    return found


def copied_from_template(sources: dict[str, int], template: str | None, rows: int) -> bool:
    """Most rows came from the template, and more than from any other file."""
    if not template or not rows:
        return False
    from_template = sources.get(template, 0)
    others = max((n for a, n in sources.items() if a != template), default=0)
    return from_template > 0.5 * rows and from_template > others


def template_alias(question: str, selected: list[dict]) -> str | None:
    """The document the user gave as the template, if the question says so.

    Named in the question ("die Excel ist die Vorlage", "wie in Muster.xlsx")
    or, when it says template but names none: the only spreadsheet next to
    documents of another kind (PDF to Excel "like my Excel")."""
    if len(selected) < 2 or not _TEMPLATE_WORDS.search(question):
        return None
    lowered = question.lower()
    named = [d for d in selected if Path(d["name"]).stem.lower() in lowered]
    if len(named) == 1 and len(selected) == 2:
        return named[0]["alias"]
    spreadsheets = [d for d in selected if Path(d["name"]).suffix.lower() in (".xlsx", ".xls", ".xlsm", ".csv")]
    if len(spreadsheets) == 1 and len(selected) > 1:
        return spreadsheets[0]["alias"]
    return None


def plain_names(answer: str, selected: list[dict], tables: dict[str, list[dict]]) -> str:
    """d1 -> "Inventur.pdf", d1."table4" / table4 -> the table's heading and
    pages. `tables` maps alias -> data_layer.table_list(doc_id)."""
    def table_label(info: dict) -> str:
        heading = (info.get("heading") or "").split(" / ")[0].strip()
        where = (info.get("where") or "").replace("pages ", "S. ").replace("page ", "S. ")
        return f"{heading} ({where})" if heading and where else heading or f"Tabelle {where}".strip()

    owners: dict[str, list[str]] = {}
    for d in selected:
        for info in tables.get(d["alias"], []):
            owners.setdefault(info["name"], []).append(d["alias"])
    for d in selected:
        for info in tables.get(d["alias"], []):
            name = re.escape(info["name"])
            label = table_label(info)
            answer = re.sub(rf'`?\b{d["alias"]}\."?{name}"?`?', lambda _m, text=label: text, answer)
            # A bare "table4" only when one document has a table of that name.
            if re.fullmatch(r"table\d*(?:_\d+)?", info["name"]) and len(owners[info["name"]]) == 1:
                answer = re.sub(rf'`?"?\b{name}\b"?`?', lambda _m, text=label: text, answer)
        file_name = f'"{d["name"]}"'
        answer = re.sub(rf'`?\b{d["alias"]}\b`?(?!\w|\.["\w])', lambda _m, text=file_name: text, answer)
    return answer
