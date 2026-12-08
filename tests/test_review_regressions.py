"""Cases a review of 0.4.3 found before release: other document types must
not be hurt by the new inventory-report rules."""

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import export_check  # noqa: E402
import smart_router  # noqa: E402
from cell_split import split_group_line, split_two_values  # noqa: E402
from german import convert_dataframe_numbers  # noqa: E402
from tidy import tidy  # noqa: E402


def _found(pages):
    header = ["Artikel", "Menge", "Preis", "Rabatt"]
    return [{"page": n, "index_on_page": 0, "rows": [header] + rows, "heading": ""} for n, rows in enumerate(pages, 1)]


def test_two_complete_rows_at_a_page_break_stay_two_rows():
    page1 = [[f"Art{i}", str(i), f"{i},00", "5%"] for i in range(1, 10)] + [["Art10", "1", "5,00", ""]]
    page2 = [["Art11", "3", "6,00", "5%"], ["Art12", "2", "7,00", "5%"]]
    (df, _), = smart_router._merge_page_tables(_found([page1, page2]))
    assert len(df) == 12
    assert df["Menge"].sum() == sum(range(1, 10)) + 1 + 3 + 2


def test_rows_with_an_empty_first_column_are_not_joined():
    header = ["Pos", "Artikel", "Menge"]
    page1 = [[str(i), f"A{i}", str(i)] for i in range(1, 6)]
    page2 = [["", "A6", "6"], ["7", "A7", "7"]]
    found = [{"page": n, "index_on_page": 0, "rows": [header] + rows, "heading": ""} for n, rows in enumerate([page1, page2], 1)]
    (df, _), = smart_router._merge_page_tables(found)
    assert len(df) == 7


def test_spill_line_stays_when_the_column_usually_has_two_lines():
    previous = ["Kabel", "11111\n4000000000011", "1 St."]
    following = ["Kabel blau", "11111\n4000000000028", "2 St."]
    smart_router._join_piece(previous, ["rest", "", ""], following, usual_lines=[1, 2, 1])
    assert following[1] == "11111\n4000000000028"


def test_pandas_csv_header_with_empty_corner_is_kept():
    grid = [[None, "Name", "Ort", "Abteilung"], [1, "Müller", "Berlin", "Vertrieb"], [2, "Schulz", "Köln", "Einkauf"]]
    (name, df, info), = smart_router._tables_from_grid(grid, "L", "x")[0]
    assert len(df) == 2
    assert "Name" in df.columns and "Ort" in df.columns


def test_numbers_already_in_a_split_column_are_kept():
    cells = ["2 St. 3,10 €"] * 8 + [5.0, 7.0]
    out = split_two_values(pd.DataFrame({"E": cells}), "E")
    kept = out.drop(columns=[c for c in out.columns if c in ("E St.", "E €")])
    assert sorted(v for v in kept.iloc[:, 0] if v is not None) == [5.0, 7.0]


@pytest.mark.parametrize("cell", ["30 x 40 cm", "2 % 10 Tage", "1 Std 30 Min"])
def test_ordinary_measures_are_not_split(cell):
    df = pd.DataFrame({"M": [cell] * 6})
    assert list(split_two_values(df, "M").columns) == ["M"]


def test_dates_are_not_taken_as_groups():
    cells = [f"0{d}.12.2026\nBuchung {i}" for d in range(1, 5) for i in range(4)]
    assert list(split_group_line(pd.DataFrame({"B": cells}), "B").columns) == ["B"]


@pytest.mark.parametrize("text, expected", [
    ("Differenz: – 12,00 €", "Differenz: -12,00 €"),
    ("| – 2 St. |", "| -2 St. |"),
])
def test_a_spaced_minus_keeps_its_sign(text, expected):
    assert tidy(text) == expected


def test_minus_with_a_space_still_parses():
    df = convert_dataframe_numbers(pd.DataFrame({"v": ["- 12,50", "3,00"]}))
    assert df["v"].tolist() == [-12.5, 3.0]


@pytest.mark.parametrize("question", [
    "Exportiere die Differenzen zum Beispiel als Excel",
    "Gib mir das im Excel-Format",
    "Gleiche das PDF mit der Excel ab, so wie letzte Woche",
])
def test_everyday_words_do_not_make_a_template(question):
    pdf = {"alias": "d1", "name": "a.pdf"}
    xlsx = {"alias": "d2", "name": "b.xlsx"}
    assert export_check.template_alias(question, [pdf, xlsx]) is None


def test_a_template_sharing_articles_is_not_refused_when_the_source_matches_too():
    assert not export_check.copied_from_template({"d1": 100, "d2": 100}, "d2", 100)
    assert export_check.copied_from_template({"d1": 3, "d2": 100}, "d2", 100)


def test_eans_are_told_apart():
    a = pd.DataFrame({"EAN": ["4000000000011", "4000000000028"], "Menge": [1, 2]})
    b = pd.DataFrame({"EAN": ["4000000000035", "4000000000042"], "Menge": [1, 2]})
    assert export_check.row_sources(a, {"d1": [b]}) == {"d1": 0}


def test_another_table_on_a_ruled_page_survives():
    ruled = [{"page": 1, "rows": [["Rechnungsnr.", "Datum"], ["R-1001", "01.12.2026"]]}]
    items = {"page": 1, "rows": [["Pos", "Artikel", "Menge"], ["1", "Schraube", "100"], ["2", "Mutter", "50"]]}
    same = {"page": 1, "rows": [["Rechnungsnr.", "Datum"], ["R-1001", "01.12.2026"]]}
    assert not smart_router._covered_by_ruled(items, ruled)
    assert smart_router._covered_by_ruled(same, ruled)


def test_plain_names_with_backslash_in_a_heading():
    tables = {"d1": [{"name": "table1", "where": "page 2", "heading": r"Liste C:\temp"}]}
    out = export_check.plain_names("Aus table1.", [{"alias": "d1", "name": "x.pdf"}], tables)
    assert r"C:\temp" in out
