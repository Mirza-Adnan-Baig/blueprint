# Troubleshooting

Find what you see, do what it says. Start with the system check, which
finds most problems by itself:
```bash
cd ~/blueprint && bash scripts/check_system.sh
```

**Restart commands** used below (run only the one you need):
```bash
launchctl kickstart -k gui/$(id -u)/com.docintel.pipeline
launchctl kickstart -k gui/$(id -u)/com.docintel.ollama
launchctl kickstart -k gui/$(id -u)/com.docintel.openwebui
```
**When in doubt:** `cd ~/blueprint && bash scripts/setup_mac.sh`. It's
safe to repeat and fixes most setup problems.

---

## Where the logs are

| File | What's in it |
|---|---|
| `~/blueprint/logs/pipeline.log` | Every document read and every question: language, model, which documents, the calculation and its result, timing. **Look here first.** |
| `~/blueprint/logs/service.log` | Start-up messages and crashes of the pipeline. |
| `~/blueprint/logs/ollama.log` | Ollama, the model runner. |
| `~/open-webui-data/openwebui.log` | Open WebUI. |
| `~/blueprint/logs/gc.log`, `storage.log` | Hourly cleanup, weekly storage check. |

Open one with `open -e <file>`, or see the end with `tail -50 <file>`.

---

## During setup

| You see | Do this |
|---|---|
| `command not found: brew` | Close Terminal, open a new window. Still missing: repeat SETUP.md step 3. |
| `command not found: uv` | Open a new Terminal window, or run `source $HOME/.local/bin/env`. |
| `STOPPED: ... port 11434` | Another Ollama runs (the Ollama app?). Quit it in the menu bar, remove it from Login Items, run the script again. |
| `STOPPED: ... port 3000` or `8080` | Another program uses the port. The line above shows which. Quit it, run the script again. |
| `STOPPED: could not download qwen4...` | Internet dropped, or the model name in `.env` is wrong. Run the script again; downloads continue where they stopped. |
| `STOPPED: some tests failed` | Don't continue. Copy the Terminal output and report it. |
| `STOPPED: the document reader could not start` | Usually the internet dropped while its models downloaded. Run the script again. |
| It asks for a password and says "Sorry, try again" | That's your Mac login password, typed invisibly. Try again slowly. |
| `STOPPED: the pipeline service did not start` | `tail -50 ~/blueprint/logs/service.log`. Often the model is still loading: wait two minutes, run the script again. |

---

## Nothing loads

| You see | Do this |
|---|---|
| `http://localhost:3000` doesn't open on the Mac | First start can take a few minutes. Then `tail -50 ~/open-webui-data/openwebui.log` and restart Open WebUI. |
| Works on the Mac, not from other computers | WEBUI.md section 5. |
| After a restart nothing runs | Is someone logged in on the Mac? (Automatic login, SETUP.md step 11.) Then System Settings → General → Login Items & Extensions → allow ollama, uvicorn, python, open-webui, bash. Then the setup script. |
| Mac was asleep / unreachable at night | `pmset -g` must show `sleep 0`. If not: run the setup script. |

---

## Messages in the chat

| Message | Meaning and fix |
|---|---|
| "Der Dokumenten-Dienst ist gerade nicht erreichbar" / "The document service is not reachable" | The pipeline isn't running. `curl http://127.0.0.1:8080/health`. No answer: restart the pipeline, then look at `logs/service.log`. |
| "Das KI-Modell ist gerade nicht erreichbar" / "The AI model is not reachable" (**Model not reachable**) | Ollama isn't running or the model is missing. `curl http://127.0.0.1:11434` must say "Ollama is running"; `ollama list` must show the model from `.env`. Restart Ollama, or `ollama pull <model>`. |
| "... sind nicht mehr gespeichert" / "... are no longer stored" | The pipeline's copy was deleted (cleanup or `GC_MAX_AGE_HOURS`). Attach the file again. |
| "Warte auf die vorherige Frage eines Kollegen" / "Waiting for a colleague's question" | Someone else's answer is being written. Normal; it continues by itself. If it hangs for minutes, see "Slow" below. |
| "... ist passwortgeschützt" / "... is password-protected" | Remove the password in the original program, save, attach again. |
| "... in einem alten Format" / "... in an old format" | `.doc`, `.ppt`, `.odt`, Numbers, ... Save as `.docx`, `.xlsx`, `.pptx` or PDF. |
| "... weder Text noch Tabellen" / "couldn't find any text or tables" | Empty file, or a scan that's too blurry. Scan again at 300 dpi, straight. |
| "Hinweis: ... Spalte ... passt nicht zum Rest der Spalte" / "Note: ... doesn't fit the rest of the column" | The file has a value in the wrong column, for example a serial number in a quantity column. Nothing is changed; calculations leave it out and say so. Fix the cell in the original file (the note names the row) and attach it again if you want it counted. |
| "Hinweis: ... Zeilen doppelt" / "rows that appear twice", "Spalte ohne Überschrift" / "column without a heading" | Information about the file. Duplicates are counted normally; ask for distinct items if that's what you need. |
| "... konnte nicht gelesen werden" / "could not be read" | Shown once per chat. `grep -A30 "ingest failed" ~/blueprint/logs/pipeline.log \| tail -40` shows why; the last line names the error. Send that line with the file type when reporting it. |
| "... zu groß" / "too large", "zu viele Seiten" / "too many pages" | Split the file, or raise `MAX_UPLOAD_MB` / `MAX_PDF_PAGES` (SETTINGS.md). |
| "Leider konnte ich das aus den Daten nicht ermitteln" / "I couldn't work this out" | The model couldn't find a calculation. Ask more precisely: name the column or table. Check `logs/pipeline.log` for that question to see what it tried. |
| "Die Download-Datei konnte nicht bereitgestellt werden" / "The download file could not be provided" | The answer is fine, the upload of the file into Open WebUI failed. Check `WEBUI_BASE` in the function's Valves is `http://127.0.0.1:3000`, and `openwebui.log`. |
| "the model does not support images" (Open WebUI) | Turn on **Vision** for the model (SETUP.md 9.2). |
| Upload error "The content provided is empty" | Retrieval isn't bypassed. Run the setup script (it sets `BYPASS_EMBEDDING_AND_RETRIEVAL`). |

---

## Wrong or odd answers

| You see | Do this |
|---|---|
| A number is wrong | Open `logs/pipeline.log`, find the question. Just above the `query` line you see the exact calculation (after `code:`) and its raw result (`result:`). Usually a column was misread, or "Summe" rows were added twice. Note file, question and the right answer, and report it. Try the question with Thinking `low` (SETTINGS.md). |
| Answer in the wrong language | The language is chosen from each question's words. Very short questions ("Summe?") can go either way. Write a full sentence. If it persists, report the question. |
| German words in an English answer | On purpose: document words are quoted exactly, with the English meaning in brackets. |
| Wrong document used | Without a file name it uses the newest document. Name the file in the question. |
| It asks "which document do you mean?" | On purpose, when it can't tell. Answer with the file name. |
| Made-up numbers, no status line "Reading document" | The chat isn't using the document assistant. Check the model name next to the message box. Raw models are hidden (Ollama API off); if one shows up, run the setup script. |
| Table not found in a PDF | `logs/pipeline.log` shows how many tables were found at upload. If 0, the PDF may be a picture of a table with poor quality, or the table has no clear columns. Try exporting the original as Excel. |
| Scan answers are poor | The upload message says how many pages were read with OCR and warns about low quality. Better scan (300 dpi, straight, good light). |

---

## Slow

| You see | Do this |
|---|---|
| First answer of the day takes a minute | Normal if the model was unloaded (after a restart). With `KEEP_ALIVE=-1` it then stays loaded. |
| Every answer takes minutes | `ollama ps`: the model should show **100% GPU**. If it shows CPU, the GPU memory limit is too low: `sysctl iogpu.wired_limit_mb` must be 57344; run the setup script. Is Thinking on (`high`)? Turn it `off`. |
| A big scanned PDF takes long to read | Normal: every page is recognised. Follow-up questions are fast. |
| Mac very slow, memory pressure red (Activity Monitor → Memory) | Something else uses memory, or `OLLAMA_NUM_PARALLEL` is above 1 with a large `NUM_CTX`. Set it back to 1 (SETTINGS.md) and restart Ollama. |

---

## Model switching

| You see | Do this |
|---|---|
| A second model missing in the list | `FALLBACK_MODEL` is empty in `.env`, `SHOW_FALLBACK` is off in the Valves, or its visibility is Private (SETUP.md 9.2). |
| Both models missing for colleagues | Visibility (SETUP.md 9.2). |
| Admin sees no models at all | The function is switched off or its ID isn't `document_intelligence`: Admin Panel → Functions. |
| `check_system.sh`: model missing | `ollama pull <name from .env>`. |

---

## Storage and email

| You see | Do this |
|---|---|
| Notification "disk almost full" | STORAGE.md section 4. |
| `--test-email` fails | The error names the cause. Wrong password, wrong port (587 with STARTTLS, 25 without) or the server doesn't accept mail from this Mac: ask IT. |

---

## Reporting a problem

Collect:
1. what you asked (exact question) and which file,
2. what you expected,
3. the matching lines from `logs/pipeline.log` (search for the question),
4. the output of `bash scripts/check_system.sh`.

---

**Next:** [ARCHITECTURE.md](ARCHITECTURE.md) explains how the parts fit
together.
