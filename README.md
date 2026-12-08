# Document assistant

Ask questions about your documents (invoices, price lists, stock lists,
contracts, scans) in German or English, and get answers **calculated from
the real data**, with the page or rows they came from. Everything runs
locally on one Mac Studio; no document, question or answer leaves it.

Built from open-source parts: [Open WebUI](https://github.com/open-webui/open-webui)
for the web page, [Ollama](https://ollama.com) with Qwen models for the
AI, [Docling](https://github.com/docling-project/docling) for reading
documents, DuckDB and pandas for the calculations.

![How it works](images/architecture.png)

---

## Start here

| You want to | Read |
|---|---|
| **Set it up on the Mac** (start to finish) | **[SETUP.md](SETUP.md)**: follow it top to bottom. It sends you to the other files when needed. |
| Create accounts, groups, change the logo or name, fix the address | [WEBUI.md](WEBUI.md) |
| Explain it to colleagues | [USER_GUIDE.md](USER_GUIDE.md): how to use it, with an FAQ. Send it to them. |
| Switch models, turn Thinking on, change how long documents are kept | [SETTINGS.md](SETTINGS.md) |
| Check disk space, set up warning emails, delete old chats | [STORAGE.md](STORAGE.md) |
| Update anything (and go back if it breaks) | [UPDATES.md](UPDATES.md) |
| Something doesn't work | [TROUBLESHOOTING.md](TROUBLESHOOTING.md) |
| Understand how it works (also for your boss) | [ARCHITECTURE.md](ARCHITECTURE.md) |
| See what changed | [CHANGES.md](CHANGES.md) |

**First time:** README (this file) → SETUP.md → WEBUI.md → give
USER_GUIDE.md to colleagues. Keep TROUBLESHOOTING.md and SETTINGS.md for
later. Every file ends with a "Next" link to the file that usually comes after it.

---

## What it can do

- Read PDFs (also scans and several documents merged into one PDF),
  Excel (several sheets, several tables per sheet), CSV, Word, PowerPoint
  and photos of tables.
- Answer number questions by **calculating**, not guessing: totals,
  counts, averages, comparisons, filters. The answer says which rows it
  used.
- Answer text questions ("Wie lang ist die Kündigungsfrist?") with page
  citations.
- Work with several documents in one chat: newest by default, a named
  one on request, or compare them. It asks when it's unclear.
- Answer in the language of each question. English answers keep German
  document terms exactly as written, with the English meaning in
  brackets.
- Give tables back as cleaned Excel or CSV files.
- Normal chat without a document.

## Daily commands

On the Mac, in Terminal:

```bash
cd ~/blueprint && bash scripts/check_system.sh          # is everything OK?
cd ~/blueprint && uv run python scripts/storage_report.py   # disk usage
cd ~/blueprint && bash scripts/setup_mac.sh             # apply changed settings, repair
```

## For developers

```bash
uv sync
uv run pytest -q
```
About 220 offline tests, no model or Open WebUI needed. Code layout and
design decisions: [ARCHITECTURE.md](ARCHITECTURE.md).

---

**Next:** [SETUP.md](SETUP.md).
