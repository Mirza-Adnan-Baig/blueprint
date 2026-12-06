# Storage: what uses the disk, warnings, cleaning up

The Mac has a 2 TB disk. The AI models take about 60 GB; everything else
grows slowly with use (chats are tiny, uploaded files are the bulk). At
about 10 colleagues it will take years to fill up, but this file shows
how to keep an eye on it.

---

## 1. See what uses the space

```bash
cd ~/blueprint && uv run python scripts/storage_report.py
```
Example:
```
Disk: 412.3 GB used of 1.8 TB (22%), 1.4 TB free
Warning level: 80%

  Open WebUI: uploaded files                3.1 GB
  Open WebUI: database (chats, users)      48.2 MB
  Open WebUI: cache                        12.0 MB
  Pipeline: document copies                 2.9 GB
  Pipeline: document databases            310.4 MB
  Pipeline: download files                  4.1 MB
  Logs                                      6.3 MB
  AI models (Ollama)                       58.7 GB
  Docling models                          512.0 MB
  Other model files (Hugging Face cache)  1.1 GB

Accounts: 11   Chats: 534   Uploaded files: 812
Oldest chat last used: 2026-03-02
```
The report is also saved to `logs/storage_report.txt`. It only reads,
it never changes anything.

| Line | What it is | Can it be deleted? |
|---|---|---|
| Open WebUI: uploaded files | Every file attached in a chat | Yes, with old chats (section 4) |
| Open WebUI: database | Users, chats, settings | Only through cleanup (section 4) |
| Pipeline: document copies / databases | The pipeline's own copy of each document, ready for questions | Yes, a chat then asks for the file again |
| Pipeline: download files | Excel/CSV made for users | Deleted automatically after 72 hours |
| AI models | Qwen4, Qwen3.8 | Only models you don't use (`ollama rm`) |

---

## 2. Automatic weekly check

Every **Monday at 9:00** a background job runs the report. If the disk
is fuller than **80 %** (`DISK_WARN_PERCENT` in `.env`):
- a **notification** pops up on the Mac,
- a line is written to `logs/storage.log`,
- an **email** goes out, if set up (section 3).

Below 80 % it only writes "ok" to `logs/storage.log`. Look at that file
any time:
```bash
tail ~/blueprint/logs/storage.log
```

---

## 3. Warning emails (optional)

The Mac sends the warning through your company's mail server. Ask IT for
an SMTP server, port and an account that may send mail. Then fill in
`.env`:
```
ALERT_EMAIL_TO=you@company.com
SMTP_HOST=smtp.company.com
SMTP_PORT=587
SMTP_USER=docassistant@company.com
SMTP_PASSWORD=<password>
SMTP_FROM=docassistant@company.com
SMTP_STARTTLS=true
```
Test it:
```bash
cd ~/blueprint && uv run python scripts/storage_report.py --test-email
```
"Test email sent." means it works. Otherwise the error says why (wrong
password, port blocked, ...). Common ports: 587 with STARTTLS (the
default), 25 without (`SMTP_STARTTLS=false`). The `.env` file stays on
the Mac and is never uploaded to GitHub.

---

## 4. Cleaning up old chats and documents

`scripts/cleanup_old.py` deletes what hasn't been used for a number of
days. **Always look first:**
```bash
cd ~/blueprint && uv run python scripts/cleanup_old.py --days 180
```
It only shows what would go:
```
Older than 180 days (before 2026-06-09):
  chats (not pinned):        212
  uploaded files in no chat: 340
  pipeline documents:        298

Nothing was deleted. Add --apply to delete these.
```
If that looks right:
```bash
uv run python scripts/cleanup_old.py --days 180 --apply
```
It asks once more (type `yes`), then:
1. stops Open WebUI for a few seconds (users see a short interruption),
2. makes a **backup copy** of Open WebUI's database in
   `~/open-webui-data/backups` (the newest 3 are kept),
3. deletes the old chats, their files and the pipeline's old documents,
4. starts Open WebUI again.

What counts as old:
- **Chats** last used more than `--days` days ago. **Pinned chats are
  always kept**, so tell colleagues to pin what they want to keep.
- **Uploaded files** older than that which no remaining chat uses.
- **Pipeline documents** read more than `--days` days ago. A chat that
  still needs one asks the user to attach the file again.

Users, accounts, settings and the function are never touched.

Only the pipeline's documents, chats untouched:
```bash
uv run python scripts/cleanup_old.py --days 90 --keep-chats --apply
```

**Undo:** only by restoring the backup. Stop Open WebUI, copy the backup
back, start it:
```bash
launchctl bootout gui/$(id -u)/com.docintel.openwebui
cp ~/open-webui-data/backups/<newest backup>.db ~/open-webui-data/webui.db
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.docintel.openwebui.plist
```
Uploaded files deleted from disk can't be restored that way.

---

## 5. Automatic deletion (instead of cleaning up by hand)

By default the pipeline keeps documents forever (`GC_MAX_AGE_HOURS=0`),
which is right while you're testing. Later you can let it delete its
copies automatically, for example after 30 days:
```
GC_MAX_AGE_HOURS=720
```
(then run the setup script). An hourly job does it. This only affects the
pipeline's copies; chats and Open WebUI's files are still cleaned with
`cleanup_old.py`.

---

## 6. Logs

Logs can't fill the disk. The pipeline's own log (`logs/pipeline.log`)
rotates at 10 MB and keeps 5 old files. The other logs (Ollama, Open
WebUI, the services) are cut down to their last 2 MB by the hourly
cleanup once they pass 20 MB. To see their sizes:
```bash
ls -lh ~/blueprint/logs ~/open-webui-data/openwebui.log
```

---

**Next:** [UPDATES.md](UPDATES.md) before updating anything, or
[TROUBLESHOOTING.md](TROUBLESHOOTING.md) if something misbehaves.
