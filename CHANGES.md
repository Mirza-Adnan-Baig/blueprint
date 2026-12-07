# Changes

What changed in each version, newest first. Older entries mention files
that were renamed since: ACCESS.md is now WEBUI.md, and the old
two-model setup (qwen2.5) was replaced in 0.4.0.

---

## 0.4.1 (December 2026): messy spreadsheets

Found with a real hand-kept inventory sheet, fixed for any file.

- **A file can no longer fail because of one cell.** A 20-digit serial
  number in a quantity column made the whole Excel file "damaged". Now
  every tidying step works per column and may fail alone; a table that
  can't be tidied is kept as text; one bad sheet doesn't cost the others.
- **No value is lost.** Numbers longer than 15 digits stay text. Cells in
  a number column that aren't numbers move to `<column>_text` in the same
  row instead of being dropped. Yes/no columns stay yes/no.
- **The model sees how messy a table is**: a one-line profile per column
  (numbers, text, mixed, range, common values, dates typed as text,
  outliers with the condition to leave them out of sums), duplicate rows,
  and formula columns without a heading.
- **Notes at upload**, once and in the user's language, when something
  would make an answer wrong ("1 value with 20 digits in row 256 doesn't
  fit the column"). Clean files get none.
- **"What's in this file?" and summaries of spreadsheets** now see the
  table (columns, profiles, first ten rows), not only the title lines.
- **An unreadable file is reported once per chat**, not under every answer.

Checked with: 104 offline tests (33 new, with made-up messy sheets) and the
real inventory sheet that showed the problem.

---

## 0.4.0 (December 2026): new models, new document reader, new docs

**Models**
- Qwen4 (`qwen4:35b-a3b-nvfp4`, MLX) as the main model and Qwen3.8
  (`qwen3.8:27b`) as the second choice. One model does everything:
  routing, calculations, text answers, chat. The old qwen2.5 coder and
  vision models are removed by the setup script.
- Both models appear in Open WebUI's model list ("Dokumente (Qwen4)",
  "Dokumente (Qwen3.8)"), so each chat can pick one.
- A **Thinking** switch in the function's settings (off, low, high).
- Context window 128K; the model stays loaded (`KEEP_ALIVE=-1`).

**Reading documents**
- **Docling** replaces pdfplumber and the vision model: PDFs, scans,
  photos, Word and PowerPoint, with Apple's built-in OCR on the Mac.
  Page numbers are kept everywhere.
- Tables without ruling lines (typical invoices) are rebuilt from aligned
  text when Docling finds no table on a page.
- Excel and CSV: every sheet and **several tables per sheet**, with
  headings; totals rows are flagged so they're never counted twice;
  article numbers and postcodes stay text.
- Clear messages for password-protected, old-format, empty, too big or
  damaged files, in the user's language.

**Answers**
- The answer language is decided **in code** from each question, and a
  final check rewrites the reply if the model switched language anyway.
- English answers quote German document terms exactly, with the English
  meaning in brackets (from a glossary made once per document).
- **Several documents per chat:** newest by default, a named file when
  the question names one, comparisons across documents, a clarifying
  question when it's unclear, a request to re-upload when a document is
  gone. Every answer says which document it used.
- Text questions get page citations. Normal chat works without a
  document.
- **Downloads:** "give me the table as Excel/CSV" returns a cleaned file
  as a link in the chat.
- Prompts rewritten from scratch (`src/prompts.py`).

**Open WebUI**
- Pinned to **0.13.5** and locked down with fixed settings
  (`ENABLE_PERSISTENT_CONFIG=false`): no OpenAI, no direct model access,
  no sign ups, offline mode, no web search, sharing, code execution and
  so on. Normal users get limited rights.
- Custom logo from `~/blueprint-branding/logo.png`, re-applied after
  every update.
- Example questions under the message box.
- Fixed: chat titles showed Open WebUI's internal task text.
- Fixed: without a chat id (temporary chats, API) uploaded documents
  weren't found.

**Mac and operations**
- The setup script sets the GPU memory limit to 56 GB, stops sleep and
  turns on restart after a power cut (asks for the password once).
- New scripts: `check_system.sh` (health check after updates),
  `model_check.py` (compare models), `storage_report.py` (disk report,
  weekly warning by notification and optional email), `cleanup_old.py`
  (delete old chats and documents, dry run first, with database backup),
  `apply_branding.py`.
- Documents are kept until you delete them (`GC_MAX_AGE_HOURS=0`) during
  the testing phase.
- Logs can no longer fill the disk (rotation and trimming).
- New samples: an invoice PDF and a contract PDF with known answers.

**Docs**
- Split into README (start here), SETUP, WEBUI (replaces ACCESS),
  USER_GUIDE, SETTINGS, UPDATES, STORAGE, TROUBLESHOOTING, ARCHITECTURE
  (with a diagram) and this file.

**Checked with:** 71 offline tests, and an end-to-end run against a real
Open WebUI 0.13.5 with the setup script's exact settings.

---

## 0.3: first full review

A full review of the repository, done before anything is installed on the
Mac Studio. Every file was read, the suspected problems were reproduced by
running the real code, and the Open WebUI behaviour was checked against
Open WebUI's own source code (version 0.11). This file lists what was
wrong, what it would have caused, and what was changed.

**Short version:** 15 problems were found. Four of them would have
stopped the system from working or produced wrong numbers the first day.
All 15 are fixed, 3 more problems found while testing the fixes are fixed
too, and the whole chain was tested end to end through a real Open WebUI.

---

### Critical: would have stopped it working, or given wrong numbers

#### 1. Open WebUI never passed the uploaded file to the Pipe
**Where:** `openwebui/pipe_function.py`

**What was wrong:** the Pipe looked for the attached file and the chat id
inside `body`. Open WebUI removes both from `body` before it calls a Pipe
and hands them over separately (as `__files__` and `__chat_id__`).

**What would have happened:** every question, from every user, would
have been answered with "Please upload a document first". Had that been
worked around, all chats of all users would have shared one document
slot, so one person could have received answers about another person's
file.

**Fix:** the Pipe now reads `__files__` and `__chat_id__`, and reads the
file name from the place Open WebUI really puts it.

#### 2. The Pipe froze Open WebUI for every user while it worked
**Where:** `openwebui/pipe_function.py`

**What was wrong:** the Pipe was a "sync generator". Open WebUI runs that
kind of function directly on its main loop, so while one document was
being read (minutes, for a scan), Open WebUI could not answer anyone
else. The "heartbeat" meant to keep the connection alive never actually
sent anything.

**Fix:** the Pipe now does its waiting in a background thread and returns
the finished answer at the end. A status line above the answer shows what
is happening and for how long. In the live test, Open WebUI answered other
requests in 0.01 seconds while a question was being processed.

#### 3. German numbers with a thousands dot were read as decimals
**Where:** `src/german.py`

**What was wrong:** in a column like `1.234 / 2.500 / 750`, nothing tells
the program for certain whether the dot is a thousands separator or a
decimal point. In that case it gave up, and pandas then read "1.234" as
one point two three four.

**What would have happened:** the column added up to **753.734 instead of
4.484**. Any whole-number quantity over 1.000 ("1.234 Stück") would have
given a wrong total, with no error.

**Fix:** the column's format is decided from the values that can only be
read one way (a decimal comma, a second thousands dot, and so on). If a
whole column is ambiguous, it is read the German way, because these are
German documents (changeable with `NUMBER_FORMAT_DEFAULT` in `.env`).
Currency signs, "EUR", "%" and "Stk." are removed first. A small
programming mistake in the old check (`&` used where "and" was meant) is
gone with it.

#### 4. Tables running over several PDF pages were split, and lost rows
**Where:** `src/smart_router.py`

**What was wrong:** each page's table was stored as a separate table, and
the first line of every table was taken as its header. On page 2 and
later, that first line is a real data row.

**What would have happened:** a 40-page inventory became 40 separate
tables, each continuation page lost one row, and the column names didn't
match between pages. A total over the document would have been wrong
without any warning, which is exactly what this project exists to
prevent. Also, the last page of a long table (only a few rows, so very
little text) was treated as a scan and sent to the vision model, which
took its rows out of the table.

**Fix:** tables that continue on the next page are joined back into one.
A header repeated on each page is removed, and a continuation's first row
is kept as data. Every row records its page in a `source_page` column. A
page that contains a table is never sent to the vision model.

---

### High: whole groups of real files would have failed

#### 5. CSV files saved by German Excel failed to load
**Where:** `src/smart_router.py`

**What was wrong:** CSV files were read as UTF-8 only. Excel on Windows
saves "CSV" in a different character set (Windows-1252), so the first
"ö" or "ü" stopped the whole file.

**Fix:** UTF-8 is tried first, then Windows-1252, then Latin-1. The
separator (semicolon, comma, tab) is taken from the header line.

#### 6. A PDF table with two empty header cells crashed the whole upload
**Where:** `src/smart_router.py`

**What was wrong:** merged header cells produce several empty column
names. Duplicate column names made the code fail with an error, and the
entire document was rejected.

**Fix:** empty headers become `column_1`, `column_2`, ...; repeated names
become `Menge_2`, `Menge_3`, ...

#### 7. Tables in scanned documents could not be added up
**Where:** `src/smart_router.py`

**What was wrong:** the vision model returns a scanned table as a markdown
table, but it was only stored as plain text. The calculating model cannot
add up or count text reliably.

**Fix:** markdown tables from the vision model are turned into real tables
(and joined across pages like the others). The full transcription is
still kept as text as well.

#### 8. The Pipe gave up long before the service had finished
**Where:** `openwebui/pipe_function.py`

**What was wrong:** the Pipe waited 2 minutes for a document and 3 minutes
for an answer. A scan can take minutes per page, and one answer can
involve three model calls.

**What would have happened:** a 10-page scan would always have ended in a
timeout while the service kept working in the background. Uploading
again would have repeated the same failure.

**Fix:** the Pipe now waits up to 1 hour for a document and 30 minutes for
an answer (both adjustable in its settings), and shows progress while it
waits.

---

### Medium

#### 9. Some results reached the answer model incomplete
**Where:** `src/execution_sandbox.py`, `src/pipeline_api.py`

**What was wrong:** a pandas "Series" (what a "total per article" query
returns) was turned into shortened display text with "..." in it. Very
long results had no limit and could overflow what the model can read.

**Fix:** Series and tables become proper lists of rows with their labels.
Results over 200 rows are cut, and say so together with the full row
count, so the answer can mention that only part is shown.

#### 10. The 8 GB memory limit applied to each question, not in total
**Where:** `src/execution_sandbox.py`

**What was wrong:** four people asking at the same time could have used
4 × 8 GB = 32 GB on top of the model, pushing the Mac into swap (which
looks like a frozen machine).

**Fix:** only one calculation runs at a time (`SANDBOX_MAX_CONCURRENT`),
others wait their turn. Also, only one document is read at a time, so two
scans can't force Ollama to swap models back and forth for every page.

#### 11. Some file reading and writing got past the sandbox
**Where:** `src/execution_sandbox.py`

**What was wrong:** numpy's file functions (`np.save`, `np.loadtxt`, ...)
and several pandas file functions were not blocked.

**Fix:** all `read_...` calls and file-writing `to_...` calls are
refused, as are numpy's file functions. Harmless conversions like
`to_dict` still work.

#### 12. The setup script carried on when the Ollama desktop app was running
**Where:** `scripts/setup_mac.sh`

**What was wrong:** the desktop app holds Ollama's port. The script only
printed a warning and continued. Its check then got its answer from the
desktop app, so it reported success while the memory settings
(`OLLAMA_MAX_LOADED_MODELS=1` and others) were never applied.

**Fix:** the script quits the desktop app, checks the port is free, and
stops with a clear message if something else holds it. After starting
Ollama, it checks that the program answering is really the new one.

#### 13. Every follow-up question would have read the document again
**Where:** `openwebui/pipe_function.py`, `src/pipeline_api.py`

**What was wrong:** Open WebUI sends the chat's files along with later
messages too, and the Pipe read them again every time (minutes for a
scan). Which document a chat was about was only kept in memory and lost
on every restart.

**Fix:** the service keeps a small record (`registry.json`) of which Open
WebUI file became which document and which document each chat is about.
A file is read once; follow-up questions, even without the file attached
and even after a restart, go straight to the right document.

---

### Low

#### 14. The memory limit could be fooled by macOS memory compression
**Where:** `src/execution_sandbox.py`

**What was wrong:** when memory gets tight, macOS compresses a program's
memory, and compressed memory isn't counted in the figure the watchdog
used. A runaway calculation could have grown well past 8 GB unnoticed.

**Fix:** on macOS, the watchdog reads the "physical footprint" (the
figure Activity Monitor shows), which includes compressed memory. It
checks that reading against the old figure first and falls back to the
old figure if they disagree, so a wrong reading can never kill normal
calculations. *This part can only be tested on the Mac itself; see the
last section.*

#### 15. A reply without a code block was not retried
**Where:** `src/pipeline_api.py`

**What was wrong:** if the model answered in words instead of code, the
question failed at once; the retry only covered code that crashed.

**Fix:** a missing code block is retried too, with a note to the model
about what was missing.

---

### Found while testing the fixes

#### 16. pandas turned Excel text cells into numbers the wrong way
Excel cells that hold "1.234" **as text** were silently turned into the
number 1.234 by pandas before the German handling could see them. Excel
files are now read keeping every cell's own type, so real numbers stay
exact, dates stay dates, and text goes through the German handling.

#### 17. Open WebUI's background jobs ran full calculations
Open WebUI sends its own background jobs (making a chat title, search
queries, tag suggestions) to the model used in the chat, which is this
Pipe. Each one ran a full calculation. They now get an instant empty
reply.

#### 18. With "File Context" on, the question arrived wrapped in Open WebUI's template
Open WebUI 0.11 puts its own search instructions and file excerpts in
front of the user's question. The Pipe passed all of that on as "the
question", and the answers came back with citation marks like "[1]". The
Pipe now takes only the text after Open WebUI's template. SETUP.md also
explains how to switch File Context off for this model.

---

### Other improvements made along the way

- The setup script now also installs and starts the pipeline service and
  the hourly cleanup as background services, and runs the tests, so there
  are fewer manual steps.
- The service loads the code model before it accepts requests and writes
  the exact calculation and result of every question to
  `logs/pipeline.log`, so a wrong answer can be traced.
- A failed upload no longer leaves files behind.
- A sample file (`samples/lager_beispiel.csv`) with four known answers,
  for the first test after setup (SETUP.md 6.4).
- SETUP.md was rewritten for someone without Terminal experience: how to
  use Terminal, every step with what to expect, making the function
  visible to non-admin staff (it's admin-only by default), a
  troubleshooting table and a final checklist.

---

### How this was checked

- **Automatic tests:** 49, all passing. Problems 1, 3 to 11, 13, 15, 16,
  17 and 18 each have a test that fails on the old code and passes on
  the new. Problem 2 (Open WebUI freezing) was checked in the live test
  below. Problem 12 (setup script) and the actual memory reading of
  problem 14 can only be checked on the Mac.
- **Live end-to-end test** through a real Open WebUI 0.11, a fresh test
  copy on a development PC, with the small `qwen2.5:7b` model standing in
  for the big one: a German Excel-style CSV (Windows-1252, semicolons,
  thousands dots) uploaded through Open WebUI, with the file entry built
  exactly like Open WebUI's own web page builds it. Results:
  - total quantity: **4484** (the old code gave 753.734)
  - largest item: correct
  - follow-up question with no file attached: correct
  - the same file sent again: not read a second time
  - Open WebUI stayed responsive during every question

### Still to check on the Mac Studio

These depend on the real hardware or the real big models and can't be
tested on a different PC:

1. The four sample questions in SETUP.md section 6.4 give the expected
   answers with `qwen2.5-coder:32b`.
2. After a scanned PDF, `ollama ps` shows only `qwen2.5-coder:32b`
   (SETUP.md section 7).
3. `logs/pipeline.log` does **not** contain "watchdog uses RSS" after
   the first question. If it does, the macOS memory reading (fix 14) fell
   back to the older method: still safe, just less strict.
4. A real multi-page inventory PDF from the office: the answer's total
   matches a total worked out by hand.
5. A photo of a table (JPG or PNG) gets an answer (second review, fix B).

---

## 0.3.1: second review

A second full review, looking especially at SETUP.md from the point of
view of someone setting up the real Mac. Two of the problems were found
by testing against Open WebUI itself, not by reading the code.

#### A. Scanned PDFs were rejected by Open WebUI before the pipeline saw them
**What was wrong:** with its default settings, Open WebUI indexes every
uploaded file for its own search. A scanned PDF has no text, so Open
WebUI marks the upload as failed ("The content provided is empty").
Tested: an image-only PDF failed with default settings and went through
with **Bypass Embedding and Retrieval** switched on.

**Fix:** SETUP.md section 5 now has a required step to switch that
setting on (it also makes uploads faster), plus a troubleshooting entry.

#### B. Photos and image scans never reached the pipeline
**What was wrong:** Open WebUI doesn't pass a JPG or PNG to a Pipe as a
file. It embeds the picture in the message itself. The Pipe only looked
at files, so pictures were silently ignored.

**Fix:** the Pipe also takes pictures from the message. Every attachment
is now recognised by a fingerprint of its content, so a picture that
Open WebUI lists twice, or a file attached again, is read only once.
Pictures in WebP, GIF, TIFF or BMP are converted to PNG for the vision
model. SETUP.md tells you to leave the model's **Vision** capability on,
and section 7 adds a photo test.

#### C. The "switch off OpenAI" setting didn't work on an existing Open WebUI
**What was wrong:** Open WebUI saves its connection settings in its own
database on first start and ignores the environment variables after
that. The Open WebUI already on the Mac would have kept its OpenAI
connection and its old Ollama address, even after SETUP's step to
re-create it with new settings.

**Fix:** SETUP.md section 5 now sets the connections by hand in the
Admin Panel, for every kind of installation, with a check that Ollama
answers.

#### D. A logo on a cover page loaded the vision model
**What was wrong:** any short page with any image counted as a scan. A
normal PDF whose cover page has a logo and a title loaded the 21 GB
vision model for nothing, which takes about a minute.

**Fix:** a page counts as a scan only if images cover at least 30% of
it.

#### Also improved in SETUP.md
- Which part of section 5 applies to which kind of installation, and
  that "Settings inside Open WebUI" is always needed.
- How big the Open WebUI download is (option A).
- Troubleshooting entries for the Ollama connection, a chat that isn't
  using Document Intelligence, and photos refused by the model.
- Final checklist: Open WebUI settings and the photo test.

**Checked with:** 52 automatic tests, all passing (new ones for B and D),
and the scanned-PDF upload test against Open WebUI 0.11 described in A.

---

## 0.3.2: update for a fully reset Mac

The Mac Studio was reset and has nothing installed, so SETUP.md no
longer has to inspect and keep an existing Open WebUI or Ollama.

- **The setup script now installs Open WebUI too** (natively, with uv;
  no Docker anywhere), as a background service with the right settings
  from its very first start, including Bypass Embedding and Retrieval.
  It prints the address for office computers at the end.
- **Bug fixed in the Open WebUI service file:** native Open WebUI writes
  its secret key file into the folder it starts in. A background service
  starts in `/`, which is read-only, so the old SETUP instructions would
  have made Open WebUI crash on every start. The service now starts in
  `~/open-webui-data`.
- **SETUP.md rewritten for an empty Mac:** the Docker and "what's already
  there" sections are gone. The order is now: check the Mac, developer
  tools, Homebrew, the setup script, create the admin account, connect
  the Pipe, test. macOS updates and the firewall prompt are covered.
- **Admin chat access** can be switched off with one line in `.env`
  (`OPENWEBUI_ADMIN_CHAT_ACCESS=false`) and running the script again,
  instead of editing service files by hand (ACCESS.md section 7).


---

**Next:** back to [README.md](README.md), the map of all documents.
