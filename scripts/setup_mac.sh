#!/usr/bin/env bash
# Sets up everything this project needs on the Mac Studio, in one go:
# Mac settings for running AI models around the clock, Ollama and the two
# models, Python and the project's packages, the document reader's models,
# the pipeline service, the cleanup and storage-check jobs, and Open WebUI
# (locked down, with your logo if you put one in ~/blueprint-branding).
# SETUP.md explains every step.
#
# Safe to run again at any time: it skips what is already there, applies
# changed settings from .env and restarts the services. Run it again after
# every change to .env and after every update (UPDATES.md).
#
# Run from Terminal, inside the project folder:
#   bash scripts/setup_mac.sh
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

AGENTS="$HOME/Library/LaunchAgents"
USER_DOMAIN="gui/$(id -u)"
OLD_MODELS="qwen2.5-coder:32b qwen2.5vl:32b"
BRANDING_DIR="$HOME/blueprint-branding"
# GPU memory limit: how much of the 64 GB the models may use (56 GB). The
# remaining 8 GB stay for macOS, Open WebUI and the document reader.
WIRED_LIMIT_MB=57344

step() { echo; echo "===== $1 ====="; }
fail() { echo; echo "STOPPED: $1"; echo "See TROUBLESHOOTING.md."; exit 1; }

# Value of a setting from .env (or the default given as $2).
env_get() {
    local value
    value="$( { grep -E "^$1=" .env 2>/dev/null || true; } | tail -1 | cut -d= -f2- | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'$/\1/")"
    echo "${value:-$2}"
}

xml_escape() { printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }

# Stop a background service if it is loaded, then load it from its file.
restart_agent() {
    local label="$1" plist="$2"
    launchctl bootout "$USER_DOMAIN/$label" >/dev/null 2>&1 || true
    sleep 2
    if ! launchctl bootstrap "$USER_DOMAIN" "$plist" 2>/dev/null; then
        sleep 3
        launchctl bootstrap "$USER_DOMAIN" "$plist" || fail "could not start the background service $label."
    fi
}

port_owner() {
    { lsof -nP -iTCP:"$1" -sTCP:LISTEN -t 2>/dev/null || true; } | head -1
}

wait_for() {  # url, seconds
    for _ in $(seq 1 "$2"); do
        curl -s "$1" >/dev/null && return 0
        sleep 1
    done
    return 1
}

step "1. Checking this Mac"
[ "$(uname -m)" = "arm64" ] || fail "this is not an Apple Silicon Mac (uname -m says $(uname -m))."
MEMORY_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
echo "OK: Apple Silicon, macOS $(sw_vers -productVersion), ${MEMORY_GB} GB memory."
[ "$MEMORY_GB" -ge 60 ] || echo "NOTE: less than 64 GB memory. The main model may not fit; use a smaller MAIN_MODEL (SETTINGS.md)."

step "2. Settings file (.env)"
if [ ! -f .env ]; then
    cp .env.example .env
    echo "Created .env from .env.example."
else
    echo "OK: .env already exists, left unchanged."
    for key in $(grep -oE '^[A-Z_]+=' .env.example | tr -d '='); do
        grep -qE "^$key=" .env || echo "NOTE: .env has no $key yet. The default is used. See .env.example and SETTINGS.md."
    done
fi
MAIN_MODEL="$(env_get MAIN_MODEL qwen4:35b-a3b-nvfp4)"
FALLBACK_MODEL="$(env_get FALLBACK_MODEL "")"
NUM_CTX="$(env_get NUM_CTX 131072)"
NUM_PARALLEL="$(env_get OLLAMA_NUM_PARALLEL 1)"
OPENWEBUI_VERSION="$(env_get OPENWEBUI_VERSION 0.13.5)"
WEBUI_NAME="$(env_get WEBUI_NAME "Document Assistant")"
ADMIN_CHAT_ACCESS="$(env_get OPENWEBUI_ADMIN_CHAT_ACCESS true)"
[ "$ADMIN_CHAT_ACCESS" = "false" ] || ADMIN_CHAT_ACCESS="true"
WEBUI_DATA="$(env_get OPENWEBUI_DATA_DIR "$HOME/open-webui-data")"
WEBUI_DATA="${WEBUI_DATA/#\~/$HOME}"
echo "Main model: $MAIN_MODEL   Fallback: ${FALLBACK_MODEL:-none}   Context: $NUM_CTX   Open WebUI: $OPENWEBUI_VERSION"

step "3. Looking for Ollama running inside Docker"
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    CONTAINERS="$(docker ps -a --format '{{.Names}} {{.Image}}' | grep -iE 'ollama|open-webui' | awk '{print $1}' || true)"
    if [ -n "$CONTAINERS" ]; then
        echo "Found Docker container(s): $CONTAINERS"
        read -r -p "Stop and remove them? This setup replaces them. Type y and press Enter: " answer
        if [ "$answer" = "y" ] || [ "$answer" = "Y" ]; then
            for c in $CONTAINERS; do docker stop "$c" >/dev/null || true; docker rm "$c" >/dev/null || true; done
            echo "Removed."
        else
            fail "the containers are still there. They would block ports 11434 or 3000."
        fi
    else
        echo "OK: no such containers."
    fi
else
    echo "OK: Docker is not installed or not running, nothing to check."
fi

step "4. Mac settings for running around the clock (asks for your Mac password once)"
echo "This needs administrator rights for two things:"
echo "  - let the AI models use up to $((WIRED_LIMIT_MB / 1024)) GB of the memory as GPU memory"
echo "    (macOS allows about 48 GB by default, too little for the main model)"
echo "  - never sleep, and start again by itself after a power cut"
echo "Type your Mac login password when asked (nothing shows while you type)."
sudo -v || fail "administrator rights are needed for this step."
sudo tee /Library/LaunchDaemons/com.docintel.wiredlimit.plist >/dev/null <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.docintel.wiredlimit</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/sbin/sysctl</string>
    <string>iogpu.wired_limit_mb=$WIRED_LIMIT_MB</string>
  </array>
  <key>RunAtLoad</key><true/>
</dict>
</plist>
EOF
sudo chown root:wheel /Library/LaunchDaemons/com.docintel.wiredlimit.plist
sudo chmod 644 /Library/LaunchDaemons/com.docintel.wiredlimit.plist
sudo launchctl bootout system/com.docintel.wiredlimit >/dev/null 2>&1 || true
sudo launchctl bootstrap system /Library/LaunchDaemons/com.docintel.wiredlimit.plist 2>/dev/null || true
sudo sysctl "iogpu.wired_limit_mb=$WIRED_LIMIT_MB" >/dev/null || echo "NOTE: could not set the GPU memory limit now; it is set at the next start."
echo "OK: GPU memory limit $(sysctl -n iogpu.wired_limit_mb 2>/dev/null || echo '?') MB (kept after restarts)."
# sleep 0: never sleep. disksleep 0: disks stay awake. autorestart 1: start
# again after a power cut. womp 1: wake for network access. The screen may
# still turn off (displaysleep), which is fine.
sudo pmset -a sleep 0 disksleep 0 autorestart 1 womp 1 >/dev/null || echo "NOTE: pmset failed; set Energy settings by hand (SETUP.md)."
echo "OK: the Mac no longer sleeps and restarts by itself after a power cut."

step "5. Checking Homebrew"
command -v brew >/dev/null 2>&1 || fail "Homebrew is not installed. Do SETUP.md step 3 first."
brew analytics off
echo "OK: $(brew --version | head -1)"

step "6. Installing or upgrading Ollama"
if brew list ollama >/dev/null 2>&1; then
    brew upgrade ollama || true
else
    brew install ollama
fi
OLLAMA_BIN="$(brew --prefix)/bin/ollama"
"$OLLAMA_BIN" --version || true

step "7. Making sure nothing else is using Ollama's port (11434)"
brew services stop ollama >/dev/null 2>&1 || true
launchctl bootout "$USER_DOMAIN/com.docintel.ollama" >/dev/null 2>&1 || true
if pgrep -xq Ollama; then
    echo "The Ollama desktop app is running. Quitting it."
    osascript -e 'quit app "Ollama"' >/dev/null 2>&1 || true
    sleep 5
fi
sleep 2
OWNER="$(port_owner 11434)"
if [ -n "$OWNER" ]; then
    echo "Port 11434 is still in use by:"
    ps -o pid=,command= -p "$OWNER" || true
    fail "another program is using Ollama's port. Quit it, then run this script again."
fi
echo "OK: port 11434 is free."
if [ -d /Applications/Ollama.app ]; then
    echo "NOTE: the Ollama desktop app is installed. Remove it from Login Items"
    echo "(System Settings > General > Login Items) or it starts again at login and blocks the port."
fi

step "8. Starting Ollama as a background service"
# Written fresh from .env, so a parallel_check.py run that was cut off is undone too.
rm -f "$REPO_DIR/logs/parallel_check_ollama.plist.bak"
mkdir -p "$AGENTS" "$REPO_DIR/logs"
# KEEP_ALIVE -1: the model stays loaded, so answers start at once.
# MAX_LOADED_MODELS 1: switching models unloads the other (both don't fit).
cat > "$AGENTS/com.docintel.ollama.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.docintel.ollama</string>
  <key>ProgramArguments</key>
  <array>
    <string>$OLLAMA_BIN</string>
    <string>serve</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>OLLAMA_HOST</key><string>127.0.0.1:11434</string>
    <key>OLLAMA_CONTEXT_LENGTH</key><string>$NUM_CTX</string>
    <key>OLLAMA_MAX_LOADED_MODELS</key><string>1</string>
    <key>OLLAMA_NUM_PARALLEL</key><string>$NUM_PARALLEL</string>
    <key>OLLAMA_KEEP_ALIVE</key><string>-1</string>
    <key>OLLAMA_FLASH_ATTENTION</key><string>1</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$REPO_DIR/logs/ollama.log</string>
  <key>StandardErrorPath</key><string>$REPO_DIR/logs/ollama.log</string>
</dict>
</plist>
EOF
restart_agent com.docintel.ollama "$AGENTS/com.docintel.ollama.plist"
echo "Waiting for Ollama to answer ..."
wait_for http://127.0.0.1:11434 60 || fail "Ollama did not start. Look at logs/ollama.log."
OWNER_CMD="$(ps -o command= -p "$(port_owner 11434)" 2>/dev/null || true)"
case "$OWNER_CMD" in
    *"$OLLAMA_BIN"*|*"/opt/homebrew/"*ollama*) echo "OK: Ollama is running.";;
    *) fail "port 11434 is answered by something else: $OWNER_CMD";;
esac

step "9. Downloading the models (large, can take a long time)"
"$OLLAMA_BIN" pull "$MAIN_MODEL" || fail "could not download $MAIN_MODEL. Check the name in .env and the internet connection."
if [ -n "$FALLBACK_MODEL" ]; then
    "$OLLAMA_BIN" pull "$FALLBACK_MODEL" || echo "NOTE: could not download the fallback $FALLBACK_MODEL. The main model still works."
fi
for old in $OLD_MODELS; do
    if "$OLLAMA_BIN" list | awk '{print $1}' | grep -qx "$old"; then
        "$OLLAMA_BIN" rm "$old" && echo "Removed the old model $old."
    fi
done
"$OLLAMA_BIN" list

step "10. Installing uv, Python and the project's Python packages"
if ! command -v uv >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/uv" ]; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"
uv python install
uv sync --frozen || uv sync
uv run python -c "import sys, pandas, duckdb, docling, fastapi; print('  Python', sys.version.split()[0]); print('  pandas', pandas.__version__); print('  DuckDB', duckdb.__version__); print('  FastAPI', fastapi.__version__)"
uv run python -c "import importlib.metadata as m; print('  Docling', m.version('docling'))"

step "11. Downloading the document reader's models (once, about 500 MB)"
uv run python -c "
import sys; sys.path.insert(0, 'src')
from smart_router import ingest_file
r = ingest_file('samples/rechnung_beispiel.pdf')
print('OK: sample invoice read,', sum(len(t) for t in r.tables.values()), 'table rows found.')
" || fail "the document reader could not start. Look at the error above."

step "12. Running the tests"
uv run pytest -q || fail "some tests failed. Copy the output above and look into it before going on."

step "13. Starting the pipeline service and the background jobs"
plist_job() {  # label, schedule xml, args...
    local label="$1" schedule="$2"; shift 2
    # The pipeline writes its own logs/pipeline.log; its console output goes to service.log.
    local log="${label#com.docintel.}"
    [ "$log" = "pipeline" ] && log="service"
    {
        echo '<?xml version="1.0" encoding="UTF-8"?>'
        echo '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">'
        echo '<plist version="1.0"><dict>'
        echo "  <key>Label</key><string>$label</string>"
        echo '  <key>ProgramArguments</key><array>'
        for a in "$@"; do echo "    <string>$a</string>"; done
        echo '  </array>'
        echo "  <key>WorkingDirectory</key><string>$REPO_DIR</string>"
        echo "  $schedule"
        echo "  <key>StandardOutPath</key><string>$REPO_DIR/logs/$log.log</string>"
        echo "  <key>StandardErrorPath</key><string>$REPO_DIR/logs/$log.log</string>"
        echo '</dict></plist>'
    } > "$AGENTS/$label.plist"
}
plist_job com.docintel.pipeline "<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>" \
    "$REPO_DIR/.venv/bin/uvicorn" --app-dir src pipeline_api:app --host 127.0.0.1 --port 8080
plist_job com.docintel.gc "<key>StartInterval</key><integer>3600</integer>" \
    "$REPO_DIR/.venv/bin/python" "$REPO_DIR/scripts/gc_cleanup.py"
plist_job com.docintel.storage "<key>StartCalendarInterval</key><dict><key>Weekday</key><integer>1</integer><key>Hour</key><integer>9</integer><key>Minute</key><integer>0</integer></dict>" \
    "$REPO_DIR/.venv/bin/python" "$REPO_DIR/scripts/storage_report.py" --check
OWNER="$(port_owner 8080)"
if [ -n "$OWNER" ] && ! ps -o command= -p "$OWNER" | grep -q "pipeline_api"; then
    echo "Port 8080 is in use by:"
    ps -o pid=,command= -p "$OWNER" || true
    fail "another program is using port 8080, which the pipeline service needs."
fi
restart_agent com.docintel.pipeline "$AGENTS/com.docintel.pipeline.plist"
restart_agent com.docintel.gc "$AGENTS/com.docintel.gc.plist"
restart_agent com.docintel.storage "$AGENTS/com.docintel.storage.plist"
echo "Waiting for the pipeline service (it loads the main model into memory first, up to 5 minutes) ..."
wait_for http://127.0.0.1:8080/health 300 || fail "the pipeline service did not start. Look at logs/service.log and logs/pipeline.log."
echo "OK: pipeline service is running."

step "14. Installing Open WebUI $OPENWEBUI_VERSION"
WEBUI_BIN="$HOME/.local/bin/open-webui"
OWNER="$(port_owner 3000)"
if [ -n "$OWNER" ] && ! ps -o command= -p "$OWNER" | grep -q "open-webui"; then
    echo "Port 3000 is in use by:"
    ps -o pid=,command= -p "$OWNER" || true
    fail "another program is using port 3000, which Open WebUI needs. Quit it and run this script again."
fi
INSTALLED="$( { uv tool list 2>/dev/null || true; } | awk '$1=="open-webui"{print $2}' | tr -d 'v')"
if [ "$INSTALLED" = "$OPENWEBUI_VERSION" ]; then
    echo "OK: Open WebUI $INSTALLED is already installed."
else
    [ -n "$INSTALLED" ] && echo "Installed: $INSTALLED. Changing to $OPENWEBUI_VERSION (UPDATES.md)."
    echo "Downloading Open WebUI (a few GB, 5 to 15 minutes) ..."
    launchctl bootout "$USER_DOMAIN/com.docintel.openwebui" >/dev/null 2>&1 || true
    uv tool install --force --python 3.11 "open-webui==$OPENWEBUI_VERSION" || fail "Open WebUI $OPENWEBUI_VERSION could not be installed."
fi

step "15. Logo"
mkdir -p "$BRANDING_DIR"
if [ ! -f "$BRANDING_DIR/README.txt" ]; then
    cat > "$BRANDING_DIR/README.txt" <<EOF
Put your logo here as logo.png (square PNG, at least 512 x 512 pixels,
transparent background works best). Then run, inside the project folder:
  bash scripts/setup_mac.sh
The logo is applied after every install and update of Open WebUI.
No logo.png = Open WebUI's own logo. WEBUI.md, "Logo and name".
EOF
fi
"$REPO_DIR/.venv/bin/python" scripts/apply_branding.py || echo "NOTE: the logo could not be applied (see above). Open WebUI works anyway."

step "16. Starting Open WebUI (locked down, see WEBUI.md)"
mkdir -p "$WEBUI_DATA"
# ENABLE_PERSISTENT_CONFIG=false: the settings below win on every start.
# Changes made in the Admin Panel only last until the next restart.
# WorkingDirectory matters: Open WebUI writes its secret key into the
# folder it starts in; launchd would otherwise start it in read-only "/".
ENV_XML=""
add_env() { ENV_XML="$ENV_XML    <key>$1</key><string>$(xml_escape "$2")</string>
"; }
add_env DATA_DIR "$WEBUI_DATA"
add_env ENABLE_PERSISTENT_CONFIG false
add_env WEBUI_NAME "$WEBUI_NAME"
# Only the document assistant shows in the model list: no direct Ollama
# models, no OpenAI or other online providers.
add_env ENABLE_OLLAMA_API false
add_env OLLAMA_BASE_URL http://127.0.0.1:11434
add_env ENABLE_OPENAI_API false
add_env DEFAULT_MODELS document_intelligence.main
# Accounts: nobody can sign up; the admin creates every account.
add_env ENABLE_SIGNUP false
add_env DEFAULT_USER_ROLE pending
add_env JWT_EXPIRES_IN 7d
add_env ENABLE_API_KEYS false
add_env ENABLE_ADMIN_CHAT_ACCESS "$ADMIN_CHAT_ACCESS"
add_env ENABLE_ADMIN_EXPORT true
add_env SHOW_ADMIN_DETAILS true
# Nothing leaves this Mac.
add_env OFFLINE_MODE true
add_env HF_HUB_OFFLINE 1
add_env ENABLE_VERSION_UPDATE_CHECK false
add_env ENABLE_COMMUNITY_SHARING false
add_env ENABLE_WEB_SEARCH false
add_env ENABLE_IMAGE_GENERATION false
add_env ENABLE_CODE_INTERPRETER false
add_env ENABLE_CODE_EXECUTION false
add_env ENABLE_MEMORIES false
add_env ENABLE_NOTES false
add_env ENABLE_CHANNELS false
add_env ENABLE_USER_WEBHOOKS false
add_env ENABLE_MESSAGE_RATING false
add_env SCARF_NO_ANALYTICS true
add_env DO_NOT_TRACK true
add_env ANONYMIZED_TELEMETRY false
# Background tasks that would ask the model extra questions. Titles stay on
# (the document assistant answers them instantly without the model).
add_env ENABLE_TITLE_GENERATION true
add_env ENABLE_TAGS_GENERATION false
add_env ENABLE_FOLLOW_UP_GENERATION false
add_env ENABLE_AUTOCOMPLETE_GENERATION false
add_env ENABLE_RETRIEVAL_QUERY_GENERATION false
add_env ENABLE_SEARCH_QUERY_GENERATION false
# Uploaded files go straight to the document assistant, not into Open
# WebUI's own search index.
add_env BYPASS_EMBEDDING_AND_RETRIEVAL true
add_env RAG_EMBEDDING_MODEL_AUTO_UPDATE false
add_env RAG_FILE_MAX_SIZE "$(env_get MAX_UPLOAD_MB 200)"
# What normal users may do (the admin can always do everything).
for p in CHAT_CONTROLS CHAT_SYSTEM_PROMPT CHAT_PARAMS CHAT_MULTIPLE_MODELS CHAT_SHARE CHAT_ALLOW_PUBLIC_SHARING \
         CHAT_WEB_UPLOAD CHAT_STT CHAT_TTS CHAT_CALL FEATURES_WEB_SEARCH FEATURES_IMAGE_GENERATION \
         FEATURES_CODE_INTERPRETER FEATURES_MEMORIES FEATURES_NOTES FEATURES_CHANNELS FEATURES_API_KEYS \
         FEATURES_CALENDAR FEATURES_SUBAGENTS FEATURES_AUTOMATIONS; do
    add_env "USER_PERMISSIONS_$p" false
done
add_env USER_PERMISSIONS_CHAT_FILE_UPLOAD true
add_env USER_PERMISSIONS_CHAT_EXPORT true
add_env USER_PERMISSIONS_CHAT_TEMPORARY true
# The example questions under the message box of a new chat.
add_env DEFAULT_PROMPT_SUGGESTIONS '[{"title":["Zusammenfassen","Worum geht es im Dokument?"],"content":"Fasse das Dokument kurz zusammen."},{"title":["Gesamtsumme","z. B. einer Rechnung oder Liste"],"content":"Wie hoch ist die Gesamtsumme?"},{"title":["Als Excel-Datei","Tabelle bereinigt herunterladen"],"content":"Gib mir die Tabelle bereinigt als Excel-Datei."},{"title":["Summarize in English","what is this document about?"],"content":"Summarize the document in English."}]'

cat > "$AGENTS/com.docintel.openwebui.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.docintel.openwebui</string>
  <key>ProgramArguments</key>
  <array>
    <string>$WEBUI_BIN</string>
    <string>serve</string>
    <string>--host</string><string>0.0.0.0</string>
    <string>--port</string><string>3000</string>
  </array>
  <key>WorkingDirectory</key><string>$WEBUI_DATA</string>
  <key>EnvironmentVariables</key>
  <dict>
$ENV_XML  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$WEBUI_DATA/openwebui.log</string>
  <key>StandardErrorPath</key><string>$WEBUI_DATA/openwebui.log</string>
</dict>
</plist>
EOF
plutil -lint "$AGENTS/com.docintel.openwebui.plist" >/dev/null || fail "the Open WebUI service file is broken (a strange character in .env?)."
restart_agent com.docintel.openwebui "$AGENTS/com.docintel.openwebui.plist"
echo "Waiting for Open WebUI (the first start can take a few minutes) ..."
if wait_for http://127.0.0.1:3000/health 600; then
    echo "OK: Open WebUI is running."
else
    echo "NOTE: Open WebUI did not answer within 10 minutes. Wait a few minutes"
    echo "and open http://localhost:3000. If it still doesn't load, look at"
    echo "$WEBUI_DATA/openwebui.log (TROUBLESHOOTING.md)."
fi

MAC_IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo '<mac-ip>')"
echo
echo "=============================================================="
echo " All done. Everything is installed and running, and starts by"
echo " itself after a restart or power cut."
echo
echo " On this Mac:           http://localhost:3000"
echo " From office computers: http://$MAC_IP:3000"
echo
echo " First time? Next: SETUP.md step 7 (create the admin account)."
echo " After an update? Next: bash scripts/check_system.sh"
echo "=============================================================="
