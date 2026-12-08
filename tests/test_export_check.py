"""Download files and answers checked by code (0.4.3)."""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import export_check  # noqa: E402

PDF = {"alias": "d1", "name": "Inventurprotokoll.pdf", "doc_id": "x1"}
XLSX = {"alias": "d2", "name": "Muster_Differenzliste.xlsx", "doc_id": "x2"}


def test_export_names_are_numbered_per_chat():
    names = [export_check.next_export_name("chat-a", "Liste", "xlsx") for _ in range(3)]
    assert names == ["Liste_export.xlsx", "Liste_export_2.xlsx", "Liste_export_3.xlsx"]
    assert export_check.next_export_name("chat-b", "Liste", "xlsx") == "Liste_export.xlsx"
    assert export_check.next_export_name("chat-a", "Liste", "csv") == "Liste_export.csv"


def test_template_is_the_spreadsheet_next_to_a_pdf():
    question = "Mach aus dem PDF eine Excel wie in der Vorlage"
    assert export_check.template_alias(question, [PDF, XLSX]) == "d2"


def test_template_named_in_the_question():
    other = {"alias": "d2", "name": "Muster.pdf", "doc_id": "x3"}
    assert export_check.template_alias("Nimm Muster als Vorlage", [PDF, other]) == "d2"


def test_no_template_without_template_words_or_with_one_file():
    assert export_check.template_alias("Vergleiche beide Dateien", [PDF, XLSX]) is None
    assert export_check.template_alias("Wie in der Vorlage", [PDF]) is None


def _source() -> pd.DataFrame:
    return pd.DataFrame({
        "Artikel": [f"Artikel {i}" for i in range(10)],
        "EAN": [f"40000000{i:05d}" for i in range(10)],
        "Erwartet St.": [i % 3 + 1 for i in range(10)],
        "Erwartet €": [round((i % 3 + 1) * 4.99, 2) for i in range(10)],
        "source_page": [1] * 10,
    })


def _template() -> pd.DataFrame:
    return pd.DataFrame({
        "Artikel": [f"Vorlage {i}" for i in range(4)],
        "EAN": [f"49999999{i:05d}" for i in range(4)],
        "Erwartet St.": [7, 8, 9, 10],
        "Erwartet €": [1.5, 2.5, 3.5, 4.5],
    })


def test_rows_copied_from_the_template_are_found():
    export = _template().rename(columns={"EAN": "EAN-Code"})
    sources = export_check.row_sources(export, {"d1": [_source()], "d2": [_template()]})
    assert sources == {"d1": 0, "d2": 4}


def test_rows_taken_from_the_source_are_found_even_in_another_layout():
    export = _source()[["Erwartet €", "Artikel", "EAN"]].copy()
    export["Erwartet €"] = export["Erwartet €"].map(lambda v: f"{v:.2f}".replace(".", ","))  # as text, German
    sources = export_check.row_sources(export, {"d1": [_source()], "d2": [_template()]})
    assert sources == {"d1": 10, "d2": 0}


def test_internal_names_become_file_names_and_headings():
    tables = {
        "d1": [{"name": "table4", "where": "pages 26-38", "heading": "Differenzliste / Seite 26"}],
        "d2": [{"name": "Differenzliste", "where": 'sheet "Differenzliste"', "heading": ""}],
    }
    answer = 'Aus `d1."table4"` gelesen, dann table4 mit d2 verglichen. Berechnet aus: d1, table4.'
    out = export_check.plain_names(answer, [PDF, XLSX], tables)
    assert "table4" not in out and "d1" not in out and "d2" not in out
    assert "Differenzliste (S. 26-38)" in out
    assert '"Inventurprotokoll.pdf"' in out and '"Muster_Differenzliste.xlsx"' in out
    assert export_check.plain_names("Berechnet aus: d1.", [PDF], {}) == 'Berechnet aus: "Inventurprotokoll.pdf".'


def test_plain_names_leave_ordinary_words_alone():
    tables = {"d1": [{"name": "Bestand", "where": "page 1", "heading": "Bestand"}]}
    text = "Der Bestand von Artikel D1-Kabel und d10 bleibt."
    assert export_check.plain_names(text, [PDF], tables) == text


def test_checked_export_refuses_a_copied_template(tmp_path, monkeypatch):
    import pipeline_api

    path = tmp_path / "out.xlsx"
    _template().to_excel(path, index=False)
    frames = {"x1": {"table4": _source()}, "x2": {"Differenzliste": _template()}}
    monkeypatch.setattr(pipeline_api.data_layer, "table_frames", lambda doc_id: frames[doc_id])
    question = "Bitte das PDF als Excel wie in der Vorlage"
    assert pipeline_api._checked_export([PDF, XLSX], question, str(path)) is None

    _source().drop(columns="source_page").to_excel(path, index=False)
    note = pipeline_api._checked_export([PDF, XLSX], question, str(path))
    assert '10 of them in "Inventurprotokoll.pdf"' in note and "only the layout template" in note
