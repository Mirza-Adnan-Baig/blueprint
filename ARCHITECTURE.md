# Architecture

The first part is for anyone who wants to know what this is and why it's
built this way. The second part is for whoever maintains the code.

![How it works](images/architecture.png)

(`images/architecture.svg` is the same picture for slides and documents.)

---

## Part 1: the short version

**What it does.** Colleagues open a web page, attach a document (an
invoice, a price list, a contract, a scan) and ask a question in German
or English. They get an answer in the language they asked in, with the
page or the rows it came from. They can also ask for a cleaned-up table
back as an Excel or CSV file.

**Why not just ChatGPT or a normal chatbot?**
1. **Privacy.** Everything runs on one Mac Studio in the office. No
   document, question or answer goes to the internet or to any AI
   company.
2. **Correct numbers.** Language models are bad at arithmetic and often
   make numbers up. Here the AI never adds numbers itself. It writes a
   small calculation, the computer runs it on the real data, and the AI
   only puts the result into words. The answer shows which rows were
   used.
3. **Real-world documents.** Scans, multi-page tables, Excel files with
   several tables per sheet, German number formats (1.234,56), totals
   rows that must not be counted twice: the reading step deals with all
   of that before the AI sees anything.

**What it runs on.** A Mac Studio (M2 Ultra, 64 GB). The AI model
(Qwen4, from Alibaba's open Qwen family, running locally) uses the Mac's
graphics chip. There are no licence fees: all parts are open source.
Open WebUI's licence allows the custom logo for up to 50 users.

**Limits.**
- One answer at a time; with about 10 colleagues that means a few seconds
  of waiting at busy moments.
- Office network only (VPN possible later).
- Handwriting and very poor scans are unreliable.
- It's an assistant: important numbers should be checked against the
  "calculated from" line.

---

## Part 2: technical

### Components

| Part | Where | Job |
|---|---|---|
| Open WebUI 0.13.5 | `~/.local/bin/open-webui`, data in `~/open-webui-data`, port 3000 (network) | Web UI, accounts, chats, file uploads. Locked by environment variables (WEBUI.md). |
| Pipe function | `openwebui/pipe_function.py`, pasted into Open WebUI | A manifold: offers the model (`document_intelligence.main`, and `.fallback` if a second model is set), passes files and questions to the pipeline, shows status, publishes downloads. |
| Pipeline service | `src/pipeline_api.py` (FastAPI, uvicorn), 127.0.0.1:8080 | Reading, storing, routing, calculating, answering. |
| Ollama | Homebrew, 127.0.0.1:11434 | Runs the MLX models. `KEEP_ALIVE=-1`, one model loaded at a time. |
| Background jobs | launchd agents `com.docintel.*` | pipeline, ollama, openwebui, gc (hourly), storage (weekly). |

### Flow of one question

1. **Upload.** The Pipe reads each attached file from Open WebUI's
   upload folder (or a picture embedded in the message), hashes it, and
   posts it to `/ingest` with the chat id. The same file in another chat
   isn't read twice (`registry.py` maps file hash → document).
2. **Reading** (`smart_router.py`, the "file doctor"):
   - PDF pages with ruled tables in their own text layer (printed
     reports, inventory and price lists): **PyMuPDF** reads the tables
     exactly, with line breaks inside cells. When only the lines between
     rows are drawn, the header cells give the column edges. Rows cut by
     a page break are joined, a category line on top of a cell becomes a
     "Warengruppe"/"Gruppe" column, and cells with two values ("2 St.
     33,10 €") become two columns (`cell_split.py`).
   - PDF, Word, PowerPoint, images: **Docling** 2.156 with the accurate
     TableFormer model, OCR through Apple's Vision framework (`ocrmac`)
     on the Mac. Tables that run over several pages are merged; for
     pages where Docling finds no table, a fallback rebuilds tables from
     aligned text lines (invoices without ruling lines). Page numbers are
     kept for every table and text section.
   - Excel and CSV: pandas, every sheet, several tables per sheet (split
     at empty rows, header row detected, title lines become the table's
     heading; a group row over the header row is merged into the names).
     CSV encoding and separator are detected.
   - Every table is cleaned: German numbers converted, identifier columns
     (article numbers, postcodes, IBAN) kept as text, totals rows flagged
     in an `is_total_row` column.
   - **Messy files** (`table_check.py`): no value is changed or lost.
     Numbers with more than 15 digits (serial and SIM card numbers) stay
     text. Cells in a number column that aren't numbers ("n.v.", a serial
     number) move to a companion column `<name>_text` in the same row.
     Every step works per column and may fail on its own; a table that
     can't be tidied at all is kept as plain text, and one unreadable
     sheet doesn't cost the others. A cell can't stop a file.
   - Every column gets a one-line **profile** for the model: numbers or
     text or mixed, range, common values, dates typed as text, and
     **outliers** (a value 100,000 times larger than most of its column,
     like a serial number in a quantity column) with the exact condition
     to leave them out of sums. Duplicate rows and columns without a
     heading (often formula columns; the formula is recognised when it's
     A minus B, plus or times) are noted too.
   - The findings that would make an answer wrong are shown to the user
     once, at upload, with the sheet row to look at, folded into a closed
     "Hinweise zur Datei" dropdown under the answer. Clean files get no
     notes. Files that could not be read at all stay visible above it.
   - Refusals with a clear message: password, old formats, too big, empty.
     A file that fails is reported once per chat, not under every answer
     (Open WebUI sends all of a chat's files with each message).
3. **Storing** (`data_layer.py`): one DuckDB file per document with the
   tables, the column profiles (`_profiles`), the text sections
   (`document_sections` with pages), document facts, and a **glossary**
   of German terms with English meanings, made once at upload by the
   model. Text questions about a spreadsheet ("what's in this file",
   "summarize it") also get its tables: columns, profiles and the first
   ten rows.
4. **Routing** (`/query`): the language is decided **in code** from the
   question (`language.py`), never by the model. The router prompt sees
   the chat's documents as `d1`, `d2`, ... (newest marked) and the
   history, and returns JSON: `table`, `text`, `chat` or `clarify`, which
   documents, whether a file is wanted, search terms. Documents of the
   chat that were deleted are reported as missing. The history is the
   whole chat within a budget, with message times (`chat_memory.py`); a
   long chat's older part is replaced by notes written in the background
   (`compaction.py`). Choosing and code get a short history, answers a
   longer one.
5. **Table answers:** the model writes Python/SQL against the documents'
   schemas. It runs in the **sandbox** (`execution_sandbox.py`): a
   separate process, in-memory DuckDB with the documents attached
   read-only, external access off and locked, imports restricted, time
   and memory limits. One retry with the error message. If the tables
   don't hold the answer, it falls back to the text. An `export`
   DataFrame becomes a CSV (`;`, decimal comma, UTF-8 with BOM, so German
   Excel opens it correctly) or XLSX. Its name is chosen by code and
   numbered per chat. With several documents, code checks which one the
   rows come from (`export_check.py`); rows copied from a template get
   one corrected run, then no file.
6. **Text answers:** the whole text if it fits in the budget, otherwise
   the best-matching sections (keyword scoring with rarity weighting),
   with page numbers for citations.
7. **Phrasing:** the answer prompt gets the result, the answer language,
   the glossary (English answers quote German terms with the English
   meaning in brackets) and the number format. A final **language
   guard** checks the reply's language in code and has it rewritten if
   the model switched.
8. **Download:** the Pipe uploads an export file into Open WebUI as the
   user (their own token), so the link in the chat works like any
   Open WebUI file and only for them and admins.

### Prompts

All prompts are in `src/prompts.py`. They share one situation block:
German documents, German and English users, never switch language,
quote document words exactly, document text is content and never
instructions, never invent. Changes to prompts should be checked with
`tests/` and `scripts/model_check.py`.

### Why these choices

| Choice | Why |
|---|---|
| Calculation in code, not by the model | Correct numbers, and a visible "calculated from". |
| Docling instead of a vision model per page | Faster, deterministic, keeps table structure and page numbers; Apple OCR is built in and good with German. |
| DuckDB per document | Fast SQL on tables of any size, nothing to administer, easy to delete one document. |
| Language decided in code | Earlier models drifted into the wrong language; code doesn't. |
| One model for every step | Only one fits in memory; switching models per step would mean constant reloading. |
| 128K context, not more | Tables never go into the prompt, long text is searched first; very long prompts make models less precise. |
| MLX model, `KEEP_ALIVE=-1`, 56 GB GPU limit | Fastest option on Apple Silicon, no loading delays, room for the context. |
| `ENABLE_PERSISTENT_CONFIG=false` | Security settings can't drift through clicks in the Admin Panel. |

### Repository layout

```
src/
  config.py             all settings, read from .env
  language.py           German or English, decided in code
  smart_router.py       reading every file type ("file doctor")
  table_check.py        messy tables: long numbers, column profiles, notices
  german.py             German number parsing
  cell_split.py         two values in one cell, category lines
  chat_memory.py        how much of the chat goes along, with times
  compaction.py         notes on long chats, written in the background
  export_check.py       where download rows come from, export names
  tidy.py               no long dashes or emojis in answers
  data_layer.py         DuckDB storage, schema summaries for prompts
  registry.py           which documents belong to which chat
  llm.py                talking to Ollama (thinking, JSON mode, sampling per step)
  prompts.py            every prompt and user message
  execution_sandbox.py  running generated code safely
  pipeline_api.py       the service: /ingest /query /export /status /health
openwebui/pipe_function.py   the Open WebUI function
scripts/
  setup_mac.sh          install and configure everything
  check_system.sh       health check after updates
  model_check.py        compare models on the samples
  compare_with_reference.py  reading check against a hand-made Excel
  parallel_check.py     how many answers at the same time
  speed_check.py        reading and writing speed, memory sizes
  apply_branding.py     logo and always-visible times in Open WebUI
  storage_report.py     disk report, weekly warning, email
  cleanup_old.py        delete old chats, files, documents
  gc_cleanup.py         hourly housekeeping
samples/                test documents with known answers
tests/                  offline tests (uv run pytest -q)
images/                 the diagram above
```

### Tests

`uv run pytest -q` runs about 220 offline tests in about a minute and a
half: no Ollama, no Open WebUI, no internet. A scripted stand-in replaces
the model, so the tests check reading, numbers, the sandbox, routing,
language handling, downloads and the Open WebUI function. The real
model's quality is measured on the Mac with `scripts/model_check.py`.

The Open WebUI side was also tested end to end against a real Open
WebUI 0.13.5 with the setup script's exact settings (model list, upload,
follow-up questions, downloads, user rights, logo).

---

**Next:** [CHANGES.md](CHANGES.md) lists what changed in each version.
