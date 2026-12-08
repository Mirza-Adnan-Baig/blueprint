"""
The data layer: turns a File Doctor result into one DuckDB file per
document, and produces the short descriptions that go into the model's
prompts.

DuckDB is a local, open-source database engine running inside this
process, like SQLite. Nothing is sent anywhere. Extension auto-install is
switched off so it can never try to download anything, even by accident.

What one document's database holds:

  <tables>             every table the File Doctor found, full data
  _tables              one row per table: where it is (sheet or pages), the
                       heading above it, row count
  document_sections    the text in reading order: section_id, page_from,
                       page_to, heading, content
  _document            file name, type, page count, warnings
  _glossary            German column names and headings with their English
                       meaning (made once at upload, used in English answers)
  _profiles            one line per column describing its values (numbers,
                       text, mixed, outliers ...), and notes about a whole
                       table (column_name ''). Documents read before this
                       existed simply don't have it.

This is deliberately not a vector store. Top-k chunk retrieval can
silently omit rows, which breaks counts and sums. Tables are loaded in
full and the model only ever sees their SCHEMA (names, columns, a few
sample rows), never the data itself. Text is searched with plain keyword
scoring, so the pipeline always knows which pages an answer came from.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import duckdb

import config
from smart_router import IngestResult

SAMPLE_ROWS = 3
MAX_CELL_CHARS = 40
MAX_TABLES_IN_SCHEMA = 40

logger = logging.getLogger("pipeline")

OFFLINE_DUCKDB_CONFIG = {
    "autoinstall_known_extensions": False,
    "autoload_known_extensions": False,
}

DUCKDB_DIR = config.DUCKDB_DIR
INTERNAL_TABLES = {"_tables", "_document", "_glossary", "_profiles", "document_sections"}
TEXT_ROUTE_SAMPLE_ROWS = 10


def db_path(doc_id: str) -> Path:
    return DUCKDB_DIR / f"{doc_id}.duckdb"


def _connect(doc_id: str, read_only: bool = True):
    path = db_path(doc_id)
    if read_only and not path.exists():
        raise FileNotFoundError(f"No ingested data for doc_id={doc_id}")
    return duckdb.connect(str(path), read_only=read_only, config=OFFLINE_DUCKDB_CONFIG)


def load_into_duckdb(doc_id: str, result: IngestResult, glossary: dict[str, str] | None = None) -> Path:
    path = db_path(doc_id)
    path.unlink(missing_ok=True)
    con = _connect(doc_id, read_only=False)
    try:
        con.execute("CREATE TABLE _tables (table_name TEXT, location TEXT, heading TEXT, row_count BIGINT)")
        con.execute("CREATE TABLE _profiles (table_name TEXT, column_name TEXT, profile TEXT)")
        for name, df in result.tables.items():
            try:
                _store_table(con, name, df)
            except Exception:
                # Last resort: every cell as text. The data is all there, the
                # model just has to convert numbers itself.
                logger.exception("table %s stored as text only", name)
                _store_table(con, name, df.astype(object).where(df.notna(), None).map(
                    lambda v: None if v is None else str(v)))
            info = result.table_info.get(name, {})
            con.execute(
                "INSERT INTO _tables VALUES (?, ?, ?, ?)",
                [name, info.get("where", ""), info.get("heading", ""), len(df)],
            )
            rows = [[name, str(c), str(p)] for c, p in (info.get("profiles") or {}).items()]
            rows += [[name, "", str(note)] for note in info.get("table_notes") or []]
            if rows:
                con.executemany("INSERT INTO _profiles VALUES (?, ?, ?)", rows)

        con.execute(
            "CREATE TABLE document_sections (section_id INTEGER, page_from INTEGER, page_to INTEGER, "
            "heading TEXT, content TEXT)"
        )
        if result.sections:
            con.executemany(
                "INSERT INTO document_sections VALUES (?, ?, ?, ?, ?)",
                [
                    [i + 1, s.get("page_from"), s.get("page_to"), s.get("heading", ""), s.get("content", "")]
                    for i, s in enumerate(result.sections)
                ],
            )

        con.execute("CREATE TABLE _document (key TEXT, value TEXT)")
        meta = {"source_type": result.source_type, **result.metadata}
        con.executemany(
            "INSERT INTO _document VALUES (?, ?)",
            [[k, json.dumps(v, ensure_ascii=False, default=str)] for k, v in meta.items()],
        )

        con.execute("CREATE TABLE _glossary (term TEXT, english TEXT)")
        if glossary:
            con.executemany("INSERT INTO _glossary VALUES (?, ?)", [[k, v] for k, v in glossary.items()])
    finally:
        con.close()
    return path


def _store_table(con, name: str, df) -> None:
    con.register("tmp_df", df)
    try:
        con.execute(f'DROP TABLE IF EXISTS "{name}"')
        con.execute(f'CREATE TABLE "{name}" AS SELECT * FROM tmp_df')
    finally:
        con.unregister("tmp_df")


def _profiles(con) -> dict[str, dict]:
    """{table: {column: profile, '': [table notes]}}; empty for documents
    read before profiles existed."""
    exists = con.execute(
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = '_profiles'"
    ).fetchone()[0]
    if not exists:
        return {}
    found: dict[str, dict] = {}
    for table, column, profile in con.execute("SELECT table_name, column_name, profile FROM _profiles").fetchall():
        entry = found.setdefault(table, {"": []})
        if column:
            entry[column] = profile
        else:
            entry[""].append(profile)
    return found


def document_info(doc_id: str) -> dict:
    con = _connect(doc_id)
    try:
        rows = con.execute("SELECT key, value FROM _document").fetchall()
    finally:
        con.close()
    return {k: json.loads(v) for k, v in rows}


def glossary(doc_id: str) -> dict[str, str]:
    con = _connect(doc_id)
    try:
        return dict(con.execute("SELECT term, english FROM _glossary").fetchall())
    finally:
        con.close()


def sections(doc_id: str) -> list[dict]:
    con = _connect(doc_id)
    try:
        rows = con.execute(
            "SELECT section_id, page_from, page_to, heading, content FROM document_sections ORDER BY section_id"
        ).fetchall()
    finally:
        con.close()
    return [
        {"section_id": r[0], "page_from": r[1], "page_to": r[2], "heading": r[3] or "", "content": r[4] or ""}
        for r in rows
    ]


def table_list(doc_id: str) -> list[dict]:
    con = _connect(doc_id)
    try:
        rows = con.execute("SELECT table_name, location, heading, row_count FROM _tables").fetchall()
    finally:
        con.close()
    return [{"name": r[0], "where": r[1], "heading": r[2], "rows": r[3]} for r in rows]


def table_frames(doc_id: str, max_rows: int = 5000) -> dict[str, "pd.DataFrame"]:
    """The document's tables as DataFrames (at most `max_rows` rows each),
    for checks done by code, never for the model."""
    con = _connect(doc_id)
    try:
        names = [r[0] for r in con.execute("SELECT table_name FROM _tables").fetchall()]
        return {name: con.execute(f'SELECT * FROM "{name}" LIMIT {int(max_rows)}').df() for name in names}
    finally:
        con.close()


def _short(value) -> str:
    text = "" if value is None else str(value)
    return text if len(text) <= MAX_CELL_CHARS else text[: MAX_CELL_CHARS - 3] + "..."


def schema_summary(doc_id: str, alias: str, sample_rows: int = SAMPLE_ROWS, with_text: bool = True) -> str:
    """The ONLY view of a document's tables that reaches the model: names,
    columns with a one-line profile of their values, row counts and a few
    sample rows. Tables are named `<alias>.<table>` because several
    documents can be open at once."""
    con = _connect(doc_id)
    try:
        info = {r[0]: r for r in con.execute("SELECT table_name, location, heading, row_count FROM _tables").fetchall()}
        profiles = _profiles(con)
        parts: list[str] = []
        for n, (name, location, heading, row_count) in enumerate(info.values()):
            if n >= MAX_TABLES_IN_SCHEMA:
                parts.append(f"(and {len(info) - n} more tables: " + ", ".join(list(info)[n:]) + ")")
                break
            columns = con.execute(f'DESCRIBE "{name}"').fetchall()
            sample = con.execute(f'SELECT * FROM "{name}" LIMIT {int(sample_rows)}').fetchall()
            described = profiles.get(name, {})
            if len(described) > 1:
                col_text = "".join(
                    f'\n    "{c[0]}" {c[1]}' + (f": {described[c[0]]}" if described.get(c[0]) else "") for c in columns
                )
            else:
                col_text = " " + ", ".join(f'"{c[0]}" {c[1]}' for c in columns)
            sample_text = "\n".join("    " + " | ".join(_short(v) for v in row) for row in sample)
            where = f", {location}" if location else ""
            title = f', heading "{heading}"' if heading else ""
            notes = list(described.get("", []))
            names = [c[0] for c in columns]
            if "is_total_row" in names:
                notes.append("is_total_row = TRUE marks Summe/Gesamt lines: exclude them when you add up rows")
            if "source_page" in names:
                notes.append("source_page = PDF page of each row")
            note_text = ("\n  note: " + "; ".join(notes)) if notes else ""
            parts.append(
                f"TABLE {alias}.\"{name}\" ({row_count} rows{where}{title})\n"
                f"  columns:{col_text}{note_text}\n  first rows:\n{sample_text}"
            )
        count = con.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(content)), 0) FROM document_sections").fetchone()
        if count[0] and with_text:
            parts.append(
                f"TABLE {alias}.document_sections ({count[0]} text sections, {count[1]} characters): "
                f"section_id, page_from, page_to, heading, content. The document's running text; "
                f"search it with ILIKE for words that are not in a table."
            )
        return "\n\n".join(parts) if parts else f"(document {alias} has no tables)"
    finally:
        con.close()


def overview(doc_id: str) -> str:
    """A short description of one document for the routing step: what it
    is, what tables it holds, and its headings with page numbers. Enough to
    tell which document a question is about and whether it needs the
    tables or the text."""
    meta = document_info(doc_id)
    lines = [f"type: {meta.get('source_type', '?')}"]
    if meta.get("page_count"):
        lines.append(f"pages: {meta['page_count']}")
    tables = table_list(doc_id)
    if tables:
        shown = "; ".join(
            f"{t['name']} ({t['rows']} rows, {t['where']}{', ' + repr(t['heading']) if t['heading'] else ''})"
            for t in tables[:12]
        )
        more = f" and {len(tables) - 12} more" if len(tables) > 12 else ""
        lines.append(f"tables: {shown}{more}")
        con = _connect(doc_id)
        try:
            for t in tables[:6]:
                names = [c[0] for c in con.execute(f'DESCRIBE "{t["name"]}"').fetchall()
                         if c[0] not in ("source_page", "is_total_row")]
                extra = f" and {len(names) - 15} more" if len(names) > 15 else ""
                lines.append(f"columns of {t['name']}: " + ", ".join(names[:15]) + extra)
        finally:
            con.close()
    secs = sections(doc_id)
    if secs:
        headings = []
        for s in secs:
            if s["heading"] and (not headings or headings[-1][0] != s["heading"]):
                page = f" (p. {s['page_from']})" if s["page_from"] else ""
                headings.append((s["heading"], f"{s['heading'][:60]}{page}"))
        if headings:
            lines.append("headings: " + "; ".join(h[1] for h in headings[:25]))
        lines.append("text starts: " + " ".join(secs[0]["content"].split())[:300])
    if meta.get("warnings"):
        lines.append("warnings: " + "; ".join(meta["warnings"]))
    return "\n  ".join(lines)
