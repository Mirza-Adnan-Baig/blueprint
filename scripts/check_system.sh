#!/usr/bin/env bash
# Checks that everything works: services, ports, models, Open WebUI's
# version and lockdown, and one real question in German and in English.
# Run it after every update, after a restart, or when something seems off:
#   bash scripts/check_system.sh
# Every line says OK, NOTE or FAIL. A FAIL names the place in
# TROUBLESHOOTING.md to look at. Changes nothing.
set -uo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"
export PATH="$HOME/.local/bin:$PATH"
USER_DOMAIN="gui/$(id -u)"
FAILS=0

ok()   { echo "OK    $1"; }
note() { echo "NOTE  $1"; }
bad()  { echo "FAIL  $1"; FAILS=$((FAILS + 1)); }

env_get() {
    local value
    value="$( { grep -E "^$1=" .env 2>/dev/null || true; } | tail -1 | cut -d= -f2- | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^"\(.*\)"$/\1/')"
    echo "${value:-$2}"
}

echo "System check $(date '+%Y-%m-%d %H:%M')"
echo

for label in ollama pipeline openwebui gc storage; do
    if launchctl print "$USER_DOMAIN/com.docintel.$label" >/dev/null 2>&1; then
        ok "background service $label is loaded"
    else
        bad "background service $label is not loaded (TROUBLESHOOTING.md, \"Nothing loads\"; run bash scripts/setup_mac.sh)"
    fi
done

curl -s http://127.0.0.1:11434 >/dev/null && ok "Ollama answers on port 11434" || bad "Ollama does not answer (logs/ollama.log)"
curl -s http://127.0.0.1:8080/health >/dev/null && ok "pipeline answers on port 8080" || bad "pipeline does not answer (logs/service.log, logs/pipeline.log)"
curl -s http://127.0.0.1:3000/health >/dev/null && ok "Open WebUI answers on port 3000" || bad "Open WebUI does not answer (~/open-webui-data/openwebui.log)"

if lsof -nP -iTCP:8080 -sTCP:LISTEN 2>/dev/null | grep -q '\*:8080'; then
    bad "the pipeline is reachable from the network; it must listen on 127.0.0.1 only"
fi
if lsof -nP -iTCP:11434 -sTCP:LISTEN 2>/dev/null | grep -q '\*:11434'; then
    bad "Ollama is reachable from the network; it must listen on 127.0.0.1 only"
fi

HEALTH="$(curl -s http://127.0.0.1:8080/health 2>/dev/null || true)"
if [ -n "$HEALTH" ]; then
    for key in main fallback; do
        line="$(printf '%s' "$HEALTH" | "$REPO_DIR/.venv/bin/python" -c "import json,sys; m=json.load(sys.stdin)['models'].get('$key'); print((('yes ' if m['installed'] else 'no ') + m['name']) if m else '')" 2>/dev/null)"
        case "$line" in
            yes*) ok "$key model ${line#yes } is installed";;
            no*)  [ "$key" = main ] && bad "main model ${line#no } is missing (ollama pull ${line#no })" || note "fallback model ${line#no } is missing";;
        esac
    done
fi
LOADED="$(curl -s http://127.0.0.1:11434/api/ps 2>/dev/null | "$REPO_DIR/.venv/bin/python" -c "import json,sys; print(', '.join(m['name'] for m in json.load(sys.stdin).get('models', [])) or 'none')" 2>/dev/null || echo '?')"
echo "      model in memory now: $LOADED"

WANTED="$(env_get OPENWEBUI_VERSION 0.13.5)"
INSTALLED="$( { uv tool list 2>/dev/null || true; } | awk '$1=="open-webui"{print $2}' | tr -d 'v')"
if [ "$INSTALLED" = "$WANTED" ]; then
    ok "Open WebUI version $INSTALLED (the tested one)"
else
    bad "Open WebUI version is ${INSTALLED:-unknown}, .env says $WANTED (UPDATES.md)"
fi

PLIST="$HOME/Library/LaunchAgents/com.docintel.openwebui.plist"
if [ -f "$PLIST" ]; then
    for pair in ENABLE_PERSISTENT_CONFIG=false ENABLE_OPENAI_API=false ENABLE_OLLAMA_API=false ENABLE_SIGNUP=false \
                OFFLINE_MODE=true ENABLE_WEB_SEARCH=false ENABLE_COMMUNITY_SHARING=false ENABLE_API_KEYS=false; do
        key="${pair%%=*}"; want="${pair#*=}"
        have="$(/usr/libexec/PlistBuddy -c "Print :EnvironmentVariables:$key" "$PLIST" 2>/dev/null || echo missing)"
        [ "$have" = "$want" ] && ok "Open WebUI $key=$want" || bad "Open WebUI $key is $have, should be $want (run bash scripts/setup_mac.sh)"
    done
fi

WIRED="$(sysctl -n iogpu.wired_limit_mb 2>/dev/null || echo 0)"
[ "$WIRED" -ge 50000 ] 2>/dev/null && ok "GPU memory limit $WIRED MB" || note "GPU memory limit is $WIRED MB (0 = macOS default); the main model may not fit (TROUBLESHOOTING.md)"
SLEEP="$(pmset -g 2>/dev/null | awk '$1=="sleep"{print $2}')"
[ "$SLEEP" = "0" ] && ok "Mac never sleeps" || note "Mac sleep is set to ${SLEEP:-?} minutes; it may go offline (run bash scripts/setup_mac.sh)"

DISK="$(df -P "$HOME" | awk 'NR==2{gsub("%","",$5); print $5}')"
WARN="$(env_get DISK_WARN_PERCENT 80)"
[ "${DISK:-0}" -lt "${WARN%.*}" ] && ok "disk ${DISK}% full" || bad "disk ${DISK}% full (STORAGE.md)"

echo
if curl -s http://127.0.0.1:8080/health >/dev/null; then
    echo "Asking one question in German and one in English (the first can take a minute) ..."
    "$REPO_DIR/.venv/bin/python" - <<'EOF'
import sys, uuid, requests
sys.path.insert(0, "src")
from language import detect_language
api = "http://127.0.0.1:8080"
chat = "check_" + uuid.uuid4().hex[:8]
with open("samples/lager_beispiel.csv", "rb") as f:
    r = requests.post(f"{api}/ingest", files={"file": ("lager_beispiel.csv", f)},
                      data={"source_id": "check_system_sample", "chat_id": chat}, timeout=600)
if r.status_code != 200:
    print(f"FAIL  upload of the sample failed: {r.status_code} {r.text[:200]}")
    sys.exit(1)
failed = 0
for question, expected, language in (
    ("Wie viele Stück sind insgesamt auf Lager?", ("4.885", "4885"), "de"),
    ("How many units are in the Hamburg warehouse?", ("2,710", "2.710", "2710"), "en"),
):
    answer = requests.post(f"{api}/query", json={"question": question, "chat_id": chat}, timeout=900).json().get("answer", "")
    right = any(e in answer for e in expected)
    lang = detect_language(answer) == language
    status = "OK  " if right and lang else "FAIL"
    failed += status == "FAIL"
    print(f"{status}  {question}\n      {answer[:200]}")
    if not right:
        print(f"      expected {expected[0]} in the answer")
    if not lang:
        print(f"      the answer is not in the question's language ({language})")
sys.exit(1 if failed else 0)
EOF
    [ $? -eq 0 ] || FAILS=$((FAILS + 1))
fi

echo
if [ "$FAILS" -eq 0 ]; then
    echo "Everything works."
else
    echo "$FAILS problem(s) found. See TROUBLESHOOTING.md for each FAIL line above."
fi
exit "$FAILS"
