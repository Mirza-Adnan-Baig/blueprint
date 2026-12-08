"""Reading printed inventory reports correctly (0.4.3).

A tester's real inventory protocol was read wrong in 0.4.1: "2 St. 33,10 €"
in one cell became the number 233,10, rows cut by a page break became two
rows, and the category line ("Zubehör") was glued to the article name. The
real file stays private; these tests use a made-up look-alike with fake
articles, built here with PyMuPDF: only lines between rows (no column
lines), two values per cell, and a row cut in half by a page break.
"""

import sys
from pathlib import Path

import pandas as pd
import pymupdf
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import smart_router  # noqa: E402
from cell_split import _join_lines, split_group_line, split_two_values  # noqa: E402
from german import convert_dataframe_numbers  # noqa: E402


# --- numbers are never glued together ---------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("2 St. 33,10 €", None),
    ("-1 St. 0,00 €", None),
    ("1 234,50 €", 1234.5),
    ("-135 Stück", -135.0),
    ("+12.305,50 €", 12305.5),
    ("EUR 12,50", 12.5),
])
def test_cell_with_two_values_is_not_one_number(text, expected):
    df = convert_dataframe_numbers(pd.DataFrame({"v": [text, "1,00 €"]}))
    value = df["v"].iloc[0]
    if expected is None:
        assert not isinstance(value, float) or pd.isna(value) or value != 233.10
        assert pd.to_numeric(pd.Series([value]), errors="coerce").isna().all()
    else:
        assert value == pytest.approx(expected)


# --- two values in one cell become two columns --------------------------------------

def test_quantity_and_price_cell_is_split():
    cells = ["2 St.\n33,10 €", "1 St. 4,99 €", "0 St.\n0,00 €"] + ["3 St.\n1,00 €"] * 5 + ["11,82 €", "n.v."]
    df = pd.DataFrame({"Erwartet": cells})
    out = split_two_values(df, "Erwartet")
    assert list(out.columns) == ["Erwartet St.", "Erwartet €", "Erwartet_text"]
    assert out["Erwartet St."].tolist()[:3] == ["2", "1", "0"]
    assert out["Erwartet €"].tolist()[:3] == ["33,10", "4,99", "0,00"]
    assert out["Erwartet €"].tolist()[8] == "11,82" and out["Erwartet St."].tolist()[8] is None
    assert out["Erwartet_text"].tolist()[9] == "n.v."


def test_ordinary_text_column_is_not_split():
    df = pd.DataFrame({"Artikel": ["Kabel 2 m", "Hülle blau", "Adapter 5 W", "Folie"]})
    assert split_two_values(df, "Artikel").equals(df)


# --- the category line becomes its own column ----------------------------------------

def test_group_line_is_split_off_only_for_repeating_values():
    cells = ["Zubehör\nKabel USB-C 1m"] * 5 + ["Hardware\nTelefon X"] * 3 + ["Zubehör\nSonstige SB -\nPapier"] * 2
    out = split_group_line(pd.DataFrame({"Artikel": cells}), "Artikel", "Warengruppe")
    assert list(out.columns) == ["Warengruppe", "Artikel"]
    assert set(out["Warengruppe"]) == {"Zubehör", "Hardware"}
    assert out["Artikel"].iloc[-1] == "Sonstige SB - Papier"


def test_names_without_group_lines_stay_whole():
    cells = [f"Artikel {i}\nVariante {i}" for i in range(8)]
    out = split_group_line(pd.DataFrame({"Artikel": cells}), "Artikel")
    assert list(out.columns) == ["Artikel"]


@pytest.mark.parametrize("lines, text", [
    (["Triple SIM-", "Karte"], "Triple SIM-Karte"),
    (["Toner TN-", "3480"], "Toner TN-3480"),
    (["Heftklammern 1.", "000 Stück"], "Heftklammern 1.000 Stück"),
    (["Daten-", "und Ladekabel"], "Daten- und Ladekabel"),
    (["Klapphülle Muster", "für Telefon"], "Klapphülle Muster für Telefon"),
])
def test_wrapped_lines_are_joined_the_way_they_read(lines, text):
    assert _join_lines(lines) == text


# --- rows cut by a page break ---------------------------------------------------------

HEADER = ["Artikel", "Artikelnr.", "EAN", "Erwartet", "Gezählt"]


def _row(group, name, number, ean, expected, counted):
    return [f"{group}\n{name}", number, ean, expected, counted]


def _found(pages: list[list[list[str]]]) -> list[dict]:
    return [{"page": n, "index_on_page": 0, "rows": [HEADER] + rows, "heading": ""} for n, rows in enumerate(pages, 1)]


def _body(n: int) -> list[list[str]]:
    return [_row("Zubehör", f"Hülle {i}", f"9{i:04d}", f"400000000{i:04d}", "1 St.\n4,99 €", "0 St.\n0,00 €") for i in range(n)]


def test_row_cut_with_values_on_the_old_page_is_joined():
    page1 = _body(4) + [["Zubehör\nBookcase", "", "", "1 St.\n4,18 €", "0 St.\n0,00 €"]]
    page2 = [["Muster für\nTelefon A34", "81933", "4000000819331", "", ""]] + _body(2)
    (df, _), = smart_router._merge_page_tables(_found([page1, page2]), "Warengruppe")
    assert len(df) == 7
    joined = df.iloc[4]
    assert joined["Artikel"] == "Bookcase Muster für Telefon A34"
    assert joined["Artikelnr."] == "81933" and joined["Erwartet €"] == pytest.approx(4.18)
    assert df.iloc[5]["Warengruppe"] == "Zubehör" and df.iloc[5]["Erwartet St."] == 1


def test_row_cut_with_number_printed_on_both_pages_is_joined():
    page1 = _body(4) + [_row("Zubehör", "Kabel USB-C auf", "87575", "4000000875757", "9 St.\n39,24 €", "6 St.\n26,16 €")]
    page2 = [["Lightning 1m\nRetail-Box - black", "87575", "4000000875757", "", ""]] + _body(2)
    (df, _), = smart_router._merge_page_tables(_found([page1, page2]), "Warengruppe")
    assert len(df) == 7
    assert df.iloc[4]["Artikel"] == "Kabel USB-C auf Lightning 1m Retail-Box - black"
    assert str(df.iloc[4]["Artikelnr."]) == "87575"


def test_next_row_keeps_its_own_group_and_quantity():
    page1 = _body(4) + [["Zubehör\nCase", "84615", "4000000000099", "1 St.\n5,49 €", "0 St.\n0,00 €"]]
    page2 = [["Telefon S24 - black", "", "", "", ""],
             ["Zubehör\nMagnetic Case", "84615\n88235", "4000000000099\n4000000882359", "1 St.\n9,49 €", "0 St.\n0,00 €"]]
    page2 += _body(2)
    (df, _), = smart_router._merge_page_tables(_found([page1, page2]), "Warengruppe")
    assert len(df) == 8
    row = df.iloc[5]
    assert row["Warengruppe"] == "Zubehör" and row["Erwartet St."] == 1
    assert str(row["Artikelnr."]) == "88235"


def test_a_complete_row_after_a_break_is_not_joined():
    page1 = _body(5)
    page2 = [_row("Zubehör", "Other", "12345", "4000000012345", "2 St.\n9,98 €", "2 St.\n9,98 €")] + _body(2)
    (df, _), = smart_router._merge_page_tables(_found([page1, page2]), "Warengruppe")
    assert len(df) == 8


# --- Excel: a group row over the real header row --------------------------------------

def test_excel_group_row_over_header_row():
    grid = [
        ["Inventur Filiale Beispiel", None, None, None, None, None],
        ["Differenzliste, Seiten 1-3", None, None, None, None, None],
        [None, None, "Erwartet", None, "Gezählt", None],
        ["Artikel", "EAN", "St.", "€", "St.", "€"],
        ["Hülle", "4000000000001", 2, 9.98, 1, 4.99],
        ["Kabel", "4000000000002", 1, 5.49, 1, 5.49],
    ]
    tables, _ = smart_router._tables_from_grid(grid, "Liste", 'sheet "Liste"')
    (name, df, info), = tables
    assert list(df.columns) == ["Artikel", "EAN", "Erwartet St.", "Erwartet €", "Gezählt St.", "Gezählt €"]
    assert len(df) == 2
    assert "Inventur Filiale Beispiel" in info["heading"]


def test_excel_names_already_carrying_the_group_stay():
    grid = [
        [None, "Erwartet", None],
        ["Artikel", "Erwartet St.", "Erwartet €"],
        ["Hülle", 2, 9.98],
        ["Kabel", 1, 5.49],
    ]
    (name, df, info), = smart_router._tables_from_grid(grid, "L", "x")[0]
    assert list(df.columns) == ["Artikel", "Erwartet St.", "Erwartet €"]


def test_plain_text_table_header_is_not_mistaken_for_a_group_row():
    grid = [["Name", "Stadt"], ["Anna", "Berlin"], ["Ben", "Köln"]]
    (name, df, info), = smart_router._tables_from_grid(grid, "L", "x")[0]
    assert list(df.columns) == ["Name", "Stadt"] and len(df) == 2


# --- a whole look-alike PDF ------------------------------------------------------------

COLUMNS = [40, 230, 300, 400, 480, 560]


FONT = pymupdf.Font("cjk")  # built into PyMuPDF, has € and umlauts
NL = chr(10)


def _text(page, x, y, text):
    page.insert_font(fontname="F0", fontbuffer=FONT.buffer)
    page.insert_text((x, y), text, fontsize=7, fontname="F0")


def _draw_row(page, y, cells, height, header=False):
    """Boxed cells. (The real report has only lines between rows; PyMuPDF
    gets its column edges from the barcodes drawn in the cells, which is
    more than a test needs.)"""
    for x, x_next, text in zip(COLUMNS, COLUMNS[1:], cells):
        page.draw_rect(pymupdf.Rect(x, y, x_next, y + height), width=0.5)
        for k, line in enumerate(text.split(NL)):
            _text(page, x + 2, y + 10 + 9 * k, line)


def _amount(count: int) -> str:
    return f"{count} St.{NL}{count * 4.5:.2f} €".replace(".", ",").replace("St,", "St.")


def _inventory_pdf(path: Path) -> None:
    doc = pymupdf.open()
    rows = []
    for i in range(40):
        rows.append(_row("Zubehör" if i % 4 else "Hardware", f"Artikel Nummer {i}", f"7{i:04d}", f"400000007{i:04d}",
                         _amount(i % 3 + 1), _amount(i % 2)))
    cut_top = [f"Zubehör{NL}Geteilter Artikel", "", "", _amount(3), _amount(1)]
    cut_bottom = ["zweite Zeile - grau", "79999", "4000000079999", "", ""]
    pages = [rows[:20] + [cut_top], [cut_bottom] + rows[20:]]
    for content in pages:
        page = doc.new_page(width=600, height=842)
        _text(page, 40, 40, "Differenzliste")
        y = 60
        _draw_row(page, y, HEADER, 16, header=True)
        y += 16
        for cells in content:
            height = 9 * max(c.count(NL) + 1 for c in cells) + 6
            _draw_row(page, y, cells, height)
            y += height
    doc.save(path)


def test_look_alike_inventory_pdf_is_read_exactly(tmp_path):
    path = tmp_path / "inventur.pdf"
    _inventory_pdf(path)
    found = smart_router._ruled_tables(path)
    assert {t["page"] for t in found} == {1, 2}
    (df, info), = smart_router._merge_page_tables(found, "Warengruppe")
    assert len(df) == 41
    assert list(df.columns)[:8] == ["Warengruppe", "Artikel", "Artikelnr.", "EAN",
                                    "Erwartet St.", "Erwartet €", "Gezählt St.", "Gezählt €"]
    cut = df[df["Artikelnr."].astype(str) == "79999"].iloc[0]
    assert cut["Artikel"] == "Geteilter Artikel zweite Zeile - grau"
    assert cut["Erwartet St."] == 3 and cut["Erwartet €"] == pytest.approx(13.5)
    assert set(df["Warengruppe"]) == {"Zubehör", "Hardware"}
    assert df["Erwartet €"].sum() == pytest.approx(sum((i % 3 + 1) * 4.5 for i in range(40)) + 13.5)


def test_look_alike_pdf_through_the_whole_reader(tmp_path):
    path = tmp_path / "inventur.pdf"
    _inventory_pdf(path)
    result = smart_router.ingest_file(path)
    (df,) = [t for t in result.tables.values() if "Erwartet €" in t.columns]
    assert len(df) == 41
    assert "Gruppe" in df.columns  # the fake report never says "Warengruppe"
    assert df["Gezählt €"].sum() == pytest.approx(sum((i % 2) * 4.5 for i in range(40)) + 4.5)
