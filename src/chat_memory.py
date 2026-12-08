"""
What the model sees of the chat so far.

The model has no memory of its own: with every question it gets the
earlier messages of the open chat again, as text. Until 0.4.3 that was the
last 6 messages, cut to 800 characters each, so after three questions the
first one was gone, and the model told users it had "no access to earlier
conversations" about something said in the same chat ten minutes before.

Now the whole chat goes along, inside a budget that depends on the step
(config.py, HISTORY_BUDGET_CHARS for answers, HISTORY_ROUTER_CHARS for
choosing documents and writing table code):

  - the newest HISTORY_MESSAGES messages almost whole (up to 3000 characters)
  - older messages shortened to 1500 characters
  - if that does not fit and the chat has a summary (compaction.py), the
    summarised part is replaced by the summary plus the list of questions
    asked in it, with their times
  - without a summary: the oldest answers go first, then the newest
    messages are cut to 800 characters, then the oldest questions go, and
    a line says how many messages are not shown

Messages carry the time they were sent ("[10:33]", or "[05.12. 10:33]" for
another day) when Open WebUI knows it, and the first line gives the current
time, so "what did we talk about at 10:33?" can be answered.
"""

from __future__ import annotations

import hashlib
import time

import config

RECENT_CHARS = 3000
OLDER_CHARS = 1500
SQUEEZED_RECENT_CHARS = 800
LISTED_QUESTION_CHARS = 200
_LINE = 20  # role and time stamp

_WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rstrip() + " ..."


def _stamp(timestamp, today: time.struct_time) -> str:
    if not timestamp:
        return ""
    try:
        moment = time.localtime(float(timestamp))
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    if moment.tm_year == today.tm_year and moment.tm_yday == today.tm_yday:
        return time.strftime("[%H:%M] ", moment)
    return time.strftime("[%d.%m. %H:%M] ", moment)


def now_line(now: float | None = None) -> str:
    moment = time.localtime(now if now is not None else time.time())
    return f"Current date and time: {_WEEKDAYS[moment.tm_wday]}, {time.strftime('%d.%m.%Y %H:%M', moment)}"


def messages_of(history: list[dict]) -> list[dict]:
    """The chat as {user, text, time}, empty messages left out."""
    out = []
    for m in history:
        text = " ".join(str(m.get("content", "")).split())
        if text:
            out.append({"user": m.get("role") == "user", "text": text, "time": m.get("time")})
    return out


def fingerprint(messages: list[dict]) -> str:
    """Identifies the start of a chat, so a summary is never used for an
    edited or branched chat."""
    digest = hashlib.sha256()
    for m in messages:
        digest.update(("U" if m["user"] else "A").encode())
        digest.update(m["text"][:500].encode("utf-8", "replace"))
        digest.update(b"\x00")
    return digest.hexdigest()[:32]


def valid_summary(messages: list[dict], summary: dict | None) -> dict | None:
    if not summary or not summary.get("text"):
        return None
    covered = summary.get("covered", 0)
    if not 0 < covered <= len(messages) or fingerprint(messages[:covered]) != summary.get("fingerprint"):
        return None
    return summary


def _shortened(messages: list[dict], recent: int) -> list[dict]:
    split = max(0, len(messages) - max(recent, 0))
    return [
        {**m, "text": _cut(m["text"], OLDER_CHARS if i < split else RECENT_CHARS), "recent": i >= split}
        for i, m in enumerate(messages)
    ]


def _size(messages: list[dict]) -> int:
    return sum(len(m["text"]) + _LINE for m in messages)


def needs_summary(history: list[dict], summary: dict | None = None,
                  budget: int | None = None, recent: int | None = None) -> int:
    """How many messages a new summary should cover, or 0 if none is needed
    yet: when the part after the current summary is past COMPACT_AT of the
    budget. The newest messages stay out of it."""
    budget = config.HISTORY_ROUTER_CHARS if budget is None else budget
    recent = config.HISTORY_MESSAGES if recent is None else recent
    messages = messages_of(history)
    current = valid_summary(messages, summary)
    done = current["covered"] if current else 0
    rest = _shortened(messages, recent)[done:]
    target = len(messages) - max(recent, 0)
    if target - done < 2 or _size(rest) <= config.COMPACT_AT * budget:
        return 0
    return target


def format_history(history: list[dict], now: float | None = None, budget: int | None = None,
                   recent: int | None = None, summary: dict | None = None) -> str:
    """The chat so far as plain lines for the prompt, newest last."""
    budget = config.HISTORY_BUDGET_CHARS if budget is None else budget
    recent = config.HISTORY_MESSAGES if recent is None else recent
    today = time.localtime(now if now is not None else time.time())

    messages = messages_of(history)
    shown = _shortened(messages, recent)
    head: list[str] = []
    dropped = 0

    summary = valid_summary(messages, summary) if _size(shown) > budget else None
    if summary:
        covered = summary["covered"]
        shown = shown[covered:]
        text = _cut(" ".join(summary["text"].split()), config.SUMMARY_MAX_CHARS)
        questions = [
            f"- {_stamp(m['time'], today)}{_cut(m['text'], LISTED_QUESTION_CHARS)}"
            for m in messages[:covered] if m["user"]
        ]
        room = budget - _size(shown) - len(text) - 200
        listed: list[str] = []
        for line in reversed(questions):
            if room - len(line) - 1 < 0:
                break
            listed.insert(0, line)
            room -= len(line) + 1
        head.append(f"Summary of the first {covered} messages of this chat: {text}")
        if listed:
            note = f" ({len(questions) - len(listed)} older ones not listed)" if len(listed) < len(questions) else ""
            head.append(f"Questions the user asked in that part{note}:")
            head += listed
        head.append("The later messages follow word for word:")
    else:
        while _size(shown) > budget and any(not m["user"] and not m["recent"] for m in shown):
            shown.remove(next(m for m in shown if not m["user"] and not m["recent"]))
            dropped += 1
        if _size(shown) > budget:
            for m in shown:
                if m["recent"]:
                    m["text"] = _cut(m["text"], SQUEEZED_RECENT_CHARS)
        while _size(shown) > budget and shown and not shown[0]["recent"]:
            shown.pop(0)
            dropped += 1

    lines = [now_line(now)] + head
    if dropped:
        lines.append(f"({dropped} earlier messages of this chat are not shown here.)")
    if not messages:
        lines.append("(This is the first message of the chat.)")
    for m in shown:
        role = "User" if m["user"] else "Assistant"
        lines.append(f"{_stamp(m['time'], today)}{role}: {m['text']}")
    return "\n".join(lines)
