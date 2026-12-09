# Open WebUI: security, accounts, logo, network

Open WebUI is the web page everyone uses. This file covers what the
admin needs after SETUP.md: how it's locked down, how to create accounts
with limited rights, how to change the logo and name, and how colleagues
reach it. Everything here was checked against Open WebUI **0.13.5**, the
version this project installs.

**Contents**
1. Security settings (what's locked, and how the lock works)
2. Accounts
3. Groups and limited rights
4. Logo and name
5. The address colleagues use
6. Privacy: who can see what
7. Tips
8. Reaching it from outside the office (later)

---

## 1. Security settings

The setup script starts Open WebUI with fixed settings. They are in
`scripts/setup_mac.sh`, step 16, and in the service file
`~/Library/LaunchAgents/com.docintel.openwebui.plist`.

### How the lock works
Open WebUI normally saves Admin Panel settings in its database, and from
then on ignores the values the setup script gives it. This project sets
`ENABLE_PERSISTENT_CONFIG=false`, which reverses that: **the setup
script's values win on every start.** You can still change a setting in
the Admin Panel, but only until Open WebUI restarts. A wrong click
can't open anything up for good.

Not affected by the lock (saved normally): users, groups, chats, files,
the Document Intelligence function and its Valves, and the model
settings from SETUP.md 9.2 (visibility, features).

**To change a locked setting for good:** change it in
`scripts/setup_mac.sh` (step 16, the `add_env` lines), then run
`bash scripts/setup_mac.sh`. Two common ones have their own line in
`.env`: `WEBUI_NAME` and `OPENWEBUI_ADMIN_CHAT_ACCESS`.

### What's locked, and why

| Setting | Value | Why |
|---|---|---|
| OpenAI API | off | No connection to OpenAI or any other online AI. |
| Ollama API | off | People can't chat with a bare model, which guesses numbers. Only the document assistant shows up. |
| Offline mode, update check, Hugging Face downloads | offline / off / off | Open WebUI never contacts the internet. |
| Web search, image generation, code interpreter, code execution | off | Nothing is fetched from or run against outside services. |
| Community sharing, API keys, webhooks | off | No way to send chats or data out. |
| Memories, notes, channels, calendar, sub-agents, automations | off | Features this project doesn't use, so less to go wrong. |
| Sign ups | off | Nobody can create their own account. |
| Default role for new accounts | pending | Even if sign ups were opened, a new account can do nothing until you approve it. |
| Login lifetime | 7 days | People log in again once a week. |
| Default model | Dokumente (Qwen4) | A new chat starts with the document assistant. |
| Retrieval and embedding | bypassed | Uploaded files go straight to the pipeline, not into Open WebUI's own search (which would make numbers up, and rejects scans). |
| Background title, tags, follow-ups, autocomplete | titles on (answered instantly by the function), rest off | The model is not asked extra questions in the background. |
| Max upload size | 200 MB (`MAX_UPLOAD_MB` in `.env`) | |

**What normal users may do** (admins can always do everything):

| Allowed | Not allowed |
|---|---|
| Chat, upload files, download answers and files | Change the model's system prompt or parameters |
| Export their own chats | Share chats (with the community or by public link) |
| Temporary chats (not saved) | Use several models at once |
| Folders for their chats | Voice input, read-aloud, calls |
| Choose between the visible models | Web search, image generation, code interpreter, notes, channels, memories, calendar |
| | Workspace (making their own models, prompts, tools, knowledge) |

Check it any time: `bash scripts/check_system.sh` lists the most
important locked values with OK or FAIL.

**A harmless error in the log:** with offline mode on, Open WebUI's log
(`~/open-webui-data/openwebui.log`) shows an error about
`SentenceTransformer` or "outgoing traffic has been disabled" at every
start. That's its own search model, which this project doesn't use.

---

## 2. Accounts

Everyone gets their own account. Each person sees only their own chats,
and you can remove one person without affecting anyone else.

| Role | Can do |
|---|---|
| **admin** | Everything. Keep it to you and maybe one deputy. |
| **user** | Normal use: chat, upload, ask, download. The role for colleagues. |
| **pending** | Nothing. Use it to block someone without deleting them. |

### Create an account
1. Open `http://localhost:3000/admin/users/overview` (or: your name →
   **Admin Panel** → **Users**).
2. Click **+** (**Add User**).
3. Fill in **Name**, **Email** (only a login name, nothing is emailed),
   a starting **Password**, role **user**. Save.
4. Send the person the address, their email and the password, plus
   [USER_GUIDE.md](USER_GUIDE.md). A message you can copy is in section 7.
5. They should change the password after the first login: their name →
   **Settings** → **Account**.

Many people at once: the **Add User** window also has **CSV Import**.

### Let people sign up themselves (only temporarily)
Sign ups are locked off. For a one-off wave of new colleagues you can
switch them on in Admin Panel → **Settings** → **Authentication**
(**Enable New Sign Ups**). New accounts arrive as **pending**; approve
them under **Users** by setting the role to **user**. The switch turns
itself off again at the next restart (that's the lock), or restart Open
WebUI yourself when everyone is in:
```bash
launchctl kickstart -k gui/$(id -u)/com.docintel.openwebui
```

### Someone leaves, or forgot the password
- **Leaves:** Users → the person → delete (bin icon). To block them but
  keep their chats, set the role to **pending**.
- **Forgot password:** Users → click the person (**Edit User**) → new
  password → Save.

---

## 3. Groups and limited rights

Groups decide who sees which model. Example: with a second model
installed (SETTINGS.md), only two people get it for comparison.

1. Open `http://localhost:3000/admin/users/groups` (or Admin Panel →
   **Users** → **Groups**) → **+**, name it (for example `Pilot`), add
   people.
2. Open `http://localhost:3000/admin/settings/models`, pencil next to
   the model → **Access** → keep it **Private** → **Add Access** → pick
   the group. **Save & Update**.

Now only that group (and admins) see the model. A model set to
**Public** is visible to everyone.

Groups also have their own **Permissions** tab. Be careful there: a
permission switched on for a group is **added** to what everyone may do,
so leave those switches off. Features that section 1 switches off for
the whole system (web search, code interpreter, ...) stay off whatever a
group says.

---

## 4. Logo and name

### Logo
Put your logo at **`~/blueprint-branding/logo.png`** (square PNG, at
least 512 x 512 pixels, transparent background looks best). Then run:
```bash
cd ~/blueprint && bash scripts/setup_mac.sh
```
The script puts the logo into the browser tab icon, the login page, the
splash screen and the sidebar, and restarts Open WebUI. Reload the page
(hold `Shift` while clicking reload, or the browser shows the old icon
from its cache).

- **After an Open WebUI update:** nothing to do. The setup script puts
  your logo back every time it installs or updates Open WebUI.
- **New logo:** replace the file, run the setup script again.
- **Back to Open WebUI's logo:** delete `~/blueprint-branding/logo.png`,
  then run:
  ```bash
  cd ~/blueprint && .venv/bin/python scripts/apply_branding.py --restore
  launchctl kickstart -k gui/$(id -u)/com.docintel.openwebui
  ```

The logo folder is outside the project, so it never goes to GitHub.

### Message times
The same script makes the time of every chat message always visible
(Open WebUI shows it only while the mouse is over a message). It writes
one rule into Open WebUI's `custom.css`; the setup script puts it back
after updates. `--restore` above removes it too.

**License:** Open WebUI's license allows replacing its logo and name for
deployments with **at most 50 users in any 30-day period** (one person
who uses it counts once, however often). For about 10 colleagues that's
fine. If it ever grows past 50, the logo has to go back (or you need an
enterprise license). Details: <https://docs.openwebui.com/license>.

### Name
The name in the browser tab and on the login page is `WEBUI_NAME` in
`.env` (default `Document Assistant`). Open WebUI always adds
"(Open WebUI)" after it; that can't be switched off at this size.
Change it:
```bash
open -e ~/blueprint/.env
```
Edit the `WEBUI_NAME=` line, save, close TextEdit, then run
`bash scripts/setup_mac.sh`.

The names in the model list ("Dokumente (Qwen4)") are the function's
Valves `MAIN_LABEL` and `FALLBACK_LABEL` (SETUP.md 9.1).

---

## 5. The address colleagues use

The link looks like `http://192.168.1.50:3000`: the Mac's address in the
office network, and port 3000.

- It only works **inside the office network** (cable or office Wi-Fi).
  From home only through the company VPN, if there is one. **Never**
  open port 3000 on the router to the internet.
- It's `http`, not `https`. Normal inside a trusted office network.
- Only port 3000 is reachable from other computers. Ollama (11434) and
  the pipeline (8080) only listen on the Mac itself.

### Find the Mac's address
**System Settings → Network →** the active connection (**Ethernet** or
**Wi-Fi**) → **Details…** → **TCP/IP** → **IP address**. Or:
```bash
ipconfig getifaddr en0 || ipconfig getifaddr en1
```

### Make sure it never changes
The router may hand the Mac a new address after a restart, and then
everyone's link breaks.

- **Best:** ask whoever runs the office network for a **DHCP
  reservation** ("fixed address") for the Mac. They need its hardware
  (MAC) address:
  ```bash
  ifconfig en0 | awk '/ether/{print $2}'
  ```
  plus the address it has now.
- **Otherwise,** only if the network admin agrees: System Settings →
  Network → Ethernet → Details… → TCP/IP → **Configure IPv4: Using DHCP
  with manual address** → enter the current address.

### Firewall
System Settings → Network → **Firewall**. If it's on: **Options…** →
**python** or **open-webui** must say **Allow incoming connections**.
If it isn't listed, restart Open WebUI once (command in section 2); macOS
asks, click **Allow**.

### Someone can't open the link
| What they see | Check |
|---|---|
| Page doesn't load | In the office network or VPN? Mac on? Address changed? Firewall? |
| Works on the Mac, not elsewhere | Firewall. Then `lsof -nP -iTCP:3000 -sTCP:LISTEN` must show `*:3000`; if not, run the setup script. |
| "Can't provide a secure connection" | They typed `https://`. Use `http://`. |
| "Account Activation Pending" | Set their role to **user** (section 2). |
| No model to pick | Model visibility (section 3, SETUP.md 9.2). |

Quick test from a Windows PC, in PowerShell:
```powershell
Test-NetConnection 192.168.x.x -Port 3000
```
`TcpTestSucceeded : True` means the network is fine and the problem is
the browser or the account.

---

## 6. Privacy: who can see what

Tell colleagues honestly:
- Everything stays on the Mac Studio. Nothing goes to any cloud service.
- **Admins can read other users' chats** (Open WebUI's default). To
  switch that off, set `OPENWEBUI_ADMIN_CHAT_ACCESS=false` in `.env` and
  run the setup script.
- Uploaded files and chats stay until they are deleted. Users can delete
  their own chats. The admin cleans up old ones (STORAGE.md).
- Temporary chats (the dotted circle icon at the top right of a new chat) are not saved at all.

---

## 7. Tips

- **Message for a new colleague** (fill in the brackets):

  > Hallo [Name],
  >
  > der Dokumenten-Assistent ist im Büronetz erreichbar unter
  > **http://[192.168.x.x]:3000**. Anmeldung mit **[E-Mail]** und dem
  > Passwort **[Startpasswort]**; bitte ändern Sie es nach der ersten
  > Anmeldung (unten links auf Ihren Namen → Einstellungen → Konto).
  > Eine kurze Anleitung hängt an.

- **Bookmark** the address on colleagues' computers, or put a shortcut on
  their desktop.
- **Interface language:** Open WebUI follows each browser's language, so
  German colleagues see German menus and you see English. Anyone can
  change it under their name → **Settings** → **General** → **Language**.
  The answers follow the language of each question, not the menu.
- **Example questions** under the message box of a new chat are set by
  the setup script (`DEFAULT_PROMPT_SUGGESTIONS` in step 16).
- **Admin Panel URLs** worth bookmarking: `/admin/users/overview`,
  `/admin/functions`, `/admin/settings/models`.

---

## 8. Reaching it from outside the office (later)

For now it's office network only. When specific outside computers need
access, don't open a port on the router. Options, in order of
preference, to work out with whoever runs the network:

1. **Company VPN:** people connect to the office network first, then use
   the normal link. Nothing changes on the Mac.
2. **A reverse proxy with HTTPS** in front of Open WebUI that only lets
   listed IP addresses through. Open WebUI then also needs
   `WEBUI_URL` and `CORS_ALLOW_ORIGIN` set to the real address.

Either way, keep sign ups off and passwords strong.

---

**Next:** give colleagues [USER_GUIDE.md](USER_GUIDE.md). For settings
you may want to change later, see [SETTINGS.md](SETTINGS.md).
