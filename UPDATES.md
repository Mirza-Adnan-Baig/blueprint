# Updates: what to update, what can break, how to go back

Rule of thumb: **don't update a working system without a reason** (a
fix you need, a security problem, a better model). When you do, update
one thing at a time, check, and only then the next.

**The check after every update:**
```bash
cd ~/blueprint && bash scripts/check_system.sh
```
Everything `OK` (a `NOTE` is fine) means it works, including a real
question in German and English.

---

## Before any update: backup (2 minutes)

```bash
launchctl bootout gui/$(id -u)/com.docintel.openwebui
mkdir -p ~/backups
cp ~/open-webui-data/webui.db ~/backups/webui-$(date +%Y%m%d).db
cp ~/blueprint/.env ~/backups/env-$(date +%Y%m%d)
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.docintel.openwebui.plist
```
That's users, chats, settings and your `.env`. (Uploaded files stay in
`~/open-webui-data/uploads` and aren't touched by updates.)

---

## 1. This project (after changes on GitHub)

```bash
cd ~/blueprint
git pull
bash scripts/setup_mac.sh
```
Then, **only if `openwebui/pipe_function.py` changed** (`git pull` lists
the changed files): paste it into Open WebUI again (SETUP.md step 9:
select all, delete, paste, Save).

| What can break | Sign | Fix |
|---|---|---|
| Tests fail during setup | `STOPPED: some tests failed` | Go back (below) and report the output. |
| New setting in `.env.example` | Setup prints `NOTE: .env has no X yet` | The default is used. Copy the line into `.env` if you want to change it. |
| Old function code in Open WebUI | Strange errors, missing features | Paste the new `pipe_function.py` (see above). |

**Go back** to the previous version:
```bash
cd ~/blueprint
git log --oneline -5
git checkout <the id of the version before>
bash scripts/setup_mac.sh
```
If `pipe_function.py` changed in the update, paste the old one into Open
WebUI again too (`git checkout` already put the old file on disk; SETUP.md
step 9). If you changed `.env` for the update, put back your copy from
`~/backups`. Back to the newest later: `git checkout main && git pull`,
then the setup script and the newest function again.

---

## 2. Open WebUI (the most likely thing to break)

Open WebUI changes fast; menus move and settings get renamed. This
project is tested with **0.13.5**, pinned in `.env`
(`OPENWEBUI_VERSION`). The setup script installs exactly that version
and never updates Open WebUI on its own.

**To update:**
1. Read the release notes for every version in between:
   <https://github.com/open-webui/open-webui/releases>. Look for
   "breaking", "Functions", "Pipe", "files", "environment variables".
2. Make the backup above (**required**: a new version changes the
   database, and an older version can't always read it again).
3. In `.env`: `OPENWEBUI_VERSION=<new version>`.
4. `bash scripts/setup_mac.sh` (re-installs Open WebUI and puts your logo
   back).
5. `bash scripts/check_system.sh`, then try SETUP.md step 10 by hand in
   the browser (upload, question, download link).

| What can break | Sign | Fix |
|---|---|---|
| A security setting was renamed | `check_system.sh` FAIL on a setting, or a feature shows up that was hidden | Find the new name in the release notes or Open WebUI's docs ("Environment Variable Configuration"), update the `add_env` line in `scripts/setup_mac.sh` step 16. |
| Function interface changed | Error under the answer, nothing reaches the pipeline (`logs/pipeline.log` stays quiet) | Go back to 0.13.5 and report it. |
| File upload changed | "Please attach the file again" every time | Same. |
| Logo files renamed | Old logo shows | Run `.venv/bin/python scripts/apply_branding.py`, check its output; report it. |
| New "What's New" popup, menus moved | Cosmetic | SETUP.md describes 0.13.5's menus; the direct URLs (`/admin/functions` and so on) usually keep working. |

**Go back:**
```bash
launchctl bootout gui/$(id -u)/com.docintel.openwebui
cp ~/backups/webui-<date>.db ~/open-webui-data/webui.db
```
Set `OPENWEBUI_VERSION=0.13.5` in `.env`, then `bash scripts/setup_mac.sh`.
Chats from after the backup are lost; that's why the backup comes first.

---

## 3. Ollama

The setup script upgrades Ollama with Homebrew every time it runs.
Usually that's good (faster, new model support). If an Ollama version
ever causes trouble, freeze it:
```bash
brew pin ollama
```
From then on the setup script leaves it alone. `brew unpin ollama` allows
updates again. Going back to an older Ollama version isn't simple with
Homebrew, which is another reason to update deliberately.

| What can break | Sign | Fix |
|---|---|---|
| Model doesn't load after an upgrade | `check_system.sh`: model missing, or answers fail with "model not available" | `ollama pull <model>` again; check `logs/ollama.log`. |
| Slower answers | `model_check.py` times get worse | Report; try `brew pin` with the previous setup. |

---

## 4. Models

`ollama pull <model>` for a model you already have downloads only what
changed, if anything. New model versions can answer differently. After
any model change:
```bash
cd ~/blueprint && uv run python scripts/model_check.py
```
Compare the score with earlier runs: every run is added to
`logs/model_check_history.txt`.
Switching to a completely different model: SETTINGS.md, "Models".

---

## 5. Python packages

Exact versions are locked in `uv.lock` and only change when this project
is updated (section 1). Nothing to do. Docling (the document reader) is
pinned to the tested version in `pyproject.toml`.

---

## 6. macOS

Install macOS updates as usual (System Settings → General → Software
Update), preferably outside working hours. The Mac restarts and
everything comes back by itself if automatic login is on (SETUP.md step
11). Afterwards run `check_system.sh`.

| What can break | Sign | Fix |
|---|---|---|
| GPU memory limit reset | `check_system.sh` NOTE about the GPU memory limit | Run `bash scripts/setup_mac.sh` (it sets it again). |
| Background services blocked | Services not loaded after the restart | System Settings → General → Login Items & Extensions: allow ollama, uvicorn, python, open-webui, bash. Then the setup script. |
| Big macOS version (for example 26 → 27) | | Wait a few weeks for Ollama and Open WebUI to confirm support. |

---

**Next:** [TROUBLESHOOTING.md](TROUBLESHOOTING.md) if something doesn't
work after an update.
