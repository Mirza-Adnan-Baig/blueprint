"""
Measures how fast the model reads and writes on this Mac, to set the chat
memory sizes from real numbers instead of guesses.

Every question sends text to the model: the chat so far, document parts,
instructions. The model first reads all of it ("prefill"), then writes.
Reading speed decides how long a user waits before the first word, so it
decides how much chat history can go along with each step.

What it does (about 5 to 10 minutes, the assistant keeps working, the
script waits while someone's question is answered):

  - sends made-up German text of 2K, 8K, 16K, 32K and 64K tokens and reads
    Ollama's own timings: tokens read per second, tokens written per
    second, seconds until the first word
  - sends the 16K text a second time to see whether Ollama reuses what it
    already read (then a repeated start of a prompt is almost free)
  - prints what the history settings cost per question, and suggests
    HISTORY_BUDGET_CHARS and HISTORY_ROUTER_CHARS for a target wait

    cd ~/blueprint && ~/.local/bin/uv run python scripts/speed_check.py

Options:
    --sizes 2000,8000,16000,32000,65000   prompt sizes in tokens
    --target 8                            seconds of reading allowed for history per question

Results are saved to logs/speed_check.txt. Nothing is changed.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import config  # noqa: E402
from parallel_check import document, http, wait_until_quiet  # noqa: E402

LOG_FILE = Path(__file__).resolve().parent.parent / "logs" / "speed_check.txt"
CHARS_PER_TOKEN = 4  # German text with this tokenizer, checked against prompt_eval_count below


def ask(prompt: str, max_tokens: int = 64) -> dict:
    reply = http("POST", f"{config.OLLAMA_HOST}/api/chat", {
        "model": config.MAIN_MODEL,
        "messages": [
            {"role": "system", "content": "Answer in one short German sentence."},
            {"role": "user", "content": prompt + "\n\nWie viele Abschnitte nennt der Bericht ungefähr?"},
        ],
        "stream": False,
        "keep_alive": -1,
        "think": False,
        "options": {"num_ctx": config.NUM_CTX, "num_predict": max_tokens, "temperature": 0},
    }, timeout=1800)
    read = reply.get("prompt_eval_count") or 0
    read_s = (reply.get("prompt_eval_duration") or 0) / 1e9
    wrote = reply.get("eval_count") or 0
    wrote_s = (reply.get("eval_duration") or 0) / 1e9
    return {
        "read": read,
        "read_s": read_s,
        "read_per_s": read / read_s if read_s else 0.0,
        "write_per_s": wrote / wrote_s if wrote_s else 0.0,
        "first_word_s": read_s + (reply.get("load_duration") or 0) / 1e9,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sizes", default="2000,8000,16000,32000,65000")
    parser.add_argument("--target", type=float, default=8.0)
    args = parser.parse_args()
    sizes = [int(s) for s in args.sizes.split(",") if s.strip()]

    out = [f"speed_check {time.strftime('%Y-%m-%d %H:%M')}  model {config.MAIN_MODEL}  context {config.NUM_CTX}"]
    print(out[0])
    print("loading the model ...", flush=True)
    ask("Hallo", max_tokens=4)

    rows = []
    for tokens in sizes:
        if tokens * 1.1 > config.NUM_CTX:
            continue
        wait_until_quiet()
        # A different first line each time, so nothing is reused between sizes.
        prompt = f"Bericht Nummer {time.time_ns()}\n" + document(tokens * CHARS_PER_TOKEN)
        r = ask(prompt)
        r["tokens"] = tokens
        r["chars_per_token"] = len(prompt) / r["read"] if r["read"] else 0
        rows.append(r)
        line = (f"{tokens:>7} tokens: read {r['read_per_s']:7.0f}/s, write {r['write_per_s']:5.1f}/s, "
                f"first word after {r['first_word_s']:6.1f}s  ({r['chars_per_token']:.1f} characters per token)")
        print(line, flush=True)
        out.append(line)
        if tokens == 16000:
            wait_until_quiet()
            again = ask(prompt)
            reuse = again["read"] < r["read"] * 0.5 or again["read_s"] < r["read_s"] * 0.3
            line = (f"  same 16K text again: first word after {again['first_word_s']:.1f}s -> "
                    + ("Ollama reuses what it read (repeated prompt starts are cheap)" if reuse else "no reuse"))
            print(line, flush=True)
            out.append(line)

    if not rows:
        print("No size fits into NUM_CTX.")
        return 1
    speed = min(r["read_per_s"] for r in rows if r["read_per_s"]) or 1.0
    chars = sum(r["chars_per_token"] for r in rows) / len(rows) or CHARS_PER_TOKEN

    def cost(budget_chars: int) -> float:
        return budget_chars / chars / speed

    lines = [
        "",
        f"Slowest reading speed: {speed:.0f} tokens per second.",
        f"Current settings: HISTORY_ROUTER_CHARS={config.HISTORY_ROUTER_CHARS} is read twice per table question "
        f"(choosing, code) = up to {2 * cost(config.HISTORY_ROUTER_CHARS):.1f}s; "
        f"HISTORY_BUDGET_CHARS={config.HISTORY_BUDGET_CHARS} once for text and chat answers = up to "
        f"{cost(config.HISTORY_BUDGET_CHARS):.1f}s.",
    ]
    router = int(args.target / 2 * speed * chars / 1000) * 1000
    full = int(args.target * speed * chars / 1000) * 1000
    lines.append(
        f"For at most {args.target:.0f}s of history reading per question: "
        f"HISTORY_ROUTER_CHARS={max(4000, min(router, 24000))} HISTORY_BUDGET_CHARS={max(12000, min(full, 96000))}"
    )
    lines.append("Long chats are summarised in the background, so these limits are reached rarely (SETTINGS.md).")
    for line in lines:
        print(line)
    out += lines
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOG_FILE.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"\nSaved to {LOG_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
