"""
Offline tests: no Ollama, no Open WebUI, no internet needed. The model is
replaced by a scripted stand-in, so these tests check the pipeline's own
logic: reading files, German numbers, finding tables, the sandbox,
language handling, routing between several documents, downloads, and the
Open WebUI function. How well the real model answers is checked on the
Mac with scripts/model_check.py (SETUP.md step 10).

Run:  uv run pytest -q
"""

import asyncio
import base64
import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pymupdf
import pytest
from openpyxl import Workbook

import config
import data_layer
import execution_sandbox
import prompts
import registry
import smart_router
from execution_sandbox import UnsafeCodeError, run_generated_code, validate_code
from german import to_numeric_german_aware
from language import detect_language
from smart_router import IngestError, ingest_file

HEADER = ("Artikelnr", "Bezeichnung", "Lager", "Menge", "Einzelpreis")
ROWS = [
    (f"0{12340 + i}", f"Artikel {i}", ["Berlin", "Hamburg", "München"][i % 3],
     f"{(i * 137) % 3000 + 50:,}".replace(",", "."), f"{(i * 7) % 90 + 1},{i % 100:02d}")
    for i in range(60)
]
XS = [50, 140, 300, 390, 470, 545]


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    db = tmp_path / "duckdb"
    db.mkdir()
    monkeypatch.setattr(data_layer, "DUCKDB_DIR", db)
    monkeypatch.setattr(config, "DUCKDB_DIR", db)
    monkeypatch.setattr(config, "STORAGE_DIR", tmp_path)
    exports = tmp_path / "exports"
    exports.mkdir()
    monkeypatch.setattr(config, "EXPORT_DIR", exports)
    return db


def _csv(tmp_path, name, content, encoding="utf-8"):
    path = tmp_path / name
    path.write_bytes(content.encode(encoding))
    return path


def _load(tmp_path, doc_id, name, content):
    data_layer.load_into_duckdb(doc_id, ingest_file(_csv(tmp_path, name, content)))


def _ruled_pdf(path, pages_rows, lines=True):
    with pymupdf.open() as doc:
        for rows in pages_rows:
            page = doc.new_page()
            top = 70
            for n, row in enumerate(rows):
                for x, value in zip(XS, row):
                    page.insert_text((x + 4, top + 15 + n * 20), value, fontsize=9)
            if lines:
                bottom = top + len(rows) * 20
                for n in range(len(rows) + 1):
                    page.draw_line((XS[0], top + n * 20), (XS[-1], top + n * 20))
                for x in XS:
                    page.draw_line((x, top), (x, bottom))
        doc.save(path)


# --- German numbers -------------------------------------------------------------

def test_german_decimal_comma():
    assert list(to_numeric_german_aware(pd.Series(["1.234,56", "2.500,00", "750,00"]))) == [1234.56, 2500.00, 750.00]


def test_german_thousands_without_decimals():
    result = to_numeric_german_aware(pd.Series(["1.234", "2.500", "750"]))
    assert result.sum() == 4484


def test_us_format_still_recognised():
    assert list(to_numeric_german_aware(pd.Series(["1,234.50", "2,000.25", "12.5"]))) == [1234.5, 2000.25, 12.5]


def test_currency_and_units_are_stripped():
    assert list(to_numeric_german_aware(pd.Series(["1.234,56 €", "12,00 EUR", "3 Stk."]))) == [1234.56, 12.0, 3.0]


def test_real_numbers_are_never_reparsed():
    assert list(to_numeric_german_aware(pd.Series([1.125, 3.375, "2.500"], dtype=object))) == [1.125, 3.375, 2500]


# --- Language ----------------------------------------------------------------------

@pytest.mark.parametrize("question,expected", [
    ("What is the total Menge in Lager Hamburg?", "en"),
    ("How many items are in the invoice?", "en"),
    ("Wie viele Artikel sind auf Lager?", "de"),
    ("Was steht in der Kündigungsfrist?", "de"),
    ("Show me the stock in München please", "en"),
    ("Summe der Menge für Berlin", "de"),
    ("what does Lieferschein mean", "en"),
    ("Und für Hamburg?", "de"),
    ("and for Hamburg?", "en"),
])
def test_question_language(question, expected):
    assert detect_language(question) == expected


def test_language_without_evidence_follows_the_previous_question():
    assert detect_language("4711?", previous="en") == "en"
    assert detect_language("4711?") == "de"


# --- Spreadsheets and CSV ----------------------------------------------------------

def test_excel_keeps_numbers_and_dates(tmp_path):
    xlsx = tmp_path / "lager.xlsx"
    pd.DataFrame({
        "Artikel": ["A", "B"],
        "Gewicht": [1.125, 3.375],
        "Menge (Text)": ["1.234", "2.500"],
        "Datum": pd.to_datetime(["2026-01-05", "2026-02-10"]),
    }).to_excel(xlsx, index=False)
    table = ingest_file(xlsx).tables["Sheet1"]
    assert list(table["Gewicht"]) == [1.125, 3.375]
    assert list(table["Menge (Text)"]) == [1234, 2500]
    assert pd.api.types.is_datetime64_any_dtype(table["Datum"])


def _messy_workbook(path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Bestand"
    ws["A1"] = "Lagerliste Filiale Nord"
    ws.merge_cells("A1:E1")
    ws["A2"] = "Stand: 01.03.2026"
    for c, h in enumerate(HEADER, 1):
        ws.cell(row=4, column=c, value=h)
    for r, row in enumerate(ROWS[:10], 5):
        for c, v in enumerate(row, 1):
            ws.cell(row=r, column=c, value=v)
    ws.cell(row=15, column=2, value="Summe")
    ws.cell(row=15, column=4, value=6665)
    ws.cell(row=18, column=1, value="Retouren")
    for c, h in enumerate(("Artikelnr", "Grund", "Anzahl"), 1):
        ws.cell(row=19, column=c, value=h)
    for r, row in enumerate([("012340", "defekt", 3), ("012341", "falsch", 1)], 20):
        for c, v in enumerate(row, 1):
            ws.cell(row=r, column=c, value=v)
    second = wb.create_sheet("Preise 2026")
    second.append(["Artikel", "Preis"])
    second.append(["A", 1.5])
    second.append(["B", 2.25])
    wb.save(path)


def test_messy_excel_sheet_is_split_into_its_tables(tmp_path):
    path = tmp_path / "messy.xlsx"
    _messy_workbook(path)
    result = ingest_file(path)
    assert set(result.tables) == {"Bestand", "Bestand_2", "Preise_2026"}
    stock = result.tables["Bestand"]
    assert result.table_info["Bestand"]["heading"].startswith("Lagerliste Filiale Nord")
    assert result.table_info["Bestand_2"]["heading"] == "Retouren"
    assert stock["is_total_row"].sum() == 1
    assert stock.loc[~stock["is_total_row"], "Menge"].sum() == 6665
    assert list(stock["Artikelnr"][:2]) == ["012340", "012341"]


def test_csv_saved_by_german_excel(tmp_path):
    path = _csv(tmp_path, "lager.csv", "Artikel;Menge\nMöbelgriff;1.234\nSchlüssel;2.500\n", "cp1252")
    table = ingest_file(path).tables["data"]
    assert list(table["Artikel"]) == ["Möbelgriff", "Schlüssel"]
    assert list(table["Menge"]) == [1234, 2500]


def test_csv_with_title_lines_and_two_tables(tmp_path):
    content = (
        "Inventur Lager Süd;;\n;;\nArtikel;Menge;Preis\nA;10;1,50\nB;20;2,00\nSumme;30;\n;;\n"
        "Retouren;;\nArtikel;Anzahl;\nA;1;\n"
    )
    result = ingest_file(_csv(tmp_path, "inv.csv", content))
    assert list(result.tables) == ["data", "data_2"]
    assert result.table_info["data"]["heading"] == "Inventur Lager Süd"
    assert result.tables["data"]["is_total_row"].tolist() == [False, False, True]
    assert result.table_info["data_2"]["heading"] == "Retouren"


def test_article_numbers_stay_text(tmp_path):
    table = ingest_file(_csv(tmp_path, "a.csv", "Art.-Nr.;Menge\n104500;3\n104501;4\n")).tables["data"]
    assert list(table["Art.-Nr."]) == ["104500", "104501"]
    assert table["Menge"].sum() == 7


def test_blank_and_duplicate_headers_do_not_crash():
    df = pd.DataFrame([["A", "1", "x", "5"], ["B", "2", "y", "6"]], columns=[None, "Menge", None, "Menge"])
    assert list(smart_router._clean_table(df)[0].columns) == ["column_1", "Menge", "column_3", "Menge_2"]


# --- Files that can't be read get a clear reason ------------------------------------

def test_password_protected_pdf_is_refused(tmp_path):
    path = tmp_path / "secret.pdf"
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "geheim")
        doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
    with pytest.raises(IngestError) as e:
        ingest_file(path)
    assert e.value.code == "password"


@pytest.mark.parametrize("name,content,code", [
    ("empty.csv", b"", "empty"),
    ("old.doc", b"x", "old_format"),
    ("prog.exe", b"x", "unsupported"),
])
def test_unreadable_files_get_a_reason(tmp_path, name, content, code):
    path = tmp_path / name
    path.write_bytes(content)
    with pytest.raises(IngestError) as e:
        ingest_file(path)
    assert e.value.code == code


def test_too_big_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 0.0001)
    with pytest.raises(IngestError) as e:
        ingest_file(_csv(tmp_path, "big.csv", "a;b\n" + "1;2\n" * 100))
    assert e.value.code == "too_big"


# --- PDFs through Docling (slow: loads the layout models once) -----------------------

def test_table_continuing_over_three_pages_is_joined(tmp_path):
    path = tmp_path / "inventur.pdf"
    _ruled_pdf(path, [[HEADER] + ROWS[:25], ROWS[25:50], ROWS[50:]])
    result = ingest_file(path)
    assert len(result.tables) == 1
    table = result.tables["table1"]
    assert len(table) == 60
    assert result.table_info["table1"]["where"] == "pages 1-3"
    assert sorted(table["source_page"].unique()) == [1, 2, 3]
    assert table["Menge"].sum() == sum(int(r[3].replace(".", "")) for r in ROWS)


def test_table_without_ruling_lines_is_found(tmp_path):
    path = tmp_path / "rechnung.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((50, 50), "Rechnung Nr. 4711", fontsize=14)
        doc.save(path)
    _ruled_pdf(path, [[HEADER] + ROWS[:20]], lines=False)
    table = ingest_file(path).tables["table1"]
    assert len(table) == 20
    assert table["Menge"].sum() == sum(int(r[3].replace(".", "")) for r in ROWS[:20])


def test_text_pdf_keeps_headings_and_pages(tmp_path):
    path = tmp_path / "vertrag.pdf"
    with pymupdf.open() as doc:
        for n, (title, body) in enumerate([
            ("Rahmenvertrag", "zwischen Muster GmbH und Beispiel AG."),
            ("§ 5 Kündigung", "Die Kündigungsfrist beträgt drei Monate zum Quartalsende."),
        ]):
            page = doc.new_page()
            page.insert_text((72, 80), title, fontsize=18, fontname="hebo")
            page.insert_text((72, 120), body, fontsize=11)
        doc.save(path)
    result = ingest_file(path)
    text = " ".join(s["content"] for s in result.sections)
    assert "Kündigungsfrist" in text
    page_of = {s["page_from"] for s in result.sections if "Kündigungsfrist" in s["content"]}
    assert page_of == {2}


# --- DuckDB ----------------------------------------------------------------------------

def test_schema_names_tables_by_document_alias(tmp_path, isolated_db):
    _load(tmp_path, "doc1", "inv.csv", "Artikel;Menge\nA;1\nSumme;1\n")
    summary = data_layer.schema_summary("doc1", "d3")
    assert 'd3."data"' in summary
    assert "is_total_row" in summary


# --- Sandbox -------------------------------------------------------------------------

@pytest.mark.parametrize("code", [
    "import os\nresult = 1",
    "import duckdb\nresult = 1",
    "result = duckdb.sql('SELECT 1').fetchall()",
    "f = open('x.txt', 'w')\nresult = 1",
    "result = pd.read_csv('/etc/passwd')",
    "np.save('x.npy', np.ones(3))\nresult = 1",
    "con.sql('SELECT 1').df().to_csv('x')\nresult = 1",
    "result = getattr(con, 'sql')",
])
def test_sandbox_rejects_unsafe_code(code):
    with pytest.raises(UnsafeCodeError):
        validate_code(code)


def test_sandbox_runs_sql_on_one_document(tmp_path, isolated_db):
    _load(tmp_path, "doc_sum", "a.csv", "part,quantity\nA,10\nB,20\n")
    r = run_generated_code("doc_sum", 'result = con.sql("SELECT SUM(quantity) AS total FROM data").df()')
    assert r.success, r.error
    assert r.result[0]["total"] == 30


def test_sandbox_joins_two_documents(tmp_path, isolated_db):
    _load(tmp_path, "doc_a", "a.csv", "part;qty\nA;10\nB;20\n")
    _load(tmp_path, "doc_b", "b.csv", "part;qty\nA;7\nC;1\n")
    code = 'result = con.sql(\'SELECT a.part, a.qty - b.qty AS diff FROM d1."data" a JOIN d2."data" b USING (part)\').fetchall()'
    r = run_generated_code({"d1": "doc_a", "d2": "doc_b"}, code)
    assert r.success, r.error
    assert r.result == [["A", 3]]


def test_sandbox_writes_the_requested_export(tmp_path, isolated_db):
    _load(tmp_path, "doc_x", "a.csv", "Lager;Menge\nHamburg;1,5\nBerlin;2\n")
    target = tmp_path / "out.csv"
    code = 'export = con.sql("SELECT * FROM data WHERE \\"Lager\\" = \'Hamburg\'").df()\nresult = {"rows": len(export)}'
    r = run_generated_code("doc_x", code, export_path=str(target))
    assert r.success, r.error
    assert r.export["rows"] == 1
    assert target.read_text(encoding="utf-8-sig").splitlines() == ["Lager;Menge", "Hamburg;1,5"]


@pytest.mark.parametrize("sql", [
    "SELECT * FROM read_csv('{secret}')",
    "ATTACH '{secret}.db' AS other",
    "SET enable_external_access = true",
])
def test_sandbox_blocks_other_files(tmp_path, isolated_db, sql):
    _load(tmp_path, "doc_ext", "a.csv", "a;b\n1;2\n")
    secret = tmp_path / "secret.csv"
    secret.write_text("a\n1\n", encoding="utf-8")
    code = f'result = con.sql("{sql.format(secret=secret.as_posix())}").fetchall()'
    assert not run_generated_code("doc_ext", code).success


def test_sandbox_large_result_is_capped_and_says_so(tmp_path, isolated_db, monkeypatch):
    monkeypatch.setattr(execution_sandbox.config, "MAX_RESULT_ROWS", 10)
    _load(tmp_path, "doc_big", "a.csv", "part,qty\n" + "\n".join(f"P{i},{i}" for i in range(50)) + "\n")
    r = run_generated_code("doc_big", 'result = con.sql("SELECT * FROM data").df()')
    assert r.result["total_rows"] == 50 and len(r.result["first_rows"]) == 10


def test_sandbox_kills_runaway_memory(tmp_path, isolated_db):
    _load(tmp_path, "doc_mem", "a.csv", "a;b\n1;2\n")
    code = "chunks = []\nfor _ in range(40):\n    chunks.append(np.ones(50 * 1024 * 1024 // 8))\nresult = len(chunks)"
    r = run_generated_code("doc_mem", code, memory_limit_gb=0.3)
    assert not r.success and "memory" in r.error


def test_sandbox_kills_infinite_loop(tmp_path, isolated_db):
    _load(tmp_path, "doc_loop", "a.csv", "a;b\n1;2\n")
    r = run_generated_code("doc_loop", "while True:\n    pass\nresult = 1", timeout_seconds=2)
    assert not r.success and "exceeded" in r.error


# --- Registry: several documents per chat ----------------------------------------------

def test_chat_keeps_all_its_documents_in_upload_order(tmp_path, isolated_db):
    for doc_id in ("d_old", "d_new"):
        _load(tmp_path, doc_id, f"{doc_id}.csv", "a;b\n1;2\n")
    registry.remember("sha1", "chat1", "d_old", "alt.csv")
    registry.remember("sha2", "chat1", "d_new", "neu.csv")
    registry.remember("sha2", "chat2", "d_new", "neu.csv")
    available, missing = registry.chat_documents("chat1")
    assert [d["name"] for d in available] == ["alt.csv", "neu.csv"] and not missing
    assert [d["name"] for d in registry.chat_documents("chat2")[0]] == ["neu.csv"]
    data_layer.db_path("d_old").unlink()
    available, missing = registry.chat_documents("chat1")
    assert [d["name"] for d in missing] == ["alt.csv"]


# --- Pipeline service with a scripted model ----------------------------------------------

class ScriptedModel:
    """Stands in for the model. Routing replies and code are given per test;
    phrasing steps echo what they were given, tagged with the language."""

    def __init__(self):
        self.route = {"action": "table", "documents": [], "export": "none", "search_terms": []}
        self.code = 'result = con.sql("SELECT SUM(\\"Menge\\") AS s FROM data").fetchone()[0]'
        self.calls = []
        self.answer_override = None

    def __call__(self, model, messages, thinking="off", json_mode=False, profile="exact", max_tokens=0, timeout=600):
        system, user = messages[0]["content"], messages[-1]["content"]
        self.calls.append({"system": system, "user": user, "model": model, "thinking": thinking, "profile": profile, "max_tokens": max_tokens})
        language = (re.search(r"in (English|German) only", user) or [None, "?"])[1]
        if system == prompts.ROUTER:
            return json.dumps(self.route)
        if system.startswith(prompts.CODE):
            return f"```python\n{self.code}\n```"
        if system == prompts.GLOSSARY:
            return json.dumps({t: f"en:{t}" for t in json.loads(user)})
        if system.startswith("Rewrite"):
            return "Rewritten into English: the total is 30."
        if self.answer_override:
            return self.answer_override
        if system == prompts.ANSWER:
            result = re.search(r"Computed result \(JSON\):\n(.*?)\n\n", user, re.DOTALL).group(1)
            return f"[{language}] result {result}"
        if system == prompts.TEXT:
            return f"[{language}] text answer" + (" PARTIAL" if "only the passages" in user else "")
        if system == prompts.CHAT:
            return f"[{language}] chat answer"
        return "?"

    def last(self, system_start):
        return next(c for c in reversed(self.calls) if c["system"].startswith(system_start))


@pytest.fixture
def api(tmp_path, isolated_db, monkeypatch):
    import pipeline_api
    from fastapi.testclient import TestClient

    model = ScriptedModel()
    monkeypatch.setattr(pipeline_api.llm, "chat", model)
    monkeypatch.setattr(pipeline_api.llm, "warm", lambda m: None)
    monkeypatch.setattr(pipeline_api, "warm_converter", lambda: None)
    monkeypatch.setattr(pipeline_api, "_failed", {})
    monkeypatch.setattr(pipeline_api.config, "MEMORY_DIR", tmp_path)
    with TestClient(pipeline_api.app) as client:
        client.model = model
        yield client


def _upload(client, name, content, chat="chat1", language="de"):
    data = content.encode("utf-8") if isinstance(content, str) else content
    return client.post(
        "/ingest",
        files={"file": (name, data)},
        data={"source_id": hashlib.sha256(data).hexdigest(), "chat_id": chat, "language": language},
    )


def _ask(client, question, chat="chat1", history=None, model="main"):
    response = client.post("/query", json={"question": question, "chat_id": chat, "history": history or [], "model": model})
    assert response.status_code == 200, response.text
    return response.json()


def test_same_file_is_read_only_once(api):
    first = _upload(api, "lager.csv", "Lager;Menge\nA;10\nB;20\n")
    second = _upload(api, "lager.csv", "Lager;Menge\nA;10\nB;20\n", chat="chat2")
    assert first.json()["cached"] is False and second.json()["cached"] is True
    assert first.json()["doc_id"] == second.json()["doc_id"]


def test_english_question_gets_an_english_answer_on_a_german_document(api):
    _upload(api, "lager.csv", "Lager;Menge\nA;10\nB;20\n")
    api.model.route = {"action": "table", "documents": ["d1"], "export": "none", "search_terms": []}
    reply = _ask(api, "What is the total Menge?", history=[
        {"role": "user", "content": "Wie viele Artikel gibt es?"},
        {"role": "assistant", "content": "Es gibt 2 Artikel."},
    ])
    assert reply["language"] == "en"
    assert reply["answer"] == "[English] result 30"
    assert "Menge -> en:Menge" in api.model.last(prompts.ANSWER)["user"]


def test_german_question_gets_a_german_answer_without_glossary(api):
    _upload(api, "lager.csv", "Lager;Menge\nA;10\nB;20\n")
    api.model.route = {"action": "table", "documents": ["d1"], "export": "none", "search_terms": []}
    reply = _ask(api, "Wie viel Menge ist insgesamt auf Lager?")
    assert reply["answer"] == "[German] result 30"
    assert "Glossary (German term -> English meaning):\n(none)" in api.model.last(prompts.ANSWER)["user"]


def test_reply_in_the_wrong_language_is_rewritten(api):
    _upload(api, "lager.csv", "Lager;Menge\nA;10\nB;20\n")
    api.model.route = {"action": "table", "documents": ["d1"], "export": "none", "search_terms": []}
    api.model.answer_override = "Die Summe der Menge ist 30, berechnet aus allen Zeilen der Tabelle."
    reply = _ask(api, "What is the total quantity?")
    assert reply["answer"].startswith("Rewritten into English")


def test_router_sees_every_document_and_the_newest_is_marked(api):
    _upload(api, "rechnung_maerz.csv", "Artikel;Menge\nA;1\n")
    _upload(api, "lager.csv", "Lager;Menge\nA;10\nB;20\n")
    api.model.route = {"action": "table", "documents": ["d1"], "export": "none", "search_terms": []}
    reply = _ask(api, "How much is in the first file?")
    router_input = api.model.last(prompts.ROUTER)["user"]
    assert 'd1: "rechnung_maerz.csv"' in router_input
    assert 'd2: "lager.csv"  <- newest' in router_input
    assert reply["documents"] == ["rechnung_maerz.csv"]
    assert reply["answer"] == "[English] result 1"


def test_unreadable_router_reply_falls_back_to_the_newest_document(api, monkeypatch):
    _upload(api, "alt.csv", "Artikel;Menge\nA;1\n")
    _upload(api, "neu.csv", "Lager;Menge\nA;10\nB;20\n")
    api.model.route = "not json at all"
    reply = _ask(api, "Summe der Menge?")
    assert reply["documents"] == ["neu.csv"]


def test_clarifying_question_goes_back_to_the_user(api):
    _upload(api, "a.csv", "Menge\n1\n")
    _upload(api, "b.csv", "Menge\n2\n")
    api.model.route = {"action": "clarify", "documents": [], "export": "none", "search_terms": [],
                       "clarify_question": "Which file do you mean: a.csv or b.csv?"}
    assert _ask(api, "What is the total?")["answer"] == "Which file do you mean: a.csv or b.csv?"


def test_comparing_two_documents_opens_both(api):
    _upload(api, "a.csv", "Teil;Menge\nX;10\n")
    _upload(api, "b.csv", "Teil;Menge\nX;7\n")
    api.model.route = {"action": "table", "documents": ["d1", "d2"], "export": "none", "search_terms": []}
    api.model.code = 'result = con.sql(\'SELECT a."Menge" - b."Menge" FROM d1."data" a JOIN d2."data" b USING ("Teil")\').fetchone()[0]'
    reply = _ask(api, "What is the difference between both files?")
    assert reply["answer"] == "[English] result 3"
    assert 'd1."data"' in api.model.last(prompts.CODE)["user"] and 'd2."data"' in api.model.last(prompts.CODE)["user"]


def test_requested_file_is_made_and_offered(api):
    _upload(api, "lager.csv", "Lager;Menge\nHamburg;10\nBerlin;20\n")
    api.model.route = {"action": "table", "documents": ["d1"], "export": "xlsx", "search_terms": []}
    api.model.code = 'export = con.sql("SELECT * FROM data").df()\nresult = {"rows": len(export)}'
    reply = _ask(api, "Give me the list as an Excel file")
    assert reply["export"]["name"] == "lager_export.xlsx" and reply["export"]["rows"] == 2
    download = api.get(f"/export/{reply['export']['id']}")
    assert download.status_code == 200 and download.content[:2] == b"PK"
    assert api.get("/export/../../etc").status_code == 404


def test_failed_table_answer_falls_back_to_the_text(api):
    _upload(api, "notiz.txt", "Lieferung am 3. März an Lager Süd.")
    api.model.route = {"action": "table", "documents": ["d1"], "export": "none", "search_terms": ["Lieferung"]}
    api.model.code = "result = undefined_name"
    assert _ask(api, "Wann ist die Lieferung?")["answer"] == "[German] text answer"


def test_long_document_sends_only_matching_passages(api, monkeypatch):
    monkeypatch.setattr(config, "TEXT_FULL_BUDGET_CHARS", 2500)
    paragraphs = [f"Abschnitt {i}: allgemeine Bestimmungen ohne Bedeutung. " * 8 for i in range(30)]
    paragraphs[17] = "Die Kündigungsfrist beträgt drei Monate. " * 3
    _upload(api, "vertrag.txt", "\n".join(paragraphs))
    api.model.route = {"action": "text", "documents": ["d1"], "export": "none", "search_terms": ["Kündigungsfrist"]}
    assert _ask(api, "What is the notice period?")["answer"] == "[English] text answer PARTIAL"
    sent = api.model.last(prompts.TEXT)["user"]
    assert "Kündigungsfrist beträgt" in sent and len(sent) < 5000


def test_chat_without_documents_is_normal_conversation(api):
    reply = _ask(api, "Hello, what can you do?", chat="empty")
    assert reply["action"] == "chat" and reply["answer"] == "[English] chat answer"
    assert not any(c["system"] == prompts.ROUTER for c in api.model.calls)


def test_removed_document_is_asked_for_again(api):
    first = _upload(api, "alt.csv", "Menge\n1\n").json()
    data_layer.db_path(first["doc_id"]).unlink()
    assert "alt.csv" in _ask(api, "Wie viel Menge?")["answer"]


def test_fallback_model_and_thinking_are_passed_on(api, monkeypatch):
    monkeypatch.setattr(config, "MODEL_CHOICES", {"main": "big-model", "fallback": "small-model"})
    _ask(api, "Hallo", chat="x", model="fallback")
    assert api.model.calls[-1]["model"] == "small-model"


def test_unreadable_upload_gets_a_message_in_the_users_language(api):
    english = _upload(api, "old.doc", "x", language="en")
    german = _upload(api, "old.doc", "y", language="de")
    assert english.status_code == 422 and "old format" in english.json()["message"]
    assert "alten Format" in german.json()["message"]


def test_model_not_reachable_is_explained(api, monkeypatch):
    import pipeline_api

    def down(*a, **k):
        raise pipeline_api.llm.ModelError("down")

    monkeypatch.setattr(pipeline_api.llm, "chat", down)
    assert "not reachable" in _ask(api, "Hello there", chat="x")["answer"]


# --- Open WebUI function -------------------------------------------------------------------

def test_function_offers_one_model_unless_a_second_is_switched_on():
    from pipe_function import Pipe

    pipe = Pipe()
    assert [p["id"] for p in pipe.pipes()] == ["main"]
    pipe.valves.SHOW_FALLBACK = True
    assert [p["id"] for p in pipe.pipes()] == ["main", "fallback"]


def test_no_second_model_means_the_main_model_answers(api, monkeypatch):
    monkeypatch.setattr(config, "MODEL_CHOICES", {"main": "big-model"})
    monkeypatch.setattr(config, "MAIN_MODEL", "big-model")
    _ask(api, "Hallo", chat="x", model="fallback")
    assert api.model.calls[-1]["model"] == "big-model"


def test_question_and_history_are_recovered_from_open_webui_messages():
    from pipe_function import history_from, question_from

    body = {"messages": [
        {"role": "user", "content": "Wie viele Artikel?"},
        {"role": "assistant", "content": "10"},
        {"role": "user", "content": [{"type": "text", "text": "<context>RAG junk</context>\nAnd for Hamburg?"}]},
    ]}
    assert question_from(body) == "And for Hamburg?"
    assert history_from(body) == [{"role": "user", "content": "Wie viele Artikel?"}, {"role": "assistant", "content": "10"}]


def test_background_jobs_never_reach_the_pipeline(monkeypatch):
    import pipe_function

    def boom(*a, **k):
        raise AssertionError("pipeline called for a background job")

    monkeypatch.setattr(pipe_function.requests, "post", boom)
    body = {"messages": [{"role": "user", "content": "Wie viele Artikel sind im Lager Hamburg?"}]}
    title = asyncio.run(pipe_function.Pipe().pipe(body, __task__="title_generation"))
    assert json.loads(title)["title"] == "Wie viele Artikel sind im Lager"
    # What Open WebUI 0.13.5 really sends: its own instructions, the chat in <chat_history>.
    task = ("### Task:\nGenerate a concise title summarizing the chat history.\n### Chat History:\n<chat_history>\n"
            "USER: How many units are in Hamburg?\nASSISTANT: 2,710 units.\n</chat_history>")
    title = asyncio.run(pipe_function.Pipe().pipe({"messages": [{"role": "user", "content": task}]}, __task__="title_generation"))
    assert json.loads(title)["title"] == "How many units are in Hamburg?"
    empty = "### Task:\nGenerate a title\n<chat_history>\n</chat_history>"
    title = asyncio.run(pipe_function.Pipe().pipe({"messages": [{"role": "user", "content": empty}]}, __task__="title_generation"))
    assert "Task" not in json.loads(title)["title"]
    assert asyncio.run(pipe_function.Pipe().pipe(body, __task__="tags_generation")) == '{"tags": []}'


class FakeResponse:
    def __init__(self, data, status=200, content=b""):
        self._data, self.status_code, self.content = data, status, content
        self.text = json.dumps(data)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise pipe_function_requests().HTTPError(response=self)

    def json(self):
        return self._data


def pipe_function_requests():
    import pipe_function

    return pipe_function.requests


def test_function_uploads_files_then_asks_with_model_language_and_history(tmp_path, monkeypatch):
    import pipe_function

    upload = tmp_path / "abc123_lager.csv"
    upload.write_bytes(b"Lager;Menge\nA;1\n")
    posts = []

    def fake_post(url, files=None, data=None, json=None, params=None, headers=None, timeout=None):
        posts.append({"url": url, "data": data, "json": json})
        if url.endswith("/ingest"):
            return FakeResponse({"doc_id": "x", "warnings_text": ["Note: scan."]})
        return FakeResponse({"answer": "The total is 1.", "export": None})

    monkeypatch.setattr(pipe_function.requests, "post", fake_post)
    monkeypatch.setattr(pipe_function.requests, "get", lambda *a, **k: FakeResponse({"busy": 0}))
    pipe = pipe_function.Pipe()
    pipe.valves.THINKING = "high"
    body = {"model": "document_intelligence.fallback", "messages": [
        {"role": "user", "content": "Hallo"}, {"role": "assistant", "content": "Hallo!"},
        {"role": "user", "content": "What is the total?"},
    ]}
    files = [{"type": "file", "file": {"id": "abc123", "filename": "lager.csv", "path": str(upload)}}]
    answer = asyncio.run(pipe.pipe(body, __files__=files, __chat_id__="chat9"))
    # Answer first; the file note folded into a closed dropdown under it.
    assert answer == "The total is 1.\n\n<details>\n<summary>Notes about the file (1)</summary>\n\n- scan.\n\n</details>"
    ingest, query = posts
    assert ingest["data"]["chat_id"] == "chat9" and ingest["data"]["language"] == "en"
    assert query["json"]["model"] == "fallback" and query["json"]["thinking"] == "high"
    assert query["json"]["history"][0] == {"role": "user", "content": "Hallo"}

    # No chat id (API call, temporary chat): the user's documents are still found.
    posts.clear()
    asyncio.run(pipe.pipe(body, __files__=files, __chat_id__=None, __user__={"id": "u7"}))
    assert posts[0]["data"]["chat_id"] == "user-u7" and posts[1]["json"]["chat_id"] == "user-u7"


def test_function_reads_pictures_embedded_in_the_message(monkeypatch):
    import pipe_function

    png = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()
    body = {"messages": [{"role": "user", "content": [
        {"type": "text", "text": "Was steht auf dem Foto?"},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{png}"}},
    ]}]}
    assert pipe_function.inline_images(body, None)[0][0] == "bild_1.png"


def test_refused_upload_is_reported_and_the_question_still_answered(tmp_path, monkeypatch):
    import pipe_function

    upload = tmp_path / "f1_alt.doc"
    upload.write_bytes(b"x")

    def fake_post(url, files=None, data=None, json=None, params=None, headers=None, timeout=None):
        if url.endswith("/ingest"):
            return FakeResponse({"message": "alt.doc ist in einem alten Format."}, status=422)
        return FakeResponse({"answer": "Antwort.", "export": None})

    monkeypatch.setattr(pipe_function.requests, "post", fake_post)
    monkeypatch.setattr(pipe_function.requests, "get", lambda *a, **k: FakeResponse({"busy": 0}))
    body = {"model": "document_intelligence.main", "messages": [{"role": "user", "content": "Was steht drin?"}]}
    files = [{"type": "file", "file": {"id": "f1", "filename": "alt.doc", "path": str(upload)}}]
    answer = asyncio.run(pipe_function.Pipe().pipe(body, __files__=files, __chat_id__="c"))
    assert answer == "alt.doc ist in einem alten Format.\n\nAntwort."


def test_hourly_cleanup_trims_big_service_logs_only(tmp_path, monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import gc_cleanup

    logs = tmp_path / "logs"
    logs.mkdir()
    monkeypatch.setattr(config, "LOG_FILE", logs / "pipeline.log")
    monkeypatch.setattr(config, "OPENWEBUI_DATA_DIR", tmp_path / "webui")
    monkeypatch.setattr(gc_cleanup, "LOG_LIMIT", 1000)
    monkeypatch.setattr(gc_cleanup, "LOG_KEEP", 100)
    big = logs / "ollama.log"
    big.write_bytes(b"".join(b"line %d\n" % i for i in range(500)))
    small = logs / "service.log"
    small.write_bytes(b"short\n")
    own = logs / "pipeline.log"
    own.write_bytes(b"x" * 5000)
    assert gc_cleanup.trim_logs() == 1
    text = big.read_bytes()
    assert text.startswith(b"[older lines removed") and text.endswith(b"line 499\n") and len(text) < 200
    assert small.read_bytes() == b"short\n" and own.stat().st_size == 5000


def test_long_chat_router_gets_short_history_chat_gets_more_and_summary_starts(api, monkeypatch):
    import pipeline_api

    started = []
    monkeypatch.setattr(pipeline_api.compaction, "maybe_start", lambda *a: started.append(a))
    history = []
    for i in range(40):
        history += [{"role": "user", "content": f"Frage {i} " + "q" * 300}, {"role": "assistant", "content": f"Antwort {i} " + "a" * 1400}]
    api.model.route = {"action": "chat", "documents": [], "export": "none", "search_terms": []}
    _upload(api, "a.csv", "Artikel;Menge\nA;1\n", chat="long")
    _ask(api, "Was hatte ich ganz am Anfang gefragt?", chat="long", history=history)
    router, chat = api.model.last(prompts.ROUTER), api.model.last(prompts.CHAT)
    assert len(router["user"]) < len(chat["user"])
    assert chat["profile"] == "chat" and router["profile"] == "exact"
    assert "Frage 0 " in chat["user"]
    assert started and started[0][0] == "long"
