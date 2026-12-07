"""
Messy spreadsheets: what users really upload.

The files here are made up, but follow what real hand-kept sheets do: a
serial number typed into a quantity column, notes like "n.v." between
numbers, rows that appear twice, a formula column without a heading,
Excel error values, dates typed as text. The rules under test:

  - a cell can never stop a file from loading
  - no value is lost or changed (long numbers keep every digit)
  - what would make an answer wrong is described for the model and told
    to the user once
  - a clean file gets no notices and short descriptions

Run:  uv run pytest -q
"""

import datetime as dt
import re

import pandas as pd
import pytest
from openpyxl import Workbook

import data_layer
import prompts
import smart_router
from execution_sandbox import run_generated_code
from smart_router import ingest_file
from table_check import cell_text, is_long_number
from test_pipeline_offline import _ask, _upload, api, isolated_db  # noqa: F401  (fixtures)

SERIAL = 89490200001234567890   # 20 digits, the length of a SIM card number
IMEI = 351234567890123          # 15 digits
# Excel keeps numbers as 15-17 significant digits: typed into a number cell,
# SERIAL is stored rounded in the .xlsx file itself. The pipeline keeps
# exactly what the file holds; typed as text, every digit survives.
SERIAL_IN_EXCEL = str(int(float(SERIAL)))


def _xlsx(path, sheets: dict):
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(list(row))
    wb.save(path)
    return path


def _inventory():
    """Header in row 1, so list index i is sheet row i + 1."""
    rows = [("Gruppe", "Artikel", "Seriennr", "Erwartet", "Gezählt", None)]
    for i in range(1, 41):
        expected, counted = i % 3, i % 3 + (1 if i % 5 == 0 else 0)
        rows.append(("Zubehör", f"Kabel {i}", f"SN{i:05d}", expected, counted, expected - counted))
    rows[10] = ("Zubehör", "Kabel 10", "SN00010", 1, SERIAL, 1 - SERIAL)   # sheet row 11
    rows[20] = ("Hardware", "Handy", "n.v.", IMEI, 1, IMEI - 1)            # sheet row 21
    rows.append(rows[5])
    rows.append(rows[6])
    return rows


@pytest.fixture
def inventory(tmp_path):
    result = ingest_file(_xlsx(tmp_path / "inventur.xlsx", {"Inventur": _inventory()}))
    (name, df), = result.tables.items()
    return result, name, df


def _notice(result, kind, column=None):
    return [n for n in result.metadata["notices"] if n["kind"] == kind and (column is None or n.get("column") == column)]


# --- single values -----------------------------------------------------------------------

@pytest.mark.parametrize("value, long", [
    (SERIAL, True), (str(SERIAL), True), (-SERIAL, True), (IMEI, False), (float(IMEI), False),
    ("12", False), (True, False), (1.5, False), ("SN0001", False),
])
def test_long_numbers_are_recognised(value, long):
    assert is_long_number(value) is long


@pytest.mark.parametrize("value, text", [
    (5.0, "5"), (SERIAL, str(SERIAL)), (dt.datetime(2026, 6, 3), "2026-06-03"),
    (dt.datetime(2026, 6, 3, 14, 30), "2026-06-03 14:30:00"), ("  n.v. ", "n.v."), (2.5, "2.5"),
])
def test_cells_as_text_read_like_the_sheet(value, text):
    assert cell_text(value) == text


# --- the inventory sheet -----------------------------------------------------------------

def test_serial_number_in_a_quantity_column_does_not_stop_the_file(inventory):
    result, name, df = inventory
    # Kept digit for digit, next to its row, but not counted as a quantity.
    assert df["Gezählt_text"].dropna().tolist() == [SERIAL_IN_EXCEL]
    expected_sum = sum(r[4] for r in _inventory()[1:] if r[4] != SERIAL)
    assert int(df["Gezählt"].sum()) == expected_sum
    notice, = _notice(result, "long_number", "Gezählt")
    assert notice["digits"] == 20 and notice["where"] == "row 11"


def test_value_far_outside_its_column_is_described_and_kept(inventory):
    result, name, df = inventory
    assert int(df["Erwartet"].max()) == IMEI  # nothing is changed
    profile = result.table_info[name]["profiles"]["Erwartet"]
    assert "OUTLIERS" in profile and "row 21" in profile and "15 digits" in profile
    notice, = _notice(result, "outlier", "Erwartet")
    assert notice["where"] == "row 21"


def test_formula_column_without_heading_is_recognised(inventory):
    result, name, df = inventory
    notice, = _notice(result, "unnamed")
    assert notice["relation"].startswith('"Erwartet" minus "Gezählt"')
    # Its odd values only repeat the source columns': no extra notices.
    assert not [n for n in result.metadata["notices"] if n.get("column") == notice["column"] and n["kind"] != "unnamed"]


def test_duplicate_rows_are_counted_and_reported(inventory):
    result, name, df = inventory
    notice, = _notice(result, "duplicates")
    assert notice["count"] == 2
    assert len(df) == 42  # duplicates stay in the table


def test_mixed_text_column_is_described_not_changed(inventory):
    result, name, df = inventory
    assert "n.v." in df["Seriennr"].tolist()
    assert "text values" in result.table_info[name]["profiles"]["Seriennr"]


def test_outlier_condition_in_the_profile_gives_the_right_sum(tmp_path, inventory, isolated_db):
    result, name, df = inventory
    data_layer.load_into_duckdb("inv", result)
    schema = data_layer.schema_summary("inv", "d1")
    condition = re.search(r'ABS\("Erwartet"\) < (\d+)', schema)
    assert condition, schema
    code = f'result = con.sql(\'SELECT SUM("Erwartet") FROM d1."{name}" WHERE ABS("Erwartet") < {condition.group(1)}\').fetchone()[0]'
    outcome = run_generated_code({"d1": "inv"}, code)
    assert outcome.success, outcome.error
    assert outcome.result == sum(r[3] for r in _inventory()[1:] if r[3] != IMEI)


# --- clean files stay quiet --------------------------------------------------------------

def test_clean_table_gets_no_notices_and_short_profiles(tmp_path):
    path = tmp_path / "lager.csv"
    path.write_text("Lager;Menge;Preis\n" + "".join(f"L{i % 3};{i};{i},50\n" for i in range(1, 30)), encoding="utf-8")
    result = ingest_file(path)
    assert result.metadata["notices"] == []
    profiles = result.table_info["data"]["profiles"]
    assert profiles["Menge"] == "29 numbers, 1 to 29"
    assert not any(word in " ".join(profiles.values()) for word in ("OUTLIERS", "MIXED", "_text"))


def test_column_of_long_ids_is_codes_not_an_outlier(tmp_path):
    rows = [("ICCID", "Menge")] + [(str(SERIAL + i), i) for i in range(20)]  # typed as text
    result = ingest_file(_xlsx(tmp_path / "sim.xlsx", {"Karten": rows}))
    df = result.tables["Karten"]
    assert df["ICCID"].tolist() == [str(SERIAL + i) for i in range(20)]
    assert result.metadata["notices"] == []
    assert "digit codes (20 digits" in result.table_info["Karten"]["profiles"]["ICCID"]


@pytest.mark.parametrize("dates, order", [
    (["1/28/2024", "2/3/2024", "3/14/2024"], "month/day/year"),
    (["28.01.2024", "03.02.2024", "14.03.2024"], "day.month.year"),
    (["2024-01-28", "2024-02-03", "2024-03-14"], "year-month-day"),
])
def test_dates_typed_as_text_get_their_order(tmp_path, dates, order):
    path = tmp_path / "termine.csv"
    path.write_text("Aufgabe;Datum\n" + "".join(f"A{i};{d}\n" for i, d in enumerate(dates)), encoding="utf-8")
    profile = ingest_file(path).table_info["data"]["profiles"]["Datum"]
    assert "DATES written as text" in profile and order in profile


# --- nothing can stop a file -------------------------------------------------------------

def _torture_rows():
    rows = [("Name", None, "Menge", "Menge", "Wert", "Datum", "Flag", "Notiz")]
    weird = [SERIAL, -SERIAL, "#DIV/0!", "#NV", "€", "(-)", "+3", "1.234,56", 1e300, -0.0, "", None,
             "zwei\nZeilen", "x" * 500, True, dt.datetime(2026, 1, 1, 8, 0), 3.14159, "n.v."]
    for i, w in enumerate(weird):
        rows.append((f"Zeile {i}", w, i, w, w if i % 2 else i * 1.5, dt.date(2026, 1, 1 + i) if i % 3 else "03.06.2026",
                     i % 2 == 0, w if i % 4 == 0 else None))
    rows.append(("Summe", None, sum(range(len(weird))), None, None, None, None, None))
    return rows


def _filled(values) -> int:
    return sum(1 for v in values if not (pd.isna(v) if pd.api.types.is_scalar(v) else False)
               and not (isinstance(v, str) and not v.strip()))


def test_torture_sheet_loads_completely(tmp_path, isolated_db):
    path = _xlsx(tmp_path / "chaos.xlsx", {
        "Chaos": _torture_rows(),
        "Leer": [],
        "Nur Titel": [("Inventur 2026",)],
        "Zwei Tabellen": [("A", "B"), (1, 2), (3, 4), (None, None), ("C", "D"), ("x", SERIAL), ("y", 5)],
    })
    result = ingest_file(path)
    data_layer.load_into_duckdb("chaos", result)
    schema = data_layer.schema_summary("chaos", "d1")
    assert "Chaos" in schema and "Zwei_Tabellen" in schema

    # Every filled cell the file holds is still there (in its column or its _text companion).
    in_file = pd.read_excel(path, sheet_name="Chaos", header=None, dtype=object).iloc[1:]
    df = result.tables["Chaos"]
    stored = sum(_filled(df[c].tolist()) for c in df.columns if c not in ("is_total_row",))
    assert stored == sum(_filled(in_file[c].tolist()) for c in in_file.columns)
    assert SERIAL_IN_EXCEL in df.astype(str).to_numpy().ravel().tolist()
    assert df["Flag"].dropna().tolist()[:2] == [True, False]  # yes/no stays yes/no
    assert any(df["is_total_row"])  # the Summe line is still recognised


def test_table_that_cannot_be_tidied_is_kept_as_text(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise ValueError("simulated")

    monkeypatch.setattr(smart_router, "_clean_table", broken)
    result = ingest_file(_xlsx(tmp_path / "t.xlsx", {"Blatt": [("A", "B"), ("x", 1), ("y", str(SERIAL))]}))
    df = result.tables["Blatt"]
    assert df["B"].tolist() == ["1", str(SERIAL)]
    assert _notice(result, "raw_table")


def test_one_unreadable_sheet_does_not_cost_the_others(tmp_path, monkeypatch):
    real = smart_router._tables_from_grid

    def picky(grid, base_name, where):
        if base_name == "Kaputt":
            raise ValueError("simulated")
        return real(grid, base_name, where)

    monkeypatch.setattr(smart_router, "_tables_from_grid", picky)
    result = ingest_file(_xlsx(tmp_path / "t.xlsx", {"Kaputt": [("A", "B"), (1, 2)], "Gut": [("A", "B"), (1, 2)]}))
    assert list(result.tables) == ["Gut"]
    assert _notice(result, "skipped_sheet")[0]["sheet"] == "Kaputt"


def test_documents_read_before_profiles_existed_still_work(tmp_path, isolated_db):
    path = tmp_path / "lager.csv"
    path.write_text("Lager;Menge\nA;10\nB;20\n", encoding="utf-8")
    data_layer.load_into_duckdb("old", ingest_file(path))
    con = data_layer._connect("old", read_only=False)
    con.execute("DROP TABLE _profiles")
    con.close()
    schema = data_layer.schema_summary("old", "d1")
    assert 'columns: "Lager" VARCHAR, "Menge" BIGINT' in schema


# --- through the service -----------------------------------------------------------------

def test_user_is_told_once_at_upload_in_their_language(api, tmp_path):
    data = _xlsx(tmp_path / "inventur.xlsx", {"Inventur": _inventory()}).read_bytes()
    german = _upload(api, "inventur.xlsx", data).json()["warnings_text"]
    assert any("Spalte „Gezählt“" in line and "Zeile 11" in line for line in german)
    assert any("doppelt" in line for line in german)
    assert len(german) <= 5

    again = _upload(api, "inventur.xlsx", data).json()
    assert again["cached"] is True and again["warnings_text"] == []  # this chat was told already

    english = _upload(api, "inventur.xlsx", data, chat="chat2", language="en").json()
    assert english["cached"] is True  # read once, but the new chat hears the notes in its language
    assert any('column "Gezählt"' in line and "row 11" in line for line in english["warnings_text"])


def test_unreadable_file_is_reported_once_per_chat(api):
    first = _upload(api, "kaputt.xlsx", b"not really an excel file")
    again = _upload(api, "kaputt.xlsx", b"not really an excel file")
    other_chat = _upload(api, "kaputt.xlsx", b"not really an excel file", chat="chat2")
    assert first.status_code == 422
    assert again.status_code == 200 and again.json()["warnings_text"] == [] and again.json()["failed"] is True
    assert other_chat.status_code == 422


def test_summary_of_a_spreadsheet_sees_its_table(api):
    csv_text = "Projektliste,,\n,,\nProjekt;Aufgabe;Fortschritt\n" + "".join(
        f"P{i % 4};Aufgabe {i};{i * 10 % 100}\n" for i in range(30))
    csv_text = csv_text.replace(",,", "")
    _upload(api, "projekte.csv", csv_text)
    api.model.route = {"action": "text", "documents": ["d1"], "export": "none", "search_terms": []}
    _ask(api, "Was ist in dieser Datei? Fasse sie zusammen.")
    sent = api.model.last(prompts.TEXT)["user"]
    assert 'Tables of "projekte.csv"' in sent
    assert '"Fortschritt"' in sent and "30 numbers" in sent
    assert "Aufgabe 9" in sent  # the first rows are there, not only the title lines
