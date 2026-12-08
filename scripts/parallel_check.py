"""
Finds how many questions the Mac can answer AT THE SAME TIME.

Ollama answers one question at a time by default (OLLAMA_NUM_PARALLEL=1);
everyone else waits. More "slots" let it work on several answers at once,
but every slot needs its own working memory for the context window, and
the slots share the GPU, so each answer gets slower. This script measures
both instead of guessing:

  for each context size (128K, then 64K) and 1, 2, 3, 4, 6 slots:
    - restart Ollama with that setting (only Ollama, only for the test)
    - load the main model and read how much memory it takes, and whether
      it still runs completely on the GPU
    - ask that many questions at the same time and time the answers
    - stop going higher as soon as something doesn't fit, or answers get
      so slow that waiting in line would have been as fast
  then fill every slot of the best setting with a long document at once
  (the worst case), to be sure it holds.

At the end it prints a table and a recommendation, and puts Ollama back
exactly as it was. Control + C, closing the Terminal window or a lost
remote connection also put it back. If the Mac loses power mid-test, the
next run of this script or of the setup script puts it back.
Nothing in .env changes unless you add --apply; then .env is backed up
first and you run the setup script to make it permanent.

Run it when nobody is using the assistant (it is unavailable while the
test runs, about 30 to 60 minutes). `caffeinate -i` keeps the Mac awake:

    cd ~/blueprint && caffeinate -i ~/.local/bin/uv run python scripts/parallel_check.py

Options:
    --slots 1,2,3,4,6        slot counts to try (1 is always included)
    --contexts 131072,65536  context sizes to try
    --skip-long              skip the long-document check at the end
    --apply                  write the recommendation into .env (backup first)
    --yes                    don't ask before starting

Results are saved to logs/parallel_check.txt.
"""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"
LOG_FILE = ROOT / "logs" / "parallel_check.txt"
BACKUP = ROOT / "logs" / "parallel_check_ollama.plist.bak"  # setup_mac.sh deletes it too
PLIST = Path.home() / "Library" / "LaunchAgents" / "com.docintel.ollama.plist"
LABEL = "com.docintel.ollama"
OLLAMA = "http://127.0.0.1:11434"
PIPELINE = "http://127.0.0.1:8080"

# What counts as "fits" and "fast enough". Free memory and swap are the
# Mac's own numbers. Slowdown compares one answer with N at once against
# one answer alone: with one slot, N people asking together wait (N+1)/2
# times as long on average, so more slots must beat that, and never be
# worse than MAX_SLOWDOWN.
MIN_FREE_PERCENT = 15
MAX_SWAP_GROWTH_MB = 512
MAX_SLOWDOWN = 2.5
DEFAULT_CTX = 131072
DEFAULT_BUDGET = 240000          # TEXT_FULL_BUDGET_CHARS default (.env.example)
ANSWER_TIMEOUT = 900             # seconds, normal questions
LONG_TIMEOUT = 1800              # seconds, the long-document check
MAX_LONG_CHECKS = 3
STOP_SIGNALS = tuple(getattr(signal, n) for n in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, n))


# --- small helpers -------------------------------------------------------------------------

def env_value(text: str, key: str, default: str = "") -> str:
    match = re.search(rf"^{re.escape(key)}=(.*)$", text, re.MULTILINE)
    return match.group(1).strip().strip("\"'") if match else default


def set_env_value(text: str, key: str, value: str) -> str:
    """The .env text with one setting changed (or added at the end)."""
    line = f"{key}={value}"
    if re.search(rf"^{re.escape(key)}=", text, re.MULTILINE):
        return re.sub(rf"^{re.escape(key)}=.*$", line, text, count=1, flags=re.MULTILINE)
    return text.rstrip("\n") + f"\n{line}\n"


def budget_for(context: int, current_budget: int, current_context: int) -> int:
    """TEXT_FULL_BUDGET_CHARS for a context size, keeping today's ratio."""
    return int(current_budget * context / current_context)


def free_percent(output: str) -> int | None:
    """From `memory_pressure -Q`: 'System-wide memory free percentage: 45%'."""
    match = re.search(r"free percentage:\s*(\d+)%", output)
    return int(match.group(1)) if match else None


def swap_used_mb(output: str) -> float | None:
    """From `sysctl vm.swapusage`: 'total = 2048.00M  used = 512.25M  free = ...'."""
    match = re.search(r"used\s*=\s*([\d.]+)([MG])", output)
    if not match:
        return None
    value = float(match.group(1))
    return value * 1024 if match.group(2) == "G" else value


def full_name(model: str) -> str:
    return model if ":" in model else f"{model}:latest"


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        return subprocess.CompletedProcess(cmd, 1, "", str(error))


def http(method: str, url: str, body: dict | None = None, timeout: float = ANSWER_TIMEOUT) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read() or b"{}")


def answering(url: str = OLLAMA) -> bool:
    try:
        urllib.request.urlopen(url, timeout=2)
        return True
    except (urllib.error.URLError, OSError):
        return False


def busy() -> bool:
    try:
        return http("GET", f"{PIPELINE}/status", timeout=5).get("busy", 0) > 0
    except (urllib.error.URLError, OSError, ValueError):
        return False


def wait_until_quiet(limit: float = 600) -> bool:
    """Wait while a colleague's question runs. True if someone was using it."""
    if not busy():
        return False
    print("  someone is asking a question, waiting until it is answered ...", flush=True)
    end = time.monotonic() + limit
    while busy() and time.monotonic() < end:
        time.sleep(10)
    return True


class _Stop(BaseException):
    """Terminal closed or the process was told to stop: restore, then end."""


def _on_signal(number, _frame):
    raise _Stop(f"signal {number}")


# --- measuring -----------------------------------------------------------------------------

@dataclass
class Row:
    context: int
    slots: int
    size_gb: float | None = None
    gpu_percent: int | None = None
    free_percent: int | None = None
    swap_growth_mb: float | None = None
    seconds: float | None = None
    slowdown: float | None = None
    tokens_per_second: float | None = None
    problem: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problem


def slowdown_limit(slots: int) -> float:
    return MAX_SLOWDOWN if slots <= 1 else min(MAX_SLOWDOWN, (slots + 1) / 2)


def judge(row: Row, alone_seconds: float | None) -> Row:
    """Fill in row.problem from the measurements, or leave it empty."""
    if row.gpu_percent is None:
        row.problem = "could not read the model's memory use"
    elif row.gpu_percent < 100:
        row.problem = f"only {row.gpu_percent}% on the GPU (part runs on the slow CPU)"
    elif row.free_percent is not None and row.free_percent < MIN_FREE_PERCENT:
        row.problem = f"only {row.free_percent}% memory left for macOS"
    elif row.swap_growth_mb is not None and row.swap_growth_mb > MAX_SWAP_GROWTH_MB:
        row.problem = f"macOS started swapping ({row.swap_growth_mb:.0f} MB)"
    if row.seconds is not None and alone_seconds:
        row.slowdown = row.seconds / alone_seconds
        if not row.problem and row.slowdown > slowdown_limit(row.slots):
            row.problem = (f"answers {row.slowdown:.1f}x slower than alone; waiting in line "
                           f"would be as fast (limit {slowdown_limit(row.slots):.1f}x)")
    return row


def recommend(rows: list[Row]) -> Row | None:
    """Most slots that pass; with the same number of slots, the bigger
    context. A setting is only recommended if it was also measured."""
    good = [r for r in rows if r.ok and r.seconds is not None]
    if not good:
        return None
    return max(good, key=lambda r: (r.slots, r.context))


class Ollama:
    def __init__(self, model: str):
        self.model = model
        self.think = True  # send think=false; dropped if this Ollama/model refuses it

    def restart(self, context: int | None = None, slots: int | None = None, from_backup: bool = False) -> None:
        """Ollama's background service again, with this setting (or the backup)."""
        if from_backup:
            shutil.copy2(BACKUP, PLIST)
        else:
            with open(PLIST, "rb") as handle:
                data = plistlib.load(handle)
            env = data.setdefault("EnvironmentVariables", {})
            env["OLLAMA_CONTEXT_LENGTH"] = str(context)
            env["OLLAMA_NUM_PARALLEL"] = str(slots)
            with open(PLIST, "wb") as handle:
                plistlib.dump(data, handle)
        domain = f"gui/{os.getuid()}"
        run(["launchctl", "bootout", f"{domain}/{LABEL}"])
        for _ in range(30):  # the old Ollama must be gone, or we'd measure it
            if not answering():
                break
            time.sleep(1)
        else:
            raise RuntimeError("something else answers on port 11434 (the Ollama app?); quit it and try again")
        for _ in range(5):
            if run(["launchctl", "bootstrap", domain, str(PLIST)]).returncode == 0:
                break
            time.sleep(3)
        else:
            raise RuntimeError("launchctl could not start Ollama again")
        for _ in range(60):
            if answering():
                return
            time.sleep(1)
        raise RuntimeError("Ollama did not start again (see logs/ollama.log)")

    def load(self, context: int) -> None:
        http("POST", f"{OLLAMA}/api/generate", {"model": self.model, "keep_alive": -1, "options": {"num_ctx": context}})

    def memory(self) -> tuple[float | None, int | None]:
        models = http("GET", f"{OLLAMA}/api/ps").get("models", [])
        wanted = full_name(self.model)
        match = [m for m in models if wanted in (full_name(m.get("name", "")), full_name(m.get("model", "")))]
        entry = match[0] if match else (models[0] if len(models) == 1 else None)
        if not entry:
            return None, None
        size, vram = entry.get("size"), entry.get("size_vram")
        gb = size / 1024**3 if size else None
        gpu = round(100 * vram / size) if size and vram is not None else None
        return gb, gpu

    def ask(self, prompt: str, context: int, max_tokens: int, timeout: float = ANSWER_TIMEOUT) -> dict:
        body = {
            "model": self.model, "stream": False, "keep_alive": -1,
            "messages": [{"role": "user", "content": prompt}],
            "options": {"num_ctx": context, "num_predict": max_tokens, "temperature": 0},
        }
        if self.think:
            body["think"] = False
        started = time.monotonic()
        try:
            reply = http("POST", f"{OLLAMA}/api/chat", body, timeout=timeout)
        except urllib.error.HTTPError as error:
            detail = error.read().decode(errors="replace") if error.fp else ""
            if self.think and error.code == 400 and "think" in detail.lower():
                self.think = False
                return self.ask(prompt, context, max_tokens, timeout)
            raise RuntimeError(f"Ollama answered {error.code}: {detail[:200]}") from None
        count, duration = reply.get("eval_count"), reply.get("eval_duration")
        return {
            "seconds": time.monotonic() - started,
            "speed": count / (duration / 1e9) if count and duration else 0.0,
            "prompt_tokens": reply.get("prompt_eval_count") or 0,
        }


def document(chars: int) -> str:
    """Made-up German report text of about this many characters."""
    line = ("Abschnitt {n}: Am Standort {site} wurde die Prüfung der Anlage {n} abgeschlossen. "
            "Der Bericht nennt keine offenen Mängel; die nächste Wartung ist im {month} geplant.\n")
    sites = ["Berlin", "Hamburg", "München", "Köln", "Leipzig"]
    months = ["Januar", "März", "Mai", "Juli", "September", "November"]
    lines, size, n = [], 0, 0
    while size < chars:
        n += 1
        lines.append(line.format(n=n, site=sites[n % 5], month=months[n % 6]))
        size += len(lines[-1])
    return "".join(lines)


def ask_at_once(ollama: Ollama, slots: int, context: int, prompt_chars: int, max_tokens: int,
                timeout: float = ANSWER_TIMEOUT) -> tuple[float, float, int]:
    """`slots` questions at the same moment: (average seconds, total tokens
    per second, largest prompt in tokens). Background threads, so Control + C
    is not held up by answers still being written."""
    text = document(prompt_chars)
    results: list = [None] * slots

    def one(i: int) -> None:
        try:
            results[i] = ollama.ask(
                f"{text}\nFrage {i + 1}: Fasse in drei Sätzen zusammen, was dieser Bericht enthält.",
                context, max_tokens, timeout)
        except Exception as error:  # reported below
            results[i] = error

    threads = [threading.Thread(target=one, args=(i,), daemon=True) for i in range(slots)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    failed = [r for r in results if not isinstance(r, dict)]
    if failed:
        raise RuntimeError(str(failed[0]))
    return (sum(r["seconds"] for r in results) / slots, sum(r["speed"] for r in results),
            max(r["prompt_tokens"] for r in results))


def measure(ollama: Ollama, context: int, slots: int, prompt_chars: int, max_tokens: int,
            alone: float | None, timeout: float = ANSWER_TIMEOUT) -> Row:
    row = Row(context=context, slots=slots)
    if wait_until_quiet():
        row.notes.append("a colleague used it just before")
    ollama.restart(context, slots)
    swap_before = swap_used_mb(run(["sysctl", "vm.swapusage"]).stdout)
    ollama.load(context)
    ollama.ask("Hallo", context, 5)  # warm-up, so the first real answer isn't slower
    row.size_gb, row.gpu_percent = ollama.memory()
    row.seconds, row.tokens_per_second, tokens = ask_at_once(ollama, slots, context, prompt_chars, max_tokens, timeout)
    row.free_percent = free_percent(run(["memory_pressure", "-Q"]).stdout)
    swap_after = swap_used_mb(run(["sysctl", "vm.swapusage"]).stdout)
    if swap_before is not None and swap_after is not None:
        row.swap_growth_mb = max(0.0, swap_after - swap_before)
    if busy():
        row.notes.append("a colleague asked during the test")
    if tokens:
        row.notes.append(f"{tokens // 1000}K tokens per question")
    return judge(row, alone)


# --- report ---------------------------------------------------------------------------------

def table(rows: list[Row]) -> str:
    def fmt(value, pattern):
        return pattern.format(value) if value is not None else "?"

    lines = [f"{'context':>8} {'slots':>5} {'memory':>8} {'GPU':>5} {'free':>5} {'answer':>8} {'slower':>7}  result"]
    for r in rows:
        lines.append(
            f"{r.context // 1024:>7}K {r.slots:>5} {fmt(r.size_gb, '{:.1f} GB'):>8} {fmt(r.gpu_percent, '{}%'):>5} "
            f"{fmt(r.free_percent, '{}%'):>5} {fmt(r.seconds, '{:.1f} s'):>8} {fmt(r.slowdown, '{:.1f}x'):>7}  "
            f"{'ok' if r.ok else r.problem}" + "".join(f"; {n}" for n in r.notes)
        )
    return "\n".join(lines)


def put_back(ollama: Ollama, model: str) -> bool:
    """Ollama with its original settings. Can't be interrupted halfway."""
    previous = {number: signal.signal(number, signal.SIG_IGN) for number in STOP_SIGNALS}
    try:
        print("\nPutting Ollama back as it was ...", flush=True)
        try:
            ollama.restart(from_backup=True)
        except Exception as error:
            print(f"Could not restart Ollama ({error}). Run: cd ~/blueprint && bash scripts/setup_mac.sh")
            return False
        BACKUP.unlink(missing_ok=True)
        try:
            http("POST", f"{OLLAMA}/api/generate", {"model": model, "keep_alive": -1})
            print("Done: Ollama runs with its original settings again.")
        except Exception as error:
            print(f"Ollama runs with its original settings again, but loading {model} failed ({error}).")
            print("It loads with the first question; to check: bash scripts/check_system.sh")
        return True
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--slots", default="1,2,3,4,6")
    parser.add_argument("--contexts", default="131072,65536")
    parser.add_argument("--skip-long", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args()

    if sys.platform != "darwin" or not PLIST.exists():
        print("This check runs on the Mac, after the setup script (it needs the Ollama background service).")
        return 1
    if os.geteuid() == 0:
        print("Run it without sudo (Ollama runs as your user).")
        return 1
    env_text = ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.exists() else ""
    model = env_value(env_text, "MAIN_MODEL", "qwen4:35b-a3b-nvfp4")
    current_ctx = int(env_value(env_text, "NUM_CTX", str(DEFAULT_CTX)) or DEFAULT_CTX)
    current_budget = int(env_value(env_text, "TEXT_FULL_BUDGET_CHARS", str(DEFAULT_BUDGET)) or DEFAULT_BUDGET)
    slot_list = sorted({int(s) for s in args.slots.split(",") if s.strip().isdigit() and int(s) >= 1} | {1})
    contexts = sorted({int(c) for c in args.contexts.split(",") if c.strip().isdigit()}, reverse=True)
    ollama = Ollama(model)

    if BACKUP.exists():
        print("The last check did not finish; putting Ollama back from its saved settings first.")
        if not put_back(ollama, model):
            return 1
    if run(["launchctl", "print", f"gui/{os.getuid()}/{LABEL}"]).returncode != 0:
        print("Ollama's background service is not running. Run: cd ~/blueprint && bash scripts/setup_mac.sh")
        return 1

    print(f"Model: {model}\nSlots to try: {slot_list}   Context sizes: {[c // 1024 for c in contexts]}K")
    print("The assistant is unavailable while this runs (about 30 to 60 minutes).")
    if busy():
        print("Someone is asking a question right now. Try again when nobody is using it.")
        return 1
    if not args.yes and input("Start? Type yes: ").strip().lower() != "yes":
        print("Nothing was changed.")
        return 0

    shutil.copy2(PLIST, BACKUP)
    for number in STOP_SIGNALS[1:]:  # Terminal closed, connection lost, kill
        signal.signal(number, _on_signal)
    rows: list[Row] = []
    best: Row | None = None
    try:
        for context in contexts:
            alone = None
            for slots in slot_list:
                print(f"\n{context // 1024}K context, {slots} slot(s) ...", flush=True)
                try:
                    row = measure(ollama, context, slots, prompt_chars=12000, max_tokens=200, alone=alone)
                except Exception as error:  # a setting that can't even load is a result too
                    row = Row(context=context, slots=slots, problem=f"failed: {error}")
                rows.append(row)
                print(table([row]).splitlines()[1], flush=True)
                if slots == 1 and row.seconds:
                    alone = row.seconds
                if not row.ok:
                    break  # more slots only need more

        best = recommend(rows)
        for _ in range(MAX_LONG_CHECKS if not args.skip_long else 0):
            if best is None:
                break
            # Worst case: every slot holds a document as long as the pipeline
            # ever sends in full, all at the same time.
            chars = int(budget_for(best.context, current_budget, current_ctx) * 0.9)
            print(f"\nLong-document check: {best.slots} slot(s), each with {chars // 1000}K characters at once ...",
                  flush=True)
            try:
                long_row = measure(ollama, best.context, best.slots, prompt_chars=chars, max_tokens=50,
                                   alone=None, timeout=LONG_TIMEOUT)
            except Exception as error:
                long_row = Row(context=best.context, slots=best.slots, problem=f"failed: {error}")
            long_row.notes.append("long documents in every slot")
            rows.append(long_row)
            print(table([long_row]).splitlines()[1], flush=True)
            if long_row.ok:
                break
            best.problem = "failed the long-document check"
            best = recommend(rows)
        else:
            if not args.skip_long:
                best = None  # nothing held up with long documents within the tries
    except (KeyboardInterrupt, _Stop):
        put_back(ollama, model)
        print("Stopped. Nothing else was changed.")
        return 1
    except BaseException:
        put_back(ollama, model)
        raise
    put_back(ollama, model)

    current = (f"OLLAMA_NUM_PARALLEL={env_value(env_text, 'OLLAMA_NUM_PARALLEL', '1')}, "
               f"NUM_CTX={current_ctx}, TEXT_FULL_BUDGET_CHARS={current_budget}")
    report = [
        f"Parallel check {time.strftime('%Y-%m-%d %H:%M')}, model {model}",
        f"Now in .env: {current}",
        "",
        table(rows),
        "",
        "memory = what the model takes incl. working memory for all slots; GPU = share on the GPU (must be 100%);",
        f"free = memory left for macOS (at least {MIN_FREE_PERCENT}%); answer = average seconds per answer when all "
        f"slots ask at once; slower = compared with one answer alone (at most {MAX_SLOWDOWN}x, and less than "
        "waiting in line).",
        "",
    ]
    if best:
        budget = budget_for(best.context, current_budget, current_ctx)
        report += [
            f"Recommendation: {best.slots} question(s) at the same time with a {best.context // 1024}K context.",
            f"  .env: OLLAMA_NUM_PARALLEL={best.slots}  NUM_CTX={best.context}  TEXT_FULL_BUDGET_CHARS={budget}",
        ]
    else:
        report.append("Recommendation: keep the current settings (no tested setting passed).")
    text = "\n".join(report)
    print("\n" + text)
    LOG_FILE.parent.mkdir(exist_ok=True)
    LOG_FILE.write_text(text + "\n", encoding="utf-8")
    print(f"\nSaved to {LOG_FILE}")

    if best and args.apply and ENV_FILE.exists():
        saved = ROOT / f".env.before-parallel-check-{time.strftime('%Y%m%d-%H%M')}"
        shutil.copy2(ENV_FILE, saved)
        new = set_env_value(env_text, "OLLAMA_NUM_PARALLEL", str(best.slots))
        new = set_env_value(new, "NUM_CTX", str(best.context))
        new = set_env_value(new, "TEXT_FULL_BUDGET_CHARS", str(budget_for(best.context, current_budget, current_ctx)))
        ENV_FILE.write_text(new, encoding="utf-8")
        print(f"\n.env updated (old version saved as {saved.name}). Make it permanent with:")
        print("  cd ~/blueprint && bash scripts/setup_mac.sh")
        print(f"To go back: cp {saved.name} .env && bash scripts/setup_mac.sh")
    elif best and args.apply:
        print("\nThere is no .env to change; create it first (SETUP.md).")
    elif best:
        print("\nTo use it: put those three values into .env (open -e ~/blueprint/.env), then run the setup script.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
