"""
Cells that hold more than one thing, split into their own columns.

Reports printed from inventory, order or accounting software often put two
values into one table cell, one per line:

    Erwartet          Artikel
    2 St.             Zubehör
    33,10 €           Kabelloses Ladegerät 15W - weiß

Read as one value, "2 St. 33,10 €" is neither a quantity nor a price (and
gluing its digits together gives 233,10, a number that isn't in the file).
So, before numbers are read:

  1. Two values with units. When most cells of a column are "<number>
     <unit> <number> <unit>" with the same two units, the column becomes
     two: "Erwartet St." and "Erwartet €". A cell holding only one of the two
     ("11,82 €") goes to the matching column. A cell that fits neither stays
     visible in "<column>_text", nothing is dropped.

  2. A short group line on top. When most cells of a text column start with
     a line from a small set of repeating values (Hardware, Zubehör) and
     continue with varying text, that first line becomes its own column
     (named "Warengruppe" when the document uses that word, else "Gruppe").

Line breaks come from PDFs (PyMuPDF keeps them per cell) and from Excel
cells with Alt+Enter. Rule 1 also works without line breaks ("2 St. 33,10 €"
typed in one line of a CSV). Nothing depends on a column name.
"""

from __future__ import annotations

import re
from collections import Counter

import pandas as pd

_NUM = r"[+-]?\d+(?:[.  ]\d{3})*(?:,\d+)?|[+-]?\d+(?:,\d{3})*(?:\.\d+)?"
# Only units of quantities and money: "30 x 40 cm", "2 % 10 Tage" or
# "1 Std 30 Min" are one value each, not two.
_UNITS = (
    "St", "St.", "Stk", "Stk.", "Stck", "Stck.", "Stück", "Pck", "Pck.", "Pkt", "Pkt.", "Paar",
    "€", "EUR", "Euro", "$", "USD", "£", "CHF",
    "kg", "g", "t", "l", "ml", "m", "cm", "mm", "m²", "m2", "m³", "m3", "kWh",
)
_UNIT = "(?:" + "|".join(sorted((re.escape(u) for u in _UNITS), key=len, reverse=True)) + r")(?![\w.])"
_TWO = re.compile(rf"^\s*({_NUM})\s*({_UNIT})\s+({_NUM})\s*({_UNIT})\s*$")
_ONE = re.compile(rf"^\s*({_NUM})\s*({_UNIT})\s*$")

_GROUP_WORD = re.compile(r"^(?=.*[A-Za-zÄÖÜäöüß]{3})(?!.*\d{1,2}\.\d{1,2}\.)[^\d]*$")

MIN_SHARE = 0.8          # share of filled cells that must follow the pattern
MAX_GROUPS = 12          # a group line takes at most this many different values
MAX_GROUP_SHARE = 0.25   # ... and at most this share of the rows are different


def _filled(series: pd.Series) -> pd.Series:
    return series[series.map(lambda v: isinstance(v, str) and v.strip() != "")]


def _unit_key(unit: str) -> str:
    return unit.lower().rstrip(".")


def _free_name(df: pd.DataFrame, name: str) -> str:
    candidate, n = name, 2
    while candidate in df.columns:
        candidate = f"{name} ({n})"
        n += 1
    return candidate


def split_two_values(df: pd.DataFrame, col: str) -> pd.DataFrame:
    """Column `col` as two columns, if its cells hold two values with units."""
    series = df[col]
    if not (pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)):
        return df
    filled = _filled(series)
    others = int(series.map(lambda v: not isinstance(v, str) and v is not None and not pd.isna(v)).sum())
    if len(filled) < 2:
        return df
    pairs = filled.map(lambda v: _TWO.match(" ".join(v.split())))
    matched = pairs[pairs.map(bool)]
    if len(matched) < MIN_SHARE * (len(filled) + others):
        return df
    keys = Counter((_unit_key(m.group(2)), _unit_key(m.group(4))) for m in matched)
    (first, second), count = keys.most_common(1)[0]
    if first == second or count < MIN_SHARE * len(filled):
        return df
    spelling = {
        key: Counter(m.group(i) for m in matched for i in (2, 4) if _unit_key(m.group(i)) == key).most_common(1)[0][0]
        for key in (first, second)
    }
    name_a = _free_name(df, f"{col} {spelling[first]}")
    name_b = _free_name(df, f"{col} {spelling[second]}")
    a, b, rest = [None] * len(df), [None] * len(df), [None] * len(df)
    for position, value in enumerate(series):
        if not isinstance(value, str):
            if value is not None and not pd.isna(value):
                rest[position] = value  # a number or date already in the column stays visible
            continue
        if not value.strip():
            continue
        text = " ".join(value.split())
        two, one = _TWO.match(text), _ONE.match(text)
        if two and (_unit_key(two.group(2)), _unit_key(two.group(4))) == (first, second):
            a[position], b[position] = two.group(1), two.group(3)
        elif one and _unit_key(one.group(2)) == first:
            a[position] = one.group(1)
        elif one and _unit_key(one.group(2)) == second:
            b[position] = one.group(1)
        else:
            rest[position] = value
    at = df.columns.get_loc(col)
    df = df.drop(columns=[col])
    df.insert(at, name_a, pd.Series(a, index=df.index, dtype=object))
    df.insert(at + 1, name_b, pd.Series(b, index=df.index, dtype=object))
    if any(r is not None for r in rest):
        df.insert(at + 2, _free_name(df, f"{col}_text"), pd.Series(rest, index=df.index, dtype=object))
    return df


_LINKING = {"und", "oder", "bzw.", "sowie", "and", "or"}


def _join_lines(lines: list[str]) -> str:
    """Lines of a wrapped cell as one text: "SIM-" + "Karte" is "SIM-Karte",
    "für" + "Samsung" is "für Samsung"."""
    text = ""
    for line in lines:
        word = line.split(" ", 1)[0].lower()
        glued = (
            # "SIM-" + "Karte", "TN-" + "3480", "Online-" + "shop" (not "Daten-" + "und Ladekabel")
            (text.endswith("-") and len(text) > 1 and text[-2].isalnum()
             and (line[:1].isupper() or line[:1].isdigit() or (line[:1].islower() and word not in _LINKING)))
            # "1." + "000 Stück", "3." + "5mm"
            or (text.endswith(".") and len(text) > 1 and text[-2].isdigit() and line[:1].isdigit())
        )
        if glued:
            text += line
        else:
            text = f"{text} {line}" if text else line
    return text


def split_group_line(df: pd.DataFrame, col: str, group_name: str = "Gruppe") -> pd.DataFrame:
    """A first line from a small set of repeating values as its own column."""
    series = df[col]
    if not (pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)):
        return df
    filled = _filled(series)
    multi = filled[filled.map(lambda v: len([x for x in v.split("\n") if x.strip()]) >= 2)]
    if len(filled) < 4 or len(multi) < MIN_SHARE * len(filled):
        return df
    firsts = multi.map(lambda v: next(x.strip() for x in v.split("\n") if x.strip()))
    counts = Counter(firsts)
    common = {value for value, n in counts.items() if n >= 2 and _GROUP_WORD.match(value)}
    covered = sum(counts[v] for v in common)
    if (not common or len(common) > MAX_GROUPS or len(common) > MAX_GROUP_SHARE * len(multi)
            or covered < MIN_SHARE * len(multi) or any(len(v) > 40 for v in common)):
        return df
    groups, texts = [], []
    for value in series:
        lines = [x.strip() for x in value.split("\n") if x.strip()] if isinstance(value, str) else []
        if len(lines) >= 2 and lines[0] in common:
            groups.append(lines[0])
            texts.append(_join_lines(lines[1:]))
        else:
            groups.append(None)
            texts.append(_join_lines(lines) if lines else value)
    at = df.columns.get_loc(col)
    df = df.copy()
    df[col] = pd.Series(texts, index=df.index, dtype=object)
    df.insert(at, _free_name(df, group_name), pd.Series(groups, index=df.index, dtype=object))
    return df


def flatten_lines(value):
    """A multi-line cell as one line, the way it reads."""
    if isinstance(value, str) and "\n" in value:
        return _join_lines([x.strip() for x in value.split("\n") if x.strip()])
    return value
