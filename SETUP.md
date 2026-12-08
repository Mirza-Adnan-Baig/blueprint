# Setup guide

This guide takes a **freshly reset Mac Studio** to a working document
assistant that colleagues use from their own computers. It assumes no
Terminal or macOS admin experience. Go from top to bottom and don't skip
steps. Each step says when another file has more detail.

**What you end up with**
- Ollama running two AI models on the Mac: **Qwen4** (main) and
  **Qwen3.8** (second choice)
- the pipeline service from this project, which reads documents and
  calculates answers
- Open WebUI, the web page where people attach a document and ask
  questions, locked down so nothing leaves the Mac
- everything starting again by itself after a restart or power cut

**Time:** 1 to 3 hours, mostly waiting for downloads (about 60 GB).

**You need:** the Mac's admin password, an internet connection, and this
guide open on a second screen or another computer.

| What gets installed | What for | Installed by |
|---|---|---|
| Xcode Command Line Tools (includes **git**) | Downloads this project | You, step 2 |
| **Homebrew** | Installs Ollama | You, step 3 |
| Your **logo** (optional) | Shown in Open WebUI | You, step 5 |
| **Ollama** and the two **models** | The AI itself | Setup script |
| **uv**, **Python 3.12**, Python packages (Docling, pandas, DuckDB, FastAPI, ...) | The project's code | Setup script |
| Docling's reading models | Reading PDFs, scans, Word, PowerPoint | Setup script |
| **Open WebUI 0.13.5** | The web page | Setup script |

You don't need Docker, a GitHub account, a cloud service or an API key.

---

## 0. Before you start: how to use Terminal

Terminal is the app where you type commands. Everything in a grey box
below is a command.

1. **Open Terminal:** press `Cmd + Space`, type `Terminal`, press Enter.
   The line ending in `%` is the *prompt*: Terminal is waiting for you.
2. **Copy a command:** on GitHub, hover over a grey box and click the copy
   icon in its top right corner.
3. **Run it:** click into Terminal, press `Cmd + V`, then Enter.
4. **Wait for the prompt.** A command is finished when the `%` line comes
   back. Don't type anything new before that.
5. **Passwords are invisible.** Nothing appears while you type a password,
   not even dots. Type it and press Enter.
6. **Stop a stuck command** with `Control + C`.
7. **`<angle brackets>`** are placeholders. Replace them, brackets
   included, with the real value.
8. **Closed Terminal by mistake?** Open it again and run `cd ~/blueprint`
   to get back into the project folder.

Coloured text and the word "warning" are usually fine. The setup script
prints `STOPPED:` when something is really wrong, and says what.

**What the internet is used for:** only downloading software and models.
Documents, questions and answers never leave the Mac.

---

## 1. Check the Mac (changes nothing)

```bash
sw_vers
uname -m
sysctl -n hw.memsize | awk '{print $1/1024/1024/1024 " GB RAM"}'
df -h /
```
Expect a macOS version, `arm64` (Apple Silicon), `64 GB RAM`, and in the
`Avail` column of the last line at least **150 GB free**.

Then:
- **System Settings → Users & Groups:** your account must say **Admin**.
  If not, whoever manages the Mac has to change that first.
- **System Settings → General → Software Update:** install everything
  offered and restart if asked.
- Optional: **System Settings → General → About → Name**, for example
  `Mac Studio KI`, so it's easy to recognise in the network.

---

## 2. Xcode Command Line Tools (installs git)

```bash
xcode-select --install
```
A window appears: click **Install**, then **Agree**, and wait until it
says the software was installed. If Terminal says the tools are already
installed, that's fine.

Check:
```bash
git --version
```
It prints something like `git version 2.39.5`.

---

## 3. Homebrew

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```
It asks for your Mac password, then says `Press RETURN to continue`
(press Enter). At the end it prints **Next steps** with two or three
commands. Run exactly those. On an Apple Silicon Mac they are usually:
```bash
echo 'eval "$(/opt/homebrew/bin/brew shellenv)"' >> ~/.zprofile
eval "$(/opt/homebrew/bin/brew shellenv)"
```
**Close Terminal and open a new window**, then check:
```bash
brew --version
```

---

## 4. Download the project

```bash
cd ~
git clone https://github.com/Mirza-Adnan-Baig/blueprint.git
cd blueprint
```
This creates the folder `~/blueprint`. The project is public, so no
login is needed.

---

## 5. Your logo (optional, do it now to save a step later)

Open WebUI can show your own logo instead of its own: in the browser tab,
on the login page and in the sidebar. Do this **before** step 6, and the
setup script puts it in place for you, now and after every update.

1. Get your logo as a **PNG file**: square, at least 512 x 512 pixels, a
   transparent background looks best.
2. Make the folder and copy the logo into it with the exact name
   `logo.png`:
   ```bash
   mkdir -p ~/blueprint-branding
   open ~/blueprint-branding
   ```
   A Finder window opens. Drag your PNG into it and rename it to
   `logo.png`.

No logo yet? Skip this step. Open WebUI keeps its own logo, and you can
add yours any time later (WEBUI.md, "Logo and name"). That folder is
outside the project, so the logo never ends up on GitHub.

The name shown in the browser tab is set in `.env` (`WEBUI_NAME`, default
"Document Assistant"). The `.env` file is created in the next step;
WEBUI.md explains how to change the name later.

---

## 6. Run the setup script

```bash
cd ~/blueprint
bash scripts/setup_mac.sh
```
Leave Terminal open while it runs. The model download is the slow part
(30 minutes to a few hours).

| Step | What it does |
|---|---|
| 1 | Checks this is an Apple Silicon Mac with enough memory. |
| 2 | Creates the settings file `.env` (SETTINGS.md explains every line). |
| 3 | Looks for old Ollama or Open WebUI containers in Docker (normally none). |
| 4 | **Asks for your Mac password once.** It lets the models use up to 56 GB of memory as GPU memory, stops the Mac from sleeping and makes it start again after a power cut. |
| 5 to 8 | Checks Homebrew, installs Ollama and starts it as a background service, tuned for this Mac. |
| 9 | Downloads Qwen4 (about 36 GB) and Qwen3.8 (about 20 GB), and removes old models from earlier versions. |
| 10 | Installs uv, Python 3.12 and the project's packages into `~/blueprint/.venv`. |
| 11 | Reads a sample invoice once, which downloads the document reader's models. |
| 12 | Runs the automatic tests. All must pass. |
| 13 | Starts the pipeline service, the hourly cleanup and the weekly storage check. |
| 14 to 15 | Installs Open WebUI 0.13.5 and puts your logo in place (if there is one). |
| 16 | Starts Open WebUI with the security settings from WEBUI.md. |

At the end it prints `All done` and two addresses: `http://localhost:3000`
for this Mac and `http://192.168.x.x:3000` for office computers. **Write
the second one down.** If it prints `STOPPED:`, read the line after it
and look in TROUBLESHOOTING.md.

**macOS messages while it runs**
- **"Background Items Added"** (ollama, uvicorn, python, open-webui,
  bash): expected. **Don't switch them off.**
- **"Do you want the application python to accept incoming network
  connections?"**: click **Allow**, or office computers can't connect.

The script is safe to run again at any time. It skips what's done,
applies changed settings from `.env` and restarts the services.

---

## 7. Create the admin account

1. Open **Safari** on the Mac and go to `http://localhost:3000`.
2. Click **Get started** and create the first account (name, email,
   password). The email is only a login name; nothing is ever emailed.
3. **The first account is the admin.** Use a strong password and keep it
   somewhere safe. Nobody else can sign up on their own; you create every
   other account (WEBUI.md).
4. A **"What's New"** window appears on the first login. Click **Okay,
   Let's Go!**

---

## 8. Check that nothing can leave the Mac

The setup script switched off everything that could send data out or
reach the internet. Check it once with your own eyes:

1. Open `http://localhost:3000/admin/settings` (or: your name, bottom
   left → **Admin Panel** → **Settings**).
2. **Connections:** **OpenAI API** must be **off**, and **Ollama API**
   must be **off** too. (Ollama itself still runs; only Open WebUI's
   direct line to it is off, so people can only use the document
   assistant.)
3. **Web Search** (if the page exists): off.
4. **Authentication** (or **General**): **Enable New Sign Ups** off,
   **Default User Role** pending.

**Important:** these settings are locked. If you change one here, it only
lasts until Open WebUI restarts; then the locked value comes back. This
is on purpose, so a wrong click can't open anything up. The full list
and how to change a locked setting for good are in WEBUI.md, "Security
settings".

---

## 9. Add the document assistant to Open WebUI

1. Open the function's code on the Mac:
   ```bash
   open -e ~/blueprint/openwebui/pipe_function.py
   ```
   It opens in TextEdit. Press `Cmd + A`, then `Cmd + C`. Close TextEdit
   without changing anything.
2. Open `http://localhost:3000/admin/functions/create` (or: Admin Panel
   → **Functions** → **+**).
3. **Name:** `Document Intelligence`. The **ID** under it must become
   **`document_intelligence`** exactly; type it if it doesn't fill in by
   itself. (Open WebUI picks the default model by this ID.)
4. Click into the code area, press `Cmd + A`, Delete, then `Cmd + V`.
5. Click **Save**.
6. In the Functions list, switch **Document Intelligence** on with its
   toggle.

**When you update the function later** (after `git pull`, see
UPDATES.md): open it in the Functions list, select all code, delete it,
paste the new code, Save. Never paste on top of the old code.

### 9.1 The function's settings (Valves)
In the Functions list, click the gear icon next to Document Intelligence:

| Setting | Leave as | What it does |
|---|---|---|
| `API_BASE` | `http://127.0.0.1:8080` | Where the pipeline runs. |
| `WEBUI_BASE` | `http://127.0.0.1:3000` | Where download files (CSV, Excel) are stored for users. |
| `THINKING` | `off` | **The Thinking switch.** `off` is fast. `low` or `high` makes the model think before answering: slower, sometimes better on hard questions. Change it here any time; it applies to the next question. SETTINGS.md, "Thinking". |
| `MAIN_LABEL`, `FALLBACK_LABEL` | as they are | The names in the model list. |
| `SHOW_FALLBACK` | on | Off hides the second model for everyone. |
| the `..._SECONDS` settings | as they are | Waiting times. |

Click **Save**.

### 9.2 Let colleagues see the models
New models are visible only to admins until you change this.

1. Open `http://localhost:3000/admin/settings/models` (or: Admin Panel →
   **Settings** → **Models**). You see **Dokumente (Qwen4)** and
   **Dokumente (Qwen3.8)**, both marked **Private**.
2. Click the pencil next to **Dokumente (Qwen4)**.
3. Click **Access** (top right) → change **Private** to **Public** →
   close the small window.
4. Scroll to **Features** and check: **Vision** on, **File Upload** on,
   **Preload files** **off**. (Vision lets people attach photos and
   scans. Preload files must stay off, or Open WebUI runs its own,
   inaccurate document search.)
5. Click **Save & Update**.
6. Do the same for **Dokumente (Qwen3.8)** if colleagues should be able
   to pick it too. If you leave it Private, only you can use it, which is
   handy for comparing the two models.

---

## 10. First test

Copy the samples to your Desktop:
```bash
cp ~/blueprint/samples/* ~/Desktop/
```
If macOS asks whether Terminal may access the Desktop, click **Allow**.

1. Start a **New Chat**. Next to the message box it says **Dokumente
   (Qwen4)**: that's the model. Click it to switch to Qwen3.8.
2. Click **+** in the message box → **Upload Files** → pick
   `lager_beispiel.csv`.
3. Ask these, one message at a time:

| Question | Expected |
|---|---|
| Wie viele Stück sind insgesamt auf Lager? | 4.885, answer in German |
| How many units are in the Hamburg warehouse? | 2,710, answer in English |
| Welchen Gesamtwert hat der Bestand (Menge mal Einzelpreis)? | 27.582,20 € |
| Give me the Hamburg rows as an Excel file. | A "Download:" link under the answer; clicking it downloads the file |

4. New chat, attach **both** `rechnung_beispiel.pdf` and
   `vertrag_beispiel.pdf`:

| Question | Expected |
|---|---|
| What is the net total of the invoice? | 2,023.20 EUR, from the invoice |
| Wie lang ist die Kündigungsfrist? | drei Monate zum Quartalsende, (S. 3), from the contract |
| What discount do we get if we pay early? | 2 % "Skonto" (cash discount), with the German word kept |

A status line above the answer shows what's happening. The very first
question after a restart can take a minute while the model loads.
Follow-up questions in the same chat don't need the file again. Every
answer says which document it used.

Then let the computer run the same kind of test on both models and
compare them:
```bash
cd ~/blueprint
uv run python scripts/model_check.py
```
It prints a score and the time per answer for each model and says which
did better (SETTINGS.md explains how to swap them). And the full system
check, which you'll also use after every update:
```bash
bash scripts/check_system.sh
```
Every line must say `OK` (a `NOTE` is fine).

---

## 11. Keep it running like a server

The setup script already stopped sleep and turned on restart after a
power cut. One thing it can't do for you:

**Automatic login after a restart.** The services start when your user
logs in. Switch on **System Settings → Users & Groups → Automatically
log in as** → your account. This is greyed out while FileVault is on;
decide together with whoever is responsible for the Mac's security.
Without it, someone has to log in after every restart.

**Test it once:** Apple menu → Restart. Log in, wait five minutes, then:
```bash
cd ~/blueprint && bash scripts/check_system.sh
```

---

## 12. Final checklist

- [ ] `git --version` and `brew --version` print versions (2, 3)
- [ ] The setup script printed `All done` (6)
- [ ] Admin account created (7)
- [ ] OpenAI API off, Ollama API off, sign ups off (8)
- [ ] Document Intelligence added with ID `document_intelligence` and
      switched on (9)
- [ ] Dokumente (Qwen4) is Public, Vision on, Preload files off (9.2)
- [ ] All sample questions answered correctly, in the right language (10)
- [ ] `check_system.sh` shows no FAIL (10)
- [ ] Everything came back after a test restart (11)

---

**Next:** [WEBUI.md](WEBUI.md) to create accounts for colleagues, set up
groups with limited rights and make the address fixed. Then give them
[USER_GUIDE.md](USER_GUIDE.md).
