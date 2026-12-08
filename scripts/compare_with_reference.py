"""
Checks how exactly a document is read, against an Excel file someone made
by hand from the same document.

  .venv/bin/python scripts/compare_with_reference.py <document> <reference.xlsx> [--sheet NAME]

It reads both the way the assistant does, takes the table of the document
whose columns match the reference sheet best, and compares:

  - the number of rows
  - the sum of every number column both have
  - row by row, every column both have (text without extra spaces,
    numbers to the cent)

No model is involved: this only checks reading. Use it after a change to
the reader, or when a user says "the numbers are wrong", with a reference
the user made. Keep the files outside the repo (they are real data).
Exit code 0 when everything matches, 1 when something differs.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from smart_router import ingest_file  # noqa: E402

SKIP = {"source_page", "is_total_row"}


def _number(value):
    if value is None or value is pd.NA or (isinstance(value, float) and pd.isna(value)):
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def _text(value) -> str:
    if value is None or value is pd.NA or (not isinstance(value, str) and pd.isna(value)):
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value).split())


def _same(a, b) -> bool:
    na, nb = _number(a), _number(b)
    if na is not None and nb is not None:
        return na == nb
    return _text(a) == _text(b)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("document", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--sheet", help="sheet of the reference (default: the first table found)")
    parser.add_argument("--show", type=int, default=20, help="how many differing rows to list")
    args = parser.parse_args()

    reference = ingest_file(args.reference)
    ref_name = next((n for n in reference.tables if args.sheet is None or n.lower() == args.sheet.lower()), None)
    if ref_name is None:
        print(f"No sheet {args.sheet!r} in {args.reference.name}: {', '.join(reference.tables)}")
        return 1
    ref = reference.tables[ref_name]
    ref_columns = [c for c in ref.columns if c not in SKIP]

    document = ingest_file(args.document)
    if not document.tables:
        print(f"No tables found in {args.document.name}.")
        return 1
    name, ours = max(document.tables.items(), key=lambda item: len(set(item[1].columns) & set(ref_columns)))
    shared = [c for c in ref_columns if c in ours.columns]
    print(f"Reference: {args.reference.name}, {ref_name}: {len(ref)} rows")
    print(f"Document:  {args.document.name}, table at {document.table_info.get(name, {}).get('where', '?')}: {len(ours)} rows")
    print(f"Compared columns: {', '.join(shared) or '(none in common)'}")
    if not shared:
        return 1

    problems = 0
    if len(ref) != len(ours):
        print(f"ROWS DIFFER: reference {len(ref)}, document {len(ours)}")
        problems += 1
    for column in shared:
        if pd.api.types.is_numeric_dtype(ref[column]) and pd.api.types.is_numeric_dtype(ours[column]):
            a, b = round(float(ref[column].sum()), 2), round(float(ours[column].sum()), 2)
            print(f"  sum {column}: reference {a}, document {b}{'' if a == b else '   <-- DIFFERENT'}")
            problems += a != b

    shown = 0
    for i in range(min(len(ref), len(ours))):
        bad = [(c, ref[c].iloc[i], ours[c].iloc[i]) for c in shared if not _same(ref[c].iloc[i], ours[c].iloc[i])]
        if bad:
            problems += 1
            if shown < args.show:
                shown += 1
                page = ours["source_page"].iloc[i] if "source_page" in ours.columns else "?"
                details = "; ".join(f"{c}: {_text(a)!r} vs {_text(b)!r}" for c, a, b in bad)
                print(f"  row {i + 1} (page {page}): {details[:400]}")
    print("Everything matches." if not problems else f"{problems} difference(s).")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
