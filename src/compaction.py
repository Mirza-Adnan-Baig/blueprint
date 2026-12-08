"""
Compaction: long chats get a running summary, like a person taking notes.

When the part of a chat that is not summarised yet grows past COMPACT_AT of
HISTORY_ROUTER_CHARS (chat_memory.needs_summary), a background thread
writes a summary of everything except the newest messages. It starts only
when no question is being answered, so nobody waits for it, and only one
summary is written at a time. The next summary builds on the previous one
(old summary + the messages since), so the work stays small however long
the chat gets.

The summary is stored per chat in MEMORY_DIR (one small JSON file, named
by a hash of the chat id) together with a fingerprint of the messages it
covers. If a user edits an earlier message or continues from another
branch, the fingerprint no longer matches and the summary is not used
(chat_memory.valid_summary); a new one is written later.

Deleted with the chat's other data by scripts/cleanup_old.py.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from typing import Callable

import config
import llm
import prompts
from chat_memory import fingerprint, messages_of, needs_summary, valid_summary

logger = logging.getLogger("pipeline")

WAIT_FOR_IDLE_SECONDS = 900
CHUNK_MESSAGE_CHARS = 2500
CHUNK_TOTAL_CHARS = 80000  # about 20000 tokens per summary call
SUMMARY_TOKENS = 2048

_one_at_a_time = threading.Lock()
_running: set[str] = set()
_running_lock = threading.Lock()


def _file(chat_id: str):
    return config.MEMORY_DIR / (hashlib.sha256(chat_id.encode("utf-8")).hexdigest()[:32] + ".json")


def load(chat_id: str | None) -> dict | None:
    if not chat_id:
        return None
    try:
        return json.loads(_file(chat_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _save(chat_id: str, summary: dict) -> None:
    path = _file(chat_id)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def summarise(model: str, history: list[dict], previous: dict | None, target: int) -> dict:
    """Summary of the first `target` messages, built on `previous` if it fits."""
    messages = messages_of(history)
    previous = valid_summary(messages, previous)
    start = previous["covered"] if previous and previous["covered"] <= target else 0
    part = messages[start:target]
    each = max(100, min(CHUNK_MESSAGE_CHARS, CHUNK_TOTAL_CHARS // max(len(part), 1)))
    lines = []
    for m in part:
        text = m["text"] if len(m["text"]) <= each else m["text"][:each] + " ..."
        lines.append(f"{'User' if m['user'] else 'Assistant'}: {text}")
    user = prompts.summary_user(previous["text"] if start else "", "\n".join(lines), config.SUMMARY_MAX_CHARS)
    text = llm.chat(
        model,
        [{"role": "system", "content": prompts.SUMMARY}, {"role": "user", "content": user}],
        thinking="off",
        profile="exact",
        max_tokens=SUMMARY_TOKENS,
    )
    return {"covered": target, "fingerprint": fingerprint(messages[:target]), "text": text.strip(), "made": time.time()}


def _work(chat_id: str, model: str, history: list[dict], busy: Callable[[], int]) -> None:
    try:
        deadline = time.monotonic() + WAIT_FOR_IDLE_SECONDS
        with _one_at_a_time:
            while busy() > 0:
                if time.monotonic() > deadline:
                    return
                time.sleep(1)
            previous = load(chat_id)
            target = needs_summary(history, previous)
            if not target:
                return
            started = time.monotonic()
            summary = summarise(model, history, previous, target)
            if summary["text"]:
                _save(chat_id, summary)
                logger.info("chat memory: summarised %d messages in %.1fs", target, time.monotonic() - started)
    except Exception:
        logger.exception("chat memory: summary failed (the chat works anyway)")
    finally:
        with _running_lock:
            _running.discard(chat_id)


def maybe_start(chat_id: str | None, model: str, history: list[dict], busy: Callable[[], int]) -> bool:
    """Start a summary in the background if this chat needs one."""
    if not chat_id or not needs_summary(history, load(chat_id)):
        return False
    with _running_lock:
        if chat_id in _running:
            return False
        _running.add(chat_id)
    threading.Thread(target=_work, args=(chat_id, model, list(history), busy), daemon=True).start()
    return True


def remove(chat_ids) -> int:
    removed = 0
    for chat_id in chat_ids:
        try:
            _file(chat_id).unlink()
            removed += 1
        except OSError:
            pass
    return removed


def remove_older_than(cutoff: float) -> int:
    """Summaries not updated since `cutoff` (their chat is old or gone)."""
    removed = 0
    for path in config.MEMORY_DIR.glob("*.json"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            pass
    return removed
