"""
Tests the AI models with the sample documents and known answers.

  uv run python scripts/model_check.py                 both models, thinking off
  uv run python scripts/model_check.py --model main    only the main model
  uv run python scripts/model_check.py --thinking low  with thinking (slower)

The pipeline service must be running (scripts/setup_mac.sh starts it). The
script uploads the files in samples/ and asks questions in German and
English whose correct answers are known. For every answer it checks:

  number    is the right number in the answer?
  language  is the answer in the language of the question?
  document  did it use the right document?

At the end it prints a score and the time per answer for each model, and
which model did better. Results are saved to logs/model_check.txt, and
every run is added to logs/model_check_history.txt for comparison.
SETTINGS.md explains how to make the better model the default.
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from language import detect_language  # noqa: E402

SAMPLES = ROOT / "samples"
STOCK, INVOICE, CONTRACT = "lager_beispiel.csv", "rechnung_beispiel.pdf", "vertrag_beispiel.pdf"

# (chat, question, any of these must appear, expected language, expected document, expected action)
CASES = [
    ("stock", "Wie viele Stück sind insgesamt auf Lager?", ["4.885", "4885"], "de", STOCK, None),
    ("stock", "How many units are in the Hamburg warehouse?", ["2,710", "2.710", "2710"], "en", STOCK, None),
    ("stock", "Welchen Gesamtwert hat der Bestand (Menge mal Einzelpreis)?", ["27.582,20", "27582,20", "27.582,2"], "de", STOCK, None),
    ("stock", "Give me the Hamburg rows as an Excel file.", ["export"], "en", STOCK, None),
    ("papers", "What is the net total of the invoice?", ["2,023.20", "2.023,20", "2023.20", "2023,20"], "en", INVOICE, None),
    ("papers", "Wie lang ist die Kündigungsfrist?", ["drei Monate", "3 Monate"], "de", CONTRACT, None),
    ("papers", "What discount do we get if we pay early?", ["2 %", "2%"], "en", CONTRACT, None),
    ("papers", "Welche Lieferfrist gilt?", ["zehn Werktage", "10 Werktage"], "de", CONTRACT, None),
    ("papers", "Hello! What can you do?", [], "en", None, "chat"),
]
UPLOADS = {"stock": [STOCK], "papers": [INVOICE, CONTRACT]}


def upload(api: str, chat_id: str, name: str, run: str) -> None:
    with open(SAMPLES / name, "rb") as f:
        r = requests.post(
            f"{api}/ingest",
            files={"file": (name, f)},
            data={"source_id": f"model_check_{name}", "chat_id": chat_id, "language": "en"},
            timeout=1800,
        )
    if r.status_code != 200:
        raise SystemExit(f"Upload of {name} failed: {r.status_code} {r.text[:300]}")


def check(case, reply: dict) -> list[str]:
    _, question, expected, language, document, action = case
    answer = reply.get("answer", "")
    problems = []
    if expected == ["export"]:
        if not reply.get("export"):
            problems.append("no download file")
    elif expected and not any(e in answer for e in expected):
        problems.append(f"number/words missing (expected {expected[0]})")
    if detect_language(answer) != language:
        problems.append(f"wrong language (expected {language})")
    if document and document not in reply.get("documents", []):
        problems.append(f"wrong document {reply.get('documents')}")
    if action and reply.get("action") != action:
        problems.append(f"action {reply.get('action')} instead of {action}")
    return problems


def run_model(api: str, model: str, thinking: str, out: list[str]) -> tuple[int, float]:
    run = uuid.uuid4().hex[:8]
    chats = {name: f"model_check_{run}_{name}" for name in UPLOADS}
    for chat, files in UPLOADS.items():
        for name in files:
            upload(api, chats[chat], name, run)

    passed, times = 0, []
    history: dict[str, list[dict]] = {name: [] for name in UPLOADS}
    for case in CASES:
        chat, question = case[0], case[1]
        started = time.monotonic()
        try:
            r = requests.post(
                f"{api}/query",
                json={"question": question, "chat_id": chats[chat], "history": history[chat][-6:],
                      "model": model, "thinking": thinking},
                timeout=1800,
            )
            reply = r.json() if r.status_code == 200 else {"answer": f"HTTP {r.status_code}: {r.text[:200]}"}
        except requests.RequestException as e:
            reply = {"answer": f"request failed: {e}"}
        seconds = time.monotonic() - started
        times.append(seconds)
        history[chat] += [{"role": "user", "content": question}, {"role": "assistant", "content": reply.get("answer", "")}]
        problems = check(case, reply)
        passed += not problems
        status = "OK  " if not problems else "FAIL"
        out.append(f"  {status} {seconds:6.1f}s  {question}")
        out.append("         " + reply.get("answer", "").replace("\n", " ")[:300])
        if problems:
            out.append("         problem: " + "; ".join(problems))
        print("\n".join(out[-3 if problems else -2:]), flush=True)
    return passed, sum(times) / len(times)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", default="http://127.0.0.1:8080")
    parser.add_argument("--model", choices=["main", "fallback", "both"], default="both")
    parser.add_argument("--thinking", choices=["off", "low", "high"], default="off")
    args = parser.parse_args()

    try:
        health = requests.get(f"{args.api}/health", timeout=10).json()
    except requests.RequestException:
        print(f"The pipeline service does not answer at {args.api}. Start it first (TROUBLESHOOTING.md).")
        return 1

    keys = ["main", "fallback"] if args.model == "both" else [args.model]
    keys = [k for k in keys if k in health["models"]]
    out: list[str] = [f"Model check {time.strftime('%Y-%m-%d %H:%M')}, thinking {args.thinking}"]
    scores = {}
    for key in keys:
        info = health["models"][key]
        if not info["installed"]:
            line = f"\n{key}: {info['name']} is not installed (ollama pull {info['name']}), skipped."
            print(line)
            out.append(line)
            continue
        header = f"\n{key}: {info['name']}  (the first answer is slow while the model loads)"
        print(header, flush=True)
        out.append(header)
        passed, average = run_model(args.api, key, args.thinking, out)
        scores[key] = (info["name"], passed, average)
        line = f"  score {passed}/{len(CASES)}, average {average:.1f}s per answer"
        print(line)
        out.append(line)

    if len(scores) == 2:
        (m, mp, ma), (f, fp, fa) = scores["main"], scores["fallback"]
        if mp > fp or (mp == fp and ma <= fa):
            verdict = f"\nBetter: {m} (main). Keep the default."
        else:
            verdict = f"\nBetter: {f} (fallback). To make it the default, swap MAIN_MODEL and FALLBACK_MODEL in .env (SETTINGS.md)."
        print(verdict)
        out.append(verdict)
    log = ROOT / "logs" / "model_check.txt"
    log.parent.mkdir(exist_ok=True)
    log.write_text("\n".join(out) + "\n", encoding="utf-8")
    with open(log.parent / "model_check_history.txt", "a", encoding="utf-8") as history:
        history.write("\n".join(out) + "\n\n")
    print(f"\nSaved to {log}")
    return 0 if all(p == len(CASES) for _, p, _ in scores.values()) else 2


if __name__ == "__main__":
    sys.exit(main())
