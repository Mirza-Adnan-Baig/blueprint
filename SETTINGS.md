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

One model answers everything: `MAIN_MODEL` in `.env` (Qwen4). There is no
second model by default (`FALLBACK_MODEL=` empty), which saves its disk
space. The model list in Open WebUI shows one entry, **Dokumente (Qwen4)**.

### Try a second model
1. `ollama pull <model-name>`
2. In `.env`: `FALLBACK_MODEL=<model-name>`, then run the setup script.
3. In Open WebUI, Admin Panel → **Functions** → gear next to Document
   Intelligence: switch `SHOW_FALLBACK` on and set `FALLBACK_LABEL`.
   Save.
4. `scripts/model_check.py` compares both on the sample documents.

Only one model fits in memory at a time, so the first answer after
switching takes a minute while the other model loads. To make the other
one the default, swap the names in `MAIN_MODEL` and `FALLBACK_MODEL` and
the two labels in the Valves.

### Remove the second model
```bash
cd ~/blueprint && sed -i '' 's/^FALLBACK_MODEL=.*/FALLBACK_MODEL=/' .env && ollama rm <model-name> && bash scripts/setup_mac.sh
```
Then switch `SHOW_FALLBACK` off in the Valves, if it was on.

### Model size
Keep the memory budget in mind: the model **plus** its context must stay under
about 50 GB. `ollama ps` shows what a loaded model really uses. Remove a
model you no longer need with `ollama rm <model-name>`.

**Why MLX models:** on Apple Silicon, Ollama runs models in Apple's MLX
format (the tag ends in `-nvfp4`, `-mlx` or similar) noticeably faster
than the older GGUF format. Prefer an MLX version when there is one.

---

## Name and languages

The assistant calls itself by `ASSISTANT_NAME` in `.env`; when that is
empty, by `WEBUI_NAME` (the name on the login page), so both match.

Every question's language is decided in code (`src/language.py`): German
or English by their common words, and German when unsure. A full sentence
(five words or more) in another language, or another script (Arabic,
Cyrillic, ...), gets an answer in that language; short follow-ups keep
the language of the chat. Status lines stay German or English.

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

### Chat memory

The model has no memory of its own. With every question it gets the open
chat again as text (about 4 characters per token):

- `HISTORY_BUDGET_CHARS` (48000, about 12000 tokens): what the answer step
  gets for text and conversation answers.
- `HISTORY_ROUTER_CHARS` (12000, about 3000 tokens): what choosing the
  documents and writing table code get. These steps only need to know
  what the user means, and they run for every table question, so a short
  version keeps answers fast.
- `HISTORY_MESSAGES` (6): the newest messages go along almost whole (up to
  3000 characters each). Older ones are shortened to 1500.
- `COMPACT_AT` (0.75) and `SUMMARY_MAX_CHARS` (6000): once the part of a
  chat that has no summary yet is past 75% of `HISTORY_ROUTER_CHARS`, the
  model writes notes on everything except the newest messages, in the
  background and only while no question is being answered. When the chat
  no longer fits, those notes plus the list of every question asked (with
  times) go along instead of the old messages. The next notes build on
  the last ones, so this works however long a chat gets. The notes are
  stored in `storage/chat_memory` (`MEMORY_DIR`), one small file per chat,
  and are ignored when someone edits an earlier message.
- Without notes (a summary failed, or the chat was edited) the oldest
  answers are left out first, then the oldest questions, and the model
  is told how many messages it cannot see.

Bigger budgets mean a longer word-for-word memory and more waiting before
the first word. `scripts/speed_check.py` measures how fast this Mac reads
and suggests both sizes (`logs/speed_check.txt`).

### Model settings per step

Sampling follows the Qwen4 model card (`src/llm.py`, `SAMPLING`):
temperature 0 for steps checked by code (choosing documents, table code,
notes), 0.3 for answers from documents, 0.7 for conversation, and the
card's thinking values whenever thinking is on. The presence penalty stays
0: the card warns that higher values mix in other languages. An answer that
still contains Chinese, Japanese or Korean characters not found in the
question, chat or document is rewritten once.

- `MAX_TOKENS_ROUTER` (1024), `MAX_TOKENS_CODE` (4096), `MAX_TOKENS_ANSWER`
  (6144): the longest reply per step, so a looping reply stops instead of
  blocking the Mac. `THINKING_EXTRA_TOKENS` (16384) is added when thinking
  is on. A cut reply is logged (`reply cut at num_predict`); raise the
  limit if that shows up for normal questions.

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

Everyone can be logged in and chatting at once. What is limited is how
many **answers are written at the same moment**: `OLLAMA_NUM_PARALLEL`
(default `1`, one at a time). When all of these "slots" are busy, the next
question waits its turn and the status line says "Warte auf die vorherige
Frage eines Kollegen". With a few colleagues that's a few seconds now and
then.

More slots mean less waiting, but they cost two things:
- **Memory.** Every slot reserves its own working memory for a full
  context window (`NUM_CTX`). Too many and the model no longer fits on
  the GPU, or macOS starts swapping to disk; both make everything slow.
- **Speed per answer.** The slots share the same GPU, so each answer is
  written more slowly when several run at once.

Don't guess: **measure it** at a quiet time, for example in the evening
(nobody can use the assistant for the 30 to 60 minutes it runs;
`caffeinate -i` keeps the Mac awake meanwhile):

```bash
cd ~/blueprint && caffeinate -i ~/.local/bin/uv run python scripts/parallel_check.py
```

It tries 1, 2, 3, 4 and 6 slots with a 128K context, then with 64K. For
each it restarts Ollama with that setting, loads the model, notes the
memory and asks that many questions at once. It stops going higher as
soon as a setting doesn't fit or gets too slow. Then it fills every slot
of the best setting with a long document at the same time, the worst
case, to be sure it holds. At the end Ollama is put back exactly as it
was, and the result is saved to `logs/parallel_check.txt`. Nothing
changes in `.env`.

Stopping it early is safe: Control + C, closing the Terminal window or a
lost remote connection also put Ollama back. If the Mac loses power in
the middle, the next run of the script (or of the setup script) does it.

**Reading the table:**

| Column | Meaning | Must be |
|---|---|---|
| memory | what the model takes, including working memory for all slots | |
| GPU | share of the model on the GPU | 100% |
| free | memory macOS still has free | 15% or more |
| answer | seconds per answer when every slot asks at once | |
| slower | compared with one answer alone | less than waiting in line would cost (1.5x for 2 slots, 2x for 3), and never more than 2.5x |
| result | `ok`, or why this setting failed | `ok` |

The last line is the recommendation, for example:
```
Recommendation: 3 question(s) at the same time with a 128K context.
  .env: OLLAMA_NUM_PARALLEL=3  NUM_CTX=131072  TEXT_FULL_BUDGET_CHARS=240000
```
A bigger context is only given up when it buys more slots. To use the
recommendation, put those three values into `.env` (`open -e
~/blueprint/.env`) and run `bash scripts/setup_mac.sh`. Or let the script
do it: add `--apply` and it writes them into `.env` (the old `.env` is
saved next to it as `.env.before-parallel-check-<date>`), then run the
setup script.

**Going back:** set `OLLAMA_NUM_PARALLEL=1`, `NUM_CTX=131072` and
`TEXT_FULL_BUDGET_CHARS=240000` in `.env` (or copy the saved
`.env.before-parallel-check-...` back to `.env`) and run the setup script.

Signs that it's too much in daily use: Activity Monitor → Memory shows
memory pressure in yellow or red, or `ollama ps` shows less than
`100% GPU`. Then go one slot lower.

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
