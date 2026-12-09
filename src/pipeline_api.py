"""
The pipeline service (FastAPI, port 8080, reachable only from this Mac).

  POST /ingest        a file in, the chat's document list out
  POST /query         a question in, the answer (and maybe a download) out
  GET  /export/{id}   a generated CSV/Excel file
  GET  /status        how many questions are being worked on right now
  GET  /health        is the service up, which models are installed

How a question is answered (/query):

  1. The answer language is decided by code from the question itself
     (language.py): English question -> English answer, German -> German.
  2. ROUTER: the model looks at the chat's documents (a short overview of
     each) and the question, and decides: table calculation, text reading,
     normal chat, or a clarifying question; and which document(s).
     Default: the newest document. A document named by the user ("in
     Lager.xlsx", "the first invoice") is used instead.
  3a. table: the model writes Python/SQL against the document tables; it
      runs in the sandbox; on an error it gets one retry with the error
      message. The exact result is phrased by the model. If the tables
      can't answer it, the text is tried next.
  3b. text: the best-matching passages (or the whole text, if short) go to
      the model, which answers with page numbers.
  3c. chat: normal conversation.
  3d. clarify: the model's one-line question goes back to the user.
  4. LANGUAGE GUARD: if the reply came out in the wrong language anyway, it
     is rewritten once.

Endpoints are plain `def`, not `async def`: the work inside is blocking
(model calls, file parsing, the sandbox), and FastAPI runs plain `def`
endpoints in a thread pool, so one long upload doesn't block /status.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import math
import re
import shutil
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

import config
import data_layer
import export_check
import llm
import prompts
import compaction
import registry
from chat_memory import format_history
from execution_sandbox import run_generated_code
from language import LANGUAGE_NAMES, chat_language, detect_language
from smart_router import IngestError, ingest_file, warm_converter
from table_check import notice_text
from tidy import tidy

MAX_RESULT_CHARS = 20000
MAX_NOTICES_SHOWN = 4

# Files that could not be read, per chat. Open WebUI sends every file of a
# chat again with each new message; a file that failed is reported once,
# not under every answer. Kept in memory on purpose: after an update and
# restart, a file is tried again (the update may have fixed it).
_failed: dict[tuple[str, str], str] = {}

_ingest_lock = threading.Lock()
_busy_lock = threading.Lock()
_busy = 0

# At most 10 MB per file and 5 old files (pipeline.log.1 ... .5), so the
# log can never fill the disk.
logging.basicConfig(
    handlers=[logging.handlers.RotatingFileHandler(
        config.LOG_FILE, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8",
    )],
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("pipeline")


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    await run_in_threadpool(llm.warm, config.MAIN_MODEL)
    await run_in_threadpool(warm_converter)
    yield


app = FastAPI(title="Document Intelligence Pipeline", lifespan=_lifespan)


# --- helpers ------------------------------------------------------------------------------------

def _messages(language: str) -> dict:
    return prompts.MESSAGES.get(language, prompts.MESSAGES["de"])


def _format_history(history: list[dict], budget: int | None = None, summary: dict | None = None) -> str:
    return format_history(history, budget=budget, summary=summary)


# Characters of Chinese, Japanese and Korean script. Qwen models sometimes
# slip such a word into a German or English answer ("language mixing",
# named in the model card); an answer with one that the question, the chat
# and the sources do not contain is rewritten.
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]")


def _foreign_script(answer: str, context: str) -> bool:
    return any(ch not in context for ch in set(_CJK.findall(answer)))


def _previous_language(history: list[dict]) -> str | None:
    return chat_language([str(m["content"]) for m in history if m.get("role") == "user" and m.get("content")])


def _extract_code(text: str) -> str | None:
    match = re.search(r"```(?:python)?\s*(.*?)```", text, re.DOTALL)
    return match.group(1).strip() if match else None


def _parse_json(text: str) -> dict | None:
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not match:
        return None
    try:
        value = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _result_text(result) -> str:
    text = json.dumps(result, ensure_ascii=False, default=str)
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + " ... (result cut off here, it is longer)"
    return text


def _ask(model: str, system: str, user: str, thinking: str, json_mode: bool = False,
         profile: str = "exact", max_tokens: int | None = None) -> str:
    """One model call. profile: "exact" for steps checked by code (routing,
    table code), "answer" for answers from documents, "chat" for
    conversation (llm.SAMPLING). max_tokens defaults to the code limit."""
    return llm.chat(
        model,
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        thinking=thinking,
        json_mode=json_mode,
        profile=profile,
        max_tokens=config.MAX_TOKENS_CODE if max_tokens is None else max_tokens,
    )


# --- upload -------------------------------------------------------------------------------------

def _warnings_text(warnings: list[str], language: str, name: str) -> list[str]:
    """Upload warnings worth showing to the user, in their language."""
    shown = []
    for w in warnings:
        scans = re.match(r"(\d+) of (\d+) pages are scans", w)
        if "scan quality is low" in w:
            shown.append(
                f"Note: {name} is a low-quality scan, so some characters may be misread. Please check important numbers."
                if language == "en" else
                f"Hinweis: {name} ist ein Scan in schlechter Qualität, einzelne Zeichen können falsch gelesen sein. Bitte wichtige Zahlen prüfen."
            )
        elif "could not be read completely" in w:
            shown.append(
                f"Note: some pages of {name} could not be read completely."
                if language == "en" else f"Hinweis: Einige Seiten von {name} konnten nicht vollständig gelesen werden."
            )
        elif scans and language == "en":
            shown.append(f"Note: {scans.group(1)} of {scans.group(2)} pages of {name} are scans and were read with text recognition (OCR).")
        elif scans:
            shown.append(f"Hinweis: {scans.group(1)} von {scans.group(2)} Seiten von {name} sind Scans und wurden per Texterkennung (OCR) gelesen.")
    return shown


def _notices_text(notices: list[dict], language: str, name: str) -> list[str]:
    """What the table checks found, for the user, at most a few lines."""
    lines = [t for t in (notice_text(n, language, name) for n in notices) if t]
    if len(lines) > MAX_NOTICES_SHOWN:
        rest = len(lines) - MAX_NOTICES_SHOWN
        lines = lines[:MAX_NOTICES_SHOWN] + [
            f"({rest} more notes about {name}; ask about the file to hear them.)" if language == "en"
            else f"({rest} weitere Hinweise zu {name}; fragen Sie nach der Datei, um sie zu hören.)"
        ]
    return lines


def _build_glossary(result) -> dict[str, str]:
    """English meanings of the document's German column names and headings,
    made once at upload so English answers can explain them consistently."""
    terms: list[str] = []
    for name, df in result.tables.items():
        terms += [str(c) for c in df.columns if c not in ("source_page", "is_total_row") and not str(c).startswith("column_")]
        heading = result.table_info.get(name, {}).get("heading")
        if heading:
            terms.append(heading)
    terms += [s["heading"] for s in result.sections if s.get("heading")][:30]
    terms = list(dict.fromkeys(t.strip() for t in terms if t and t.strip() and not t.strip().isdigit()))[:150]
    if not terms:
        return {}
    try:
        reply = _ask(config.MAIN_MODEL, prompts.GLOSSARY, json.dumps(terms, ensure_ascii=False), "off", json_mode=True)
        parsed = _parse_json(reply) or {}
        return {str(k): str(v) for k, v in parsed.items() if str(k) in terms and v}
    except llm.ModelError:
        logger.warning("glossary skipped: model not reachable")
        return {}


@app.post("/ingest")
def ingest(
    file: UploadFile,
    source_id: str | None = Form(None),
    chat_id: str | None = Form(None),
    language: str | None = Form(None),
):
    name = file.filename or "upload"
    language = language if language in ("en", "de") else "de"

    failed_key = (source_id or "", chat_id or "")
    if source_id and failed_key in _failed:
        # Already reported in this chat: stay quiet this time.
        available, _ = registry.chat_documents(chat_id)
        return {"doc_id": None, "cached": True, "failed": True, "warnings": [], "warnings_text": [],
                "documents": [d["name"] for d in available]}

    known = registry.known_source(source_id)
    if not known:
        with _ingest_lock:
            # Another request may have read the same file while this one waited.
            known = registry.known_source(source_id)
            if not known:
                doc_id = uuid.uuid4().hex[:12]
                safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in name)
                dest = config.STORAGE_DIR / f"{doc_id}_{safe_name}"
                with open(dest, "wb") as f:
                    shutil.copyfileobj(file.file, f)
                started = time.monotonic()
                try:
                    result = ingest_file(dest)
                    glossary = _build_glossary(result)
                    data_layer.load_into_duckdb(doc_id, result, glossary)
                except IngestError as e:
                    dest.unlink(missing_ok=True)
                    data_layer.db_path(doc_id).unlink(missing_ok=True)
                    logger.warning("ingest refused %s: %s %s", name, e.code, e.detail)
                    message = _messages(language).get(e.code, _messages(language)["broken"])
                    if source_id:
                        _failed[failed_key] = name
                    return JSONResponse(status_code=422, content={"message": message.format(name=name, detail=e.detail)})
                except Exception:
                    logger.exception("ingest failed for %s", name)
                    dest.unlink(missing_ok=True)
                    data_layer.db_path(doc_id).unlink(missing_ok=True)
                    if source_id:
                        _failed[failed_key] = name
                    return JSONResponse(status_code=422, content={"message": _messages(language)["broken"].format(name=name, detail="")})
                registry.remember(source_id, chat_id, doc_id, name, result.source_type)
                logger.info(
                    "ingested doc_id=%s file=%s type=%s tables=%s sections=%s %.1fs warnings=%s",
                    doc_id, name, result.source_type, len(result.tables), len(result.sections),
                    time.monotonic() - started, result.metadata.get("warnings"),
                )
                available, _ = registry.chat_documents(chat_id)
                warnings = result.metadata.get("warnings", [])
                shown = _warnings_text(warnings, language, name) + _notices_text(
                    result.metadata.get("notices") or [], language, name)
                return {"doc_id": doc_id, "cached": False, "warnings": warnings,
                        "warnings_text": shown,
                        "documents": [d["name"] for d in available]}

    already, _ = registry.chat_documents(chat_id)
    new_here = all(d["doc_id"] != known for d in already)
    registry.remember(source_id, chat_id, known, name)
    available, _ = registry.chat_documents(chat_id)
    shown: list[str] = []
    if new_here:
        # Read before (in another chat): this chat hasn't heard the notes yet.
        try:
            meta = data_layer.document_info(known)
            warnings = [w for w in meta.get("warnings", []) if isinstance(w, str)]
            shown = _warnings_text(warnings, language, name) + _notices_text(meta.get("notices") or [], language, name)
        except Exception:
            logger.exception("notes of %s could not be repeated", name)
    return {"doc_id": known, "cached": True, "warnings": [], "warnings_text": shown, "documents": [d["name"] for d in available]}


# --- questions ----------------------------------------------------------------------------------

class QueryRequest(BaseModel):
    question: str
    chat_id: str | None = None
    history: list[dict] = Field(default_factory=list)
    model: str = "main"
    thinking: str | None = None
    language: str | None = None


def _route(model, thinking, docs, missing, history_text, question, language_name) -> dict:
    user = prompts.router_user(docs, [m["name"] for m in missing], history_text, question, language_name)
    try:
        reply = _ask(model, prompts.ROUTER, user, thinking, json_mode=True, max_tokens=config.MAX_TOKENS_ROUTER)
    except llm.ModelError:
        raise
    route = _parse_json(reply) or {}
    aliases = {d["alias"] for d in docs}
    action = route.get("action") if route.get("action") in ("table", "text", "chat", "clarify") else None
    chosen = [a for a in route.get("documents") or [] if a in aliases]
    if action is None:
        # Unreadable routing reply: fall back to the newest document.
        newest = docs[-1]
        action = "table" if data_layer.table_list(newest["doc_id"]) else "text"
        logger.warning("router reply unreadable, defaulting to %s: %r", action, reply[:300])
    if action in ("table", "text") and not chosen:
        chosen = [docs[-1]["alias"]]
    if action == "clarify" and not str(route.get("clarify_question") or "").strip():
        action, chosen = ("table" if data_layer.table_list(docs[-1]["doc_id"]) else "text"), [docs[-1]["alias"]]
    export = route.get("export") if route.get("export") in ("csv", "xlsx") else "none"
    terms = [str(t) for t in route.get("search_terms") or [] if str(t).strip()][:12]
    return {
        "action": action,
        "documents": chosen,
        "export": export,
        "search_terms": terms,
        "clarify_question": str(route.get("clarify_question") or "").strip(),
    }


def _answer_from_tables(model, thinking, selected, route, question, language_name, history_text, chat_id=None):
    """Code -> sandbox -> phrased answer. Returns (answer, export) or None if
    the tables couldn't answer it (the caller then tries the text)."""
    schemas = "\n\n".join(
        f'Document {d["alias"]}: "{d["name"]}"\n' + data_layer.schema_summary(d["doc_id"], d["alias"]) for d in selected
    )
    system = prompts.CODE + (prompts.CODE_EXPORT_RULE if route["export"] != "none" else "")
    code_prompt = prompts.code_user(schemas, history_text, question, route["export"])

    export_id = export_name = export_path = None
    if route["export"] != "none":
        export_id = uuid.uuid4().hex[:12]
        # Named after the document the data comes from, not the template.
        template = export_check.template_alias(question, selected)
        source = next((d for d in selected if d["alias"] != template), selected[0])
        stem = re.sub(r"[^\w.-]", "_", Path(source["name"]).stem)[:60] or "export"
        export_name = export_check.next_export_name(chat_id, stem, route["export"])
        export_path = str(config.EXPORT_DIR / f"{export_id}__{export_name}")

    documents = {d["alias"]: d["doc_id"] for d in selected}
    raw = _ask(model, system, code_prompt, thinking)
    code = _extract_code(raw)
    outcome = run_generated_code(documents, code, export_path=export_path) if code else None
    if outcome is None or not outcome.success:
        error = "Your reply did not contain a ```python code block." if code is None else outcome.error
        retry = (
            f"{code_prompt}\n\nYour previous reply:\n{code or raw}\n\nfailed with this error:\n{error}\n\n"
            f"Fix it and output only the corrected ```python code block."
        )
        code = _extract_code(_ask(model, system, retry, thinking))
        outcome = run_generated_code(documents, code, export_path=export_path) if code else None
    if outcome is None or not outcome.success:
        logger.error("table answer failed: question=%r error=%s", question, outcome.error if outcome else "no code")
        return None

    result = outcome.result
    if isinstance(result, dict) and "not_in_data" in result and any(data_layer.sections(d["doc_id"]) for d in selected):
        logger.info("tables don't hold it (%s), trying the text", result.get("not_in_data"))
        return None

    gloss = {}
    for d in selected:
        gloss.update(data_layer.glossary(d["doc_id"]))
    glossary_text = "\n".join(f"{k} -> {v}" for k, v in gloss.items()) if language_name == "English" else ""
    export = None
    export_note = ""
    if outcome.export and export_path and Path(export_path).exists():
        made = _checked_export(selected, question, export_path)
        if made is None:
            fixed = _fixed_template_export(selected, question, code_prompt, code, system, model, thinking, documents, export_path)
            if fixed is not None:
                code, outcome, made = fixed
        if made is None:
            Path(export_path).unlink(missing_ok=True)
            export_note = (
                "\nNO download file was made: the rows the code produced were copied from the template "
                "file, not taken from the document with the data. Say this plainly in one or two sentences "
                "and ask the user to say again which file holds the data and which one is only the layout."
            )
        else:
            export = {"id": export_id, "name": export_name, "rows": outcome.export.get("rows")}
            export_note = f"\nA download file was made ({outcome.export.get('rows')} rows). It is linked below your reply.{made}"
        result = outcome.result
    names = ", ".join(f'{d["alias"]} = "{d["name"]}"' for d in selected)
    answer = _ask(
        model, prompts.ANSWER,
        prompts.answer_user(question, language_name, names, code, _result_text(result), glossary_text, export_note),
        thinking, profile="answer", max_tokens=config.MAX_TOKENS_ANSWER,
    )
    logger.info("table answer peak_mem=%.0fMB code:\n%s\nresult: %s", outcome.peak_memory_mb, code, _result_text(result)[:2000])
    try:
        tables = {d["alias"]: data_layer.table_list(d["doc_id"]) for d in selected}
        answer = export_check.plain_names(answer, selected, tables)
    except Exception:
        logger.exception("internal names could not be replaced")
    return answer, export


def _export_sources(selected, export_path) -> tuple[int, dict[str, int]]:
    frame = export_check.read_export(export_path)
    documents = {d["alias"]: list(data_layer.table_frames(d["doc_id"]).values()) for d in selected}
    return len(frame), export_check.row_sources(frame, documents)


def _checked_export(selected, question, export_path) -> str | None:
    """Where the rows of a download file come from, as a note for the
    answer; None if they were copied from the file the user gave as the
    template (the file must not go out like that). With one document there
    is nothing to check."""
    if len(selected) < 2:
        return ""
    try:
        rows, sources = _export_sources(selected, export_path)
    except Exception:
        logger.exception("export rows could not be checked")
        return ""
    template = export_check.template_alias(question, selected)
    logger.info("export rows=%d sources=%s template=%s", rows, sources, template)
    if export_check.copied_from_template(sources, template, rows):
        return None
    names = {d["alias"]: d["name"] for d in selected}
    found = ", ".join(f'{n} of them in "{names[a]}"' for a, n in sources.items() if n)
    note = f"\nWhere the {rows} rows of the file come from (checked by code): {found or 'not found in any document'}."
    if template:
        note += f' "{names[template]}" was only the layout template.'
    return note


def _fixed_template_export(selected, question, code_prompt, code, system, model, thinking, documents, export_path):
    """One more try after the rows were copied from the template."""
    template = export_check.template_alias(question, selected)
    names = {d["alias"]: d["name"] for d in selected}
    sources = [a for a in names if a != template]
    retry = (
        f"{code_prompt}\n\nYour previous code:\n```python\n{code}\n```\n\nwrote a file whose rows were copied "
        f'from {template} ("{names.get(template)}"). That file is only the template: take its column names and '
        f"their order, nothing else. Every row must come from {', '.join(sources)}. Output only the corrected "
        f"```python code block."
    )
    try:
        new_code = _extract_code(_ask(model, system, retry, thinking))
    except llm.ModelError:
        logger.exception("template retry failed")
        return None
    if not new_code:
        return None
    outcome = run_generated_code(documents, new_code, export_path=export_path)
    if not outcome.success or not outcome.export or not Path(export_path).exists():
        return None
    made = _checked_export(selected, question, export_path)
    return None if made is None else (new_code, outcome, made)


_TOKEN = re.compile(r"[\wäöüß]{3,}", re.IGNORECASE)


def _passages(selected, terms: list[str], question: str) -> tuple[str, bool]:
    """The document text for a text question: all of it if it fits, otherwise
    the best-matching sections (plus each document's first section, which
    usually names the parties, date and subject)."""
    blocks = []
    for d in selected:
        overview = data_layer.overview(d["doc_id"])
        for s in data_layer.sections(d["doc_id"]):
            pages = ""
            if s["page_from"]:
                pages = f", p. {s['page_from']}" + (f"-{s['page_to']}" if s["page_to"] and s["page_to"] != s["page_from"] else "")
            label = f'[{d["name"]}{pages}]' + (f' {s["heading"]}' if s["heading"] else "")
            blocks.append({"doc": d["alias"], "id": s["section_id"], "label": label, "text": s["content"], "overview": overview})
    header = "\n".join(f'Document "{d["name"]}": {data_layer.overview(d["doc_id"])}' for d in selected)
    # Spreadsheets and CSV files are mostly tables: a summary or "what is
    # in this file" needs to see them (columns, what their values look
    # like, the first rows), not only the few loose text lines around them.
    for d in selected:
        if data_layer.table_list(d["doc_id"]):
            header += f'\n\nTables of "{d["name"]}":\n' + data_layer.schema_summary(
                d["doc_id"], d["alias"], sample_rows=data_layer.TEXT_ROUTE_SAMPLE_ROWS, with_text=False)
    total = sum(len(b["text"]) + len(b["label"]) for b in blocks)

    def render(chosen):
        return header + "\n\n" + "\n\n".join(f"{b['label']}\n{b['text']}" for b in chosen)

    if total <= config.TEXT_FULL_BUDGET_CHARS:
        return render(blocks), False

    words = [t.lower() for t in terms] + [w.lower() for w in _TOKEN.findall(question) if len(w) >= 4]
    words = list(dict.fromkeys(words))
    n = len(blocks)
    lowered = [(b["label"] + "\n" + b["text"]).lower() for b in blocks]
    scores = [0.0] * n
    for word in words:
        hits = [text.count(word) for text in lowered]
        df = sum(1 for h in hits if h)
        if not df:
            continue
        idf = math.log(1 + n / df)
        for i, h in enumerate(hits):
            if h:
                scores[i] += idf * (1 + math.log(h)) * (2 if word in blocks[i]["label"].lower() else 1)

    budget = config.TEXT_FULL_BUDGET_CHARS - len(header)
    chosen_ids = set()
    for d in selected:
        first = next((i for i, b in enumerate(blocks) if b["doc"] == d["alias"]), None)
        if first is not None:
            limit = config.TEXT_FULL_BUDGET_CHARS // (4 * len(selected))
            if len(blocks[first]["text"]) > limit:
                blocks[first] = {**blocks[first], "text": blocks[first]["text"][:limit] + " ..."}
            chosen_ids.add(first)
            budget -= len(blocks[first]["text"])
    for i in sorted(range(n), key=lambda k: -scores[k]):
        if scores[i] <= 0 or budget <= 200:
            break
        if i in chosen_ids:
            continue
        if len(blocks[i]["text"]) > budget:
            # Too long for what's left: keep the part around the first match.
            text = blocks[i]["text"]
            hit = min((text.lower().find(w) for w in words if w in text.lower()), default=0)
            start = max(0, hit - budget // 3)
            blocks[i] = {**blocks[i], "text": "... " + text[start:start + budget - 8] + " ..."}
        chosen_ids.add(i)
        budget -= len(blocks[i]["text"])
    if len(chosen_ids) <= len(selected):
        # Nothing matched: give the beginning of the document(s).
        for i in range(n):
            if budget <= 0:
                break
            if i not in chosen_ids and len(blocks[i]["text"]) <= budget:
                chosen_ids.add(i)
                budget -= len(blocks[i]["text"])
    return render([blocks[i] for i in sorted(chosen_ids)]), True


def _guard_language(model, answer: str, language: str, context: str = "") -> str:
    # In another language the model follows the user; only other scripts are checked.
    wrong_language = (language in ("en", "de") and len(answer) >= 40
                      and detect_language(answer, previous=language) != language)
    foreign = _foreign_script(answer, context)
    if not wrong_language and not foreign:
        return answer
    logger.info("language guard: rewriting reply into %s (%s)", language, "other script" if foreign else "language")
    try:
        rewritten = _ask(model, prompts.REWRITE.format(language=LANGUAGE_NAMES[language]), answer, "off",
                         profile="answer", max_tokens=config.MAX_TOKENS_ANSWER)
    except llm.ModelError:
        return answer
    return rewritten or answer


@app.post("/query")
def query(request: QueryRequest):
    global _busy
    with _busy_lock:
        _busy += 1
    started = time.monotonic()
    try:
        return _query(request, started)
    finally:
        with _busy_lock:
            _busy -= 1


def _query(request: QueryRequest, started: float):
    question = request.question.strip()
    # Decided here for every question; the function's own guess (request.language)
    # only picks its status lines.
    language = detect_language(question, previous=_previous_language(request.history))
    language_name = LANGUAGE_NAMES[language]
    model = config.MODEL_CHOICES.get(request.model, config.MAIN_MODEL)
    thinking = (request.thinking or config.THINKING_DEFAULT).lower()
    summary = compaction.load(request.chat_id)
    history_text = _format_history(request.history, budget=config.HISTORY_ROUTER_CHARS, summary=summary)
    full_history = _format_history(request.history, budget=config.HISTORY_BUDGET_CHARS, summary=summary)
    text = _messages(language)
    context = question + "\n" + full_history

    available, missing = registry.chat_documents(request.chat_id)
    docs = [
        {
            "alias": f"d{i + 1}",
            "doc_id": e["doc_id"],
            "name": e["name"],
            "newest": i == len(available) - 1,
            "overview": data_layer.overview(e["doc_id"]),
        }
        for i, e in enumerate(available)
    ]

    try:
        if not docs:
            route = {"action": "chat", "documents": [], "export": "none", "search_terms": [], "clarify_question": ""}
            if missing:
                route = {**route, "action": "missing"}
        else:
            route = _route(model, thinking, docs, missing, history_text, question, language_name)

        selected = [d for d in docs if d["alias"] in route["documents"]]
        export = None
        answer = None
        action = route["action"]

        if action == "missing":
            answer = text["missing_docs"].format(names=", ".join(f'"{m["name"]}"' for m in missing))
        elif action == "clarify":
            answer = route["clarify_question"]
        elif action == "table":
            outcome = _answer_from_tables(model, thinking, selected, route, question, language_name, history_text, request.chat_id)
            if outcome:
                answer, export = outcome
            elif any(data_layer.sections(d["doc_id"]) for d in selected):
                action = "text"
            else:
                answer = text["failed"]
        if action == "text":
            passages, partial = _passages(selected, route["search_terms"], question)
            context += "\n" + passages
            answer = _ask(model, prompts.TEXT, prompts.text_user(question, language_name, full_history, passages, partial),
                          thinking, profile="answer", max_tokens=config.MAX_TOKENS_ANSWER)
        elif action == "chat":
            note = (
                "Documents in this chat: " + ", ".join(f'"{d["name"]}"' for d in docs)
                if docs else "No documents are attached in this chat."
            )
            answer = _ask(model, prompts.CHAT, prompts.chat_user(question, language_name, full_history, note),
                          thinking, profile="chat", max_tokens=config.MAX_TOKENS_ANSWER)

        if action == "table" and answer and _foreign_script(answer, context):
            context += "\n" + "\n".join(data_layer.overview(d["doc_id"]) or "" for d in selected)
        answer = tidy(_guard_language(model, answer or text["failed"], language, context))
    except llm.ModelError as e:
        logger.error("model error: %s", e)
        return {"answer": text["model_down"], "export": None, "documents": [], "action": "error"}

    compaction.maybe_start(request.chat_id, model, request.history, lambda: _busy)

    logger.info(
        "query lang=%s model=%s think=%s action=%s docs=%s export=%s %.1fs question=%r",
        language, model, thinking, action, [d["name"] for d in selected], route.get("export"),
        time.monotonic() - started, question,
    )
    return {"answer": answer, "export": export, "documents": [d["name"] for d in selected], "action": action, "language": language}


# --- downloads, status, health ------------------------------------------------------------------

@app.get("/export/{export_id}")
def export_file(export_id: str):
    if not re.fullmatch(r"[0-9a-f]{12}", export_id):
        raise HTTPException(status_code=404)
    matches = list(config.EXPORT_DIR.glob(f"{export_id}__*"))
    if not matches:
        raise HTTPException(status_code=404)
    path = matches[0]
    return FileResponse(path, filename=path.name.split("__", 1)[1])


@app.get("/status")
def status():
    # busy: questions being answered now; slots: how many Ollama answers at once.
    return {"busy": _busy, "slots": config.OLLAMA_NUM_PARALLEL}


@app.get("/health")
def health():
    installed = llm.installed_models()
    return {
        "status": "ok",
        "models": {key: {"name": name, "installed": name in installed} for key, name in config.MODEL_CHOICES.items()},
    }
