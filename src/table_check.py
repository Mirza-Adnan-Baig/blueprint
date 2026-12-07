"""
Table checks: what real-world spreadsheets get wrong, found without
changing a single value.

Users upload whatever they have. Clean exports, but also sheets that were
typed by hand for years: a serial number in the quantity column, notes
like "n.v." or "(-)" between numbers, the same row twice, a column of
formulas without a heading. This module does three things:

  1. Very long numbers. More than 15 digits cannot be stored exactly as a
     number (a computer keeps about 15 to 17 significant digits), so serial
     numbers, SIM card numbers and the like are kept as text, exactly as
     the file holds them. (Excel has the same limit: a 20-digit number typed
     into a number cell is already rounded inside the .xlsx file; typed as
     text, or in a CSV file, every digit survives.) A long number inside a
     number column can't be a quantity or a price anyway.

  2. Column profiles. One line per column for the model: how many values,
     what kind (numbers, text, codes, mixed), the range, the most common
     values, and anything that doesn't fit. With that the model writes
     calculations that skip a misplaced value instead of adding it, and
     says so in the answer.

  3. Notices. The few findings that would lead to a wrong answer if nobody
     knew about them (a value far outside the rest of its column, rows that
     appear twice, a column without a heading) are shown to the user once,
     at upload, in their language.

Rules are generic on purpose: nothing depends on a column name or a
language. A value is odd only compared with the rest of its own column.
A clean table gets short profiles and no notices.
"""

from __future__ import annotations

import datetime as dt
import math
import re

import numpy as np
import pandas as pd

MAX_EXACT_DIGITS = 15
CODE_MIN_DIGITS = 13          # EAN has 13, IMEI 15, SIM card numbers 19-20
OUTLIER_MIN = 1e9             # a value is only an outlier from here on ...
OUTLIER_FACTOR = 1e5          # ... and 100,000 times larger than most of its column
MAX_OUTLIER_SHARE = 0.02      # more than this and they are the column's normal values
FEW_VALUES = 8                # list every value of a column with this many or fewer
MAX_SHOWN_ROWS = 3
HELPER_COLUMNS = ("source_page", "is_total_row")

_LONG_DIGITS = re.compile(r"[+-]?\d{%d,}" % (MAX_EXACT_DIGITS + 1))
_CODE = re.compile(r"[+-]?\d{%d,}" % CODE_MIN_DIGITS)
_NUMBERISH = re.compile(r"^\(?[-+]?\d[\d.,\s ]*\)?\s*(€|%|eur)?$", re.IGNORECASE)
_SEPARATED = re.compile(r"[,;\n]")


# --- 1. Values --------------------------------------------------------------------------

def digit_count(value) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, np.integer)):
        return len(str(abs(int(value))))
    if isinstance(value, (float, np.floating)) and math.isfinite(value) and float(value).is_integer():
        return len(f"{abs(value):.0f}")
    if isinstance(value, str):
        text = value.strip()
        return len(text.lstrip("+-")) if text.lstrip("+-").isdigit() else 0
    return 0


def is_long_number(value) -> bool:
    """A whole number with more digits than a computer number holds exactly."""
    return digit_count(value) > MAX_EXACT_DIGITS


def cell_text(value) -> str:
    """A cell as text, exactly as a person would read it: 5 not 5.0, a
    date without a midnight time, long numbers digit for digit."""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, np.integer)):
        return str(int(value))
    if isinstance(value, (float, np.floating)):
        if math.isfinite(value) and float(value).is_integer():
            return f"{value:.0f}"
        return repr(float(value))
    if isinstance(value, pd.Timestamp):
        value = value.to_pydatetime()
    if isinstance(value, dt.datetime):
        return value.strftime("%Y-%m-%d") if value.time() == dt.time() else value.isoformat(sep=" ")
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    return str(value).strip()


def storable(df: pd.DataFrame) -> pd.DataFrame:
    """Columns the database can take as they are. A column holding numbers
    and text side by side (or dates and text) becomes text throughout;
    nothing is lost, every value keeps its exact digits."""
    df = df.copy()
    for col in df.columns:
        if df[col].dtype != object:
            continue
        values = df[col].dropna()
        if values.empty:
            continue
        kinds = {type(v) for v in values}
        if kinds <= {str}:
            continue
        if kinds <= {bool, np.bool_}:
            df[col] = df[col].astype("boolean")
            continue
        if kinds <= {dt.datetime, pd.Timestamp}:
            df[col] = pd.to_datetime(df[col], errors="coerce")
            continue
        if all(isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool) for v in values):
            if not any(is_long_number(v) for v in values):
                df[col] = pd.to_numeric(df[col], errors="coerce")
                continue
        df[col] = df[col].map(lambda v: None if v is None or (isinstance(v, float) and math.isnan(v)) else cell_text(v))
    return df


# --- 2. Profiles ------------------------------------------------------------------------

def _number(value: float) -> str:
    if math.isfinite(value) and float(value).is_integer() and abs(value) < 1e15:
        return f"{int(value):,}"
    if abs(value) >= 1e15:
        return f"{value:.3e}"
    return f"{value:,.2f}"


def _short(text: str, limit: int = 30) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _where(index: list, rows: list | None, pages: pd.Series | None) -> str:
    """'row 512', 'rows 12, 40 and 7 more', 'page 3'."""
    if rows is not None:
        shown = [rows[i] for i in index[:MAX_SHOWN_ROWS]]
        label = "row" if len(index) == 1 else "rows"
    elif pages is not None:
        shown = sorted({int(pages.iloc[i]) for i in index if pd.notna(pages.iloc[i])})[:MAX_SHOWN_ROWS]
        label = "page" if len(shown) == 1 else "pages"
    else:
        return ""
    more = f" and {len(index) - MAX_SHOWN_ROWS} more" if len(index) > MAX_SHOWN_ROWS else ""
    return f"{label} {', '.join(str(r) for r in shown)}{more}"


def _kind(value) -> str:
    if isinstance(value, bool):
        return "text"
    if isinstance(value, (int, float, np.integer, np.floating)):
        return "code" if digit_count(value) >= CODE_MIN_DIGITS else "number"
    text = str(value).strip()
    if _CODE.fullmatch(text):
        return "code"
    if _NUMBERISH.match(text):
        return "number"
    return "text"


_TEXT_DATE = re.compile(r"^\s*(\d{1,4})[./-](\d{1,2})[./-](\d{1,4})\s*$")


def _text_dates(values: pd.Series) -> str:
    """'dates written as text, day.month.year' when (nearly) every value is
    a date typed as text. Which part is the day is decided from values like
    25/3 (only one reading possible); never guessed."""
    texts = values.map(cell_text)
    parts = texts.map(lambda t: _TEXT_DATE.match(t))
    if parts.isna().mean() > 0.1 or parts.notna().sum() < 3:
        return ""
    matched = [m.groups() for m in parts.dropna()]
    if all(len(a) == 4 for a, _, _ in matched):
        order = "year-month-day"
    else:
        first_big = any(int(a) > 12 for a, _, _ in matched)
        second_big = any(int(b) > 12 for _, b, _ in matched)
        if first_big and not second_big:
            order = "day.month.year"
        elif second_big and not first_big:
            order = "month/day/year (US order)"
        else:
            order = "order of day and month unclear"
    return (f"DATES written as text, {order}; convert them with strptime or DuckDB strptime() "
            f"before comparing or sorting")


def _frequent(values: pd.Series) -> str:
    counts = values.map(lambda v: cell_text(v)).value_counts()
    if len(counts) <= FEW_VALUES:
        return "values: " + ", ".join(f'"{_short(v)}" ({c})' for v, c in counts.items())
    common = [(v, c) for v, c in counts.head(5).items() if c >= max(3, 0.03 * len(values))]
    if not common:
        return ""
    return "most common: " + ", ".join(f'"{_short(v)}" ({c})' for v, c in common)


def _numeric_profile(name, series, rows, pages, data_rows, notices) -> str:
    values = series[data_rows].dropna().astype(float)
    if values.empty:
        return "no values"
    text = f"{len(values)} numbers, {_number(values.min())} to {_number(values.max())}"
    if len(values) >= 5:
        size = values.abs()
        limit = max(OUTLIER_MIN, max(float(size.quantile(0.9)), 1.0) * OUTLIER_FACTOR)
        odd = values[size >= limit]
        if 0 < len(odd) <= max(1, MAX_OUTLIER_SHARE * len(values)):
            positions = [series.index.get_loc(i) for i in odd.index]
            where = _where(positions, rows, pages)
            normal = values[size < limit]
            digits = max(digit_count(v) for v in odd)
            text = (
                f"{len(normal)} numbers, {_number(normal.min())} to {_number(normal.max())}; "
                f"OUTLIERS: {len(odd)} value(s) with {digits} digits ({where}), far outside the rest "
                f"(probably a number or code typed into the wrong column). Leave them out of sums, "
                f"averages, min and max with ABS(\"{name}\") < {limit:.0f}, and mention them"
            )
            notices.append({"kind": "outlier", "column": name, "count": len(odd), "digits": digits, "where": where})
    return text


def _text_profile(series, data_rows) -> str:
    values = series[data_rows].dropna()
    values = values[values.map(lambda v: cell_text(v) != "")]
    if values.empty:
        return "no values"
    kinds = values.map(_kind).value_counts().to_dict()
    different = values.map(cell_text).nunique()
    if set(kinds) == {"code"}:
        lengths = values.map(lambda v: digit_count(v) or len(cell_text(v)))
        span = f"{lengths.min()}" if lengths.min() == lengths.max() else f"{lengths.min()} to {lengths.max()}"
        return f"{len(values)} digit codes ({span} digits, stored as text), {different} different"
    dates = _text_dates(values)
    if dates:
        return f"{len(values)} values, {dates}"
    if set(kinds) == {"text"}:
        text = f"{len(values)} text values, {different} different"
    else:
        names = {"number": "numbers stored as text", "code": "long digit codes", "text": "other text"}
        parts = [f"{kinds[k]} {names[k]}" for k in ("number", "code", "text") if kinds.get(k)]
        text = f"{len(values)} values, MIXED: " + ", ".join(parts)
    frequent = _frequent(values)
    if frequent:
        text += f"; {frequent}"
    if kinds.get("text"):
        separated = values.map(lambda v: isinstance(v, str) and bool(_SEPARATED.search(v))).sum()
        if separated >= 0.1 * len(values) and separated >= 5:
            text += f"; {separated} cells hold several parts (separated by commas, semicolons or line breaks)"
    return text


def _relation(name: str, df: pd.DataFrame, numeric: list[str]) -> str | None:
    """'"A" minus "B"' when an unnamed number column is (mostly) computed
    from two others: formula columns often lose their heading."""
    target = df[name]
    known = target.notna()
    if known.sum() < 10:
        return None
    others = [c for c in numeric if c != name and not str(c).startswith("column_")][:12]
    best, best_share = None, 0.0
    for a in others:
        for b in others:
            if a == b:
                continue
            x, y = df[a].astype(float).fillna(0), df[b].astype(float).fillna(0)
            for label, values in ((f'"{a}" minus "{b}"', x - y), (f'"{a}" plus "{b}"', x + y), (f'"{a}" times "{b}"', x * y)):
                share = float(np.isclose(values[known], target[known].astype(float)).mean())
                if share > best_share:
                    best, best_share = label, share
    return f"{best} (matches {best_share:.0%} of rows)" if best and best_share >= 0.8 else None


def profile_table(df: pd.DataFrame, rows: list | None = None) -> tuple[dict[str, str], list[str], list[dict]]:
    """(column profiles, notes about the whole table, notices for the user).

    `rows` are the sheet's own row numbers of the table's rows (spreadsheets
    and CSV), so a notice can say where to look. PDF tables use their
    source_page column instead."""
    profiles: dict[str, str] = {}
    table_notes: list[str] = []
    notices: list[dict] = []
    if df.empty:
        return profiles, table_notes, notices

    pages = df["source_page"] if "source_page" in df.columns else None
    data_rows = ~df["is_total_row"].astype(bool) if "is_total_row" in df.columns else pd.Series(True, index=df.index)
    numeric = [c for c in df.columns if c not in HELPER_COLUMNS and pd.api.types.is_numeric_dtype(df[c])
               and not pd.api.types.is_bool_dtype(df[c])]

    for col in df.columns:
        if col in HELPER_COLUMNS:
            continue
        series = df[col]
        try:
            if col in numeric:
                profile = _numeric_profile(col, series, rows, pages, data_rows, notices)
            elif pd.api.types.is_datetime64_any_dtype(series):
                values = series.dropna()
                profile = f"{len(values)} dates, {values.min():%Y-%m-%d} to {values.max():%Y-%m-%d}" if len(values) else "no values"
            elif pd.api.types.is_bool_dtype(series):
                profile = f"{int(series.sum())} true, {int((~series.astype(bool)).sum())} false"
            else:
                profile = _text_profile(series, data_rows)
        except Exception as e:  # a profile is a description: it must never stop a file
            profile = f"(not described: {type(e).__name__})"
        if str(col).startswith("column_") and series.notna().sum() >= 5:
            relation = _relation(col, df, numeric) if col in numeric else None
            profile += f"; this column has no heading in the file" + (f", it looks like {relation}" if relation else "")
            notices.append({"kind": "unnamed", "column": col, "relation": relation})
        text_col = f"{col}_text"
        if text_col in df.columns:
            profile += f'; {df[text_col].notna().sum()} cells were not numbers, they are kept in "{text_col}"'
        profiles[col] = profile

    try:
        content = [c for c in df.columns if c not in HELPER_COLUMNS]
        duplicates = int(df[content].astype(str).duplicated().sum())
    except Exception:
        duplicates = 0
    if duplicates >= 2:
        table_notes.append(
            f"{duplicates} rows are exact copies of an earlier row. Count them normally, but if the "
            f"question is about distinct items, say that duplicates exist"
        )
        notices.append({"kind": "duplicates", "count": duplicates})
    return profiles, table_notes, notices


# --- 3. Notices for the user -------------------------------------------------------------

_ROW_WORDS = {"row": "Zeile", "rows": "Zeilen", "page": "Seite", "pages": "Seiten", "and": "und", "more": "weitere"}


def _german_where(where: str) -> str:
    return " ".join(_ROW_WORDS.get(w.strip(","), w.strip(",")) + ("," if w.endswith(",") else "") for w in where.split())


def notice_text(notice: dict, language: str, file_name: str) -> str:
    """One notice as a short sentence in the user's language."""
    kind = notice.get("kind")
    table = notice.get("table_label") or ""
    column = notice.get("column", "")
    where = notice.get("where", "")
    en = language == "en"
    if kind == "outlier" or kind == "long_number":
        one = notice["count"] == 1
        if en:
            values = "1 value" if one else f"{notice['count']} values"
            return (
                f"Note: {file_name}{table}, column \"{column}\": {values} with {notice['digits']} digits "
                f"({where}) {'does' if one else 'do'}n't fit the rest of the column, probably a number or code "
                f"typed into the wrong column. Calculations leave {'it' if one else 'them'} out and say so."
            )
        values = "1 Wert" if one else f"{notice['count']} Werte"
        return (
            f"Hinweis: {file_name}{table}, Spalte „{column}“: {values} mit {notice['digits']} Stellen "
            f"({_german_where(where)}) {'passt' if one else 'passen'} nicht zum Rest der Spalte, vermutlich "
            f"eine Nummer in der falschen Spalte. Berechnungen lassen {'ihn' if one else 'sie'} weg und sagen das."
        )
    if kind == "duplicates":
        if en:
            return f"Note: {file_name}{table} has {notice['count']} rows that appear twice."
        return f"Hinweis: In {file_name}{table} kommen {notice['count']} Zeilen doppelt vor."
    if kind == "unnamed":
        relation = notice.get("relation")
        if en:
            extra = f" It looks like {relation}." if relation else ""
            return f"Note: {file_name}{table} has a column without a heading; it is called \"{column}\" here.{extra}"
        extra = ""
        if relation:
            german = re.sub(r'"([^"]*)"', r"„\1“", relation)
            german = german.replace(" times ", " mal ").replace("matches", "passt bei").replace("of rows", "der Zeilen")
            extra = f" Sie sieht aus wie {german}."
        return f"Hinweis: {file_name}{table} hat eine Spalte ohne Überschrift; sie heißt hier „{column}“.{extra}"
    if kind == "raw_table":
        if en:
            return f"Note: a table in {file_name}{table} could not be tidied and was kept exactly as text."
        return f"Hinweis: Eine Tabelle in {file_name}{table} konnte nicht aufbereitet werden und bleibt unverändert als Text."
    if kind == "skipped_sheet":
        if en:
            return f"Note: sheet \"{notice.get('sheet')}\" of {file_name} could not be read; the other sheets were."
        return f"Hinweis: Das Blatt „{notice.get('sheet')}“ in {file_name} war nicht lesbar; die anderen Blätter schon."
    return ""


def notice_summary(notice: dict) -> str:
    """The same notice as a short English line for the model's overview."""
    table = notice.get("table", "")
    kind = notice.get("kind")
    if kind in ("outlier", "long_number"):
        return f'{table}: column "{notice.get("column")}" has {notice["count"]} value(s) with {notice["digits"]} digits ({notice.get("where")}) that don\'t fit the column'
    if kind == "duplicates":
        return f"{table}: {notice['count']} duplicate rows"
    if kind == "unnamed":
        return f'{table}: column "{notice.get("column")}" has no heading' + (f", looks like {notice['relation']}" if notice.get("relation") else "")
    if kind == "raw_table":
        return f"{table}: kept as plain text (could not be tidied)"
    if kind == "skipped_sheet":
        return f'sheet "{notice.get("sheet")}" could not be read'
    return kind or ""
