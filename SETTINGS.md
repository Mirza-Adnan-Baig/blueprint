# Settings

What you can adjust, where, and what it does. Most settings are lines in
the file `.env` in the project folder.

**How to change a setting in `.env`**
```bash
open -e ~/blueprint/.env
```
Change the value after the `=`, save (`Cmd + S`), close TextEdit, then
apply it:
```bash
cd ~/blueprint && bash scripts/setup_mac.sh
```
The setup script is safe to repeat; it only restarts what's needed. (For
settings that only the pipeline reads, restarting the pipeline is
enough: `launchctl kickstart -k gui/$(id -u)/com.docintel.pipeline`.)

`.env.example` has every setting with a short comment. If `.env` is
missing a newer setting, the default is used, and the setup script tells
you which ones.

---

## Models

### Switch for one chat
Next to the message box it says **Dokumente (Qwen4)**. Click it and pick
**Dokumente (Qwen3.8)**. That chat then uses Qwen3.8. Only one model fits
in memory at a time, so the first answer after switching takes a minute
while the other model loads.

### Which one is the default for everyone
New chats start with the **main** model (`MAIN_MODEL` in `.env`). To make
the other one the default:
1. In `.env`, swap the two names:
   ```
   MAIN_MODEL=qwen3.8:27b
   FALLBACK_MODEL=qwen4:35b-a3b-nvfp4
   ```
2. In Open WebUI, Admin Panel → **Functions** → gear next to Document
   Intelligence: swap `MAIN_LABEL` and `FALLBACK_LABEL` too, so the
   names in the list match. Save.
3. Run the setup script.

`scripts/model_check.py` compares both models on the sample documents and
tells you which did better. Run it after any model change.

### Try a different model
```bash
ollama pull <model-name>
```
Put the name after `FALLBACK_MODEL=` in `.env`, change `FALLBACK_LABEL`
in the Valves, run the setup script, then `model_check.py`. Keep the
memory budget in mind: the model **plus** its context must stay under
about 50 GB. `ollama ps` shows what a loaded model really uses. Remove a
model you no longer need with `ollama rm <model-name>`.

**Why MLX models:** on Apple Silicon, Ollama runs models in Apple's MLX
format (the tag ends in `-nvfp4`, `-mlx` or similar) noticeably faster
than the older GGUF format. Prefer an MLX version when there is one.

---

## Thinking

Thinking means the model reasons step by step before it answers. It
helps on tricky questions, but answers take two to five times longer.

**The switch:** Admin Panel → **Functions** → gear next to Document
Intelligence → `THINKING`:

| Value | Effect |
|---|---|
| `off` (default) | Fast. Best for everyday questions. |
| `low` | Some thinking. Try this if answers to harder questions are wrong. |
| `high` | Most careful, slowest. |

Save. It applies from the next question, for everyone. Thinking text is
never shown to users; only the answer is.

`THINKING_DEFAULT` in `.env` is only used when something talks to the
pipeline directly (scripts, tests), not through Open WebUI.

---

## Context window (`NUM_CTX`)

How much text the model can take in at once, in tokens (a token is
about 4 characters). Default **131072** (128K), roughly 500 pages of
plain text.

A bigger window doesn't help here. Tables never go into the prompt (they live in a
database and the model writes a calculation instead), and long texts are
searched first so only the relevant parts are sent. Models also get less
precise when a prompt is very long. 128K is plenty; lowering it to
65536 saves memory and makes answers on very long texts slightly faster.

Related:
- `TEXT_FULL_BUDGET_CHARS` (240000): text documents up to this size go to
  the model whole; longer ones are searched first. Keep it at about
  half of `NUM_CTX` times 4.
- `HISTORY_MESSAGES` (6): how many earlier messages go along with each
  question.

---

## How long documents are kept

| Setting | Default | Meaning |
|---|---|---|
| `GC_MAX_AGE_HOURS` | `0` | The pipeline's copy of each uploaded document. `0` = keep forever (testing phase). `720` = delete after 30 days. A chat whose document was deleted asks for it again. |
| `EXPORT_MAX_AGE_HOURS` | `72` | The pipeline's copy of download files. The user's link in the chat keeps working, because Open WebUI keeps its own copy. |

Chats and Open WebUI's own copy of uploads are separate; STORAGE.md
explains how to clean those up.

---

## Several people at the same time

Two or more people can use it at once. Answers are produced **one after
another**: while one answer is being written, the next question waits
(the status line says so). With about 10 colleagues that's usually a few
seconds of waiting.

`OLLAMA_NUM_PARALLEL` (default `1`) lets the model work on two answers at
the same time. Each extra slot needs memory for its own context: with
`NUM_CTX=131072` two slots may not fit next to Qwen4. To try it, set
`OLLAMA_NUM_PARALLEL=2` **and** `NUM_CTX=65536`, run the setup script,
then watch `ollama ps` and Activity Monitor → Memory while two people
ask at once. If memory pressure turns red, go back to 1.

`SANDBOX_MAX_CONCURRENT` (default `1`) is the number of calculations
running at once. Calculations take a second or two, so 1 is fine.

---

## Uploads and reading

| Setting | Default | Meaning |
|---|---|---|
| `MAX_UPLOAD_MB` | 200 | Biggest file. Also Open WebUI's limit. |
| `MAX_PDF_PAGES` | 1500 | Longest PDF. |
| `OCR_MODE` | auto | Text recognition for scans and photos with Apple's built-in OCR. `off` switches it off (scans then can't be read). |
| `OCR_LANGUAGES` | de-DE,en-US | Languages for text recognition. |
| `NUMBER_FORMAT_DEFAULT` | german | How to read `1.234` when a column gives no clue: `german` = 1234, `us` = 1.234. |

---

## Calculation sandbox

The model writes a small program for every number question. It runs in
a locked box: no internet, no files except the document, limited time
and memory.

| Setting | Default | Meaning |
|---|---|---|
| `SANDBOX_TIMEOUT_SECONDS` | 60 | Longest run of one calculation. |
| `SANDBOX_MEMORY_LIMIT_GB` | 8 | Memory per calculation. |
| `DUCKDB_MEMORY_LIMIT` | 6GB | The database's share of that; keep it lower. |
| `MAX_RESULT_ROWS` | 200 | Rows of a result the model sees. Downloads always contain everything. |

---

## Storage warnings and email

`DISK_WARN_PERCENT`, `ALERT_EMAIL_TO` and the `SMTP_` settings are
explained in STORAGE.md.

---

## Open WebUI

| Setting | Default | Meaning |
|---|---|---|
| `OPENWEBUI_VERSION` | 0.13.5 | The tested version. Read UPDATES.md before changing it. |
| `WEBUI_NAME` | Document Assistant | Name in the browser tab. |
| `OPENWEBUI_ADMIN_CHAT_ACCESS` | true | May admins read users' chats. |
| `OPENWEBUI_DATA_DIR` | ~/open-webui-data | Users, chats, uploads. Don't move it after setup. |

Everything else about Open WebUI's security is in WEBUI.md.

---

## Mac settings (in the setup script)

These are not in `.env`; they are at the top of `scripts/setup_mac.sh`
and in its step 4:

| What | Value | Why |
|---|---|---|
| GPU memory limit (`WIRED_LIMIT_MB`) | 57344 (56 GB) | macOS lets the GPU use only about 48 GB by default. Qwen4 with a big context needs more. 8 GB stay for macOS and the rest. Don't go above 58000. |
| Sleep | never | The Mac is a server. The screen may still turn off. |
| After a power cut | start again | |
| Ollama `KEEP_ALIVE` | -1 (forever) | The model stays loaded, so answers start at once. |
| Ollama `MAX_LOADED_MODELS` | 1 | Two big models don't fit together. |
| Ollama `FLASH_ATTENTION` | on | Less memory for long contexts. |

---

**Next:** [STORAGE.md](STORAGE.md) for disk space and cleaning up, or
[UPDATES.md](UPDATES.md) before updating anything.
