"""Chat memory: the whole open chat goes along, inside a budget (0.4.3)."""

import asyncio
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "openwebui"))

from chat_memory import format_history  # noqa: E402

NOW = time.mktime((2026, 12, 8, 15, 0, 0, 0, 0, -1))


def _chat(pairs: int, answer_len: int = 50) -> list[dict]:
    out = []
    for i in range(pairs):
        out.append({"role": "user", "content": f"Frage {i}: wer ist Frau Beispiel{i}?", "time": NOW - 3600 * 5 + i * 60})
        out.append({"role": "assistant", "content": f"Antwort {i} " + "x" * answer_len, "time": NOW - 3600 * 5 + i * 60 + 30})
    return out


def test_first_question_of_a_long_chat_is_still_there():
    text = format_history(_chat(40), now=NOW, budget=24000, recent=6)
    assert "Frage 0: wer ist Frau Beispiel0?" in text
    assert "Frage 39" in text
    assert "not shown" not in text


def test_the_old_six_message_window_is_gone():
    text = format_history(_chat(10), now=NOW, budget=24000, recent=6)
    assert all(f"Frage {i}:" in text for i in range(10))


def test_times_and_current_time_are_given():
    text = format_history(_chat(1), now=NOW, budget=24000, recent=6)
    first = text.splitlines()[0]
    assert first.startswith("Current date and time: Tuesday, 08.12.2026 15:00")
    assert "[10:00] User: Frage 0" in text


def test_other_days_show_the_date():
    chat = [{"role": "user", "content": "gestern", "time": NOW - 86400}]
    assert "[07.12. 15:00] User: gestern" in format_history(chat, now=NOW, budget=24000, recent=6)


def test_without_times_still_works():
    text = format_history([{"role": "user", "content": "Hallo"}], now=NOW, budget=24000, recent=6)
    assert text.splitlines()[1] == "User: Hallo"


def test_over_budget_drops_old_answers_before_questions():
    text = format_history(_chat(60, answer_len=2000), now=NOW, budget=8000, recent=6)
    assert "Frage 0:" in text
    assert "Antwort 0 " not in text
    assert "Antwort 59 " in text
    assert "earlier messages of this chat are not shown" in text
    assert len(text) < 8000 + 500


def test_far_over_budget_drops_oldest_questions_too():
    text = format_history(_chat(300), now=NOW, budget=3000, recent=6)
    assert "Frage 299" in text
    assert "Frage 0:" not in text
    assert "not shown" in text


def test_recent_messages_are_kept_long_older_ones_shortened():
    chat = [{"role": "user", "content": "A" * 2500}, {"role": "assistant", "content": "B" * 2500}] * 5
    lines = format_history(chat, now=NOW, budget=100000, recent=2).splitlines()
    assert len(lines[-1]) > 2500 and len(lines[1]) < 1600


def test_empty_chat():
    assert "first message" in format_history([], now=NOW, budget=24000, recent=6)


def test_function_sends_the_whole_chat_with_times():
    from pipe_function import history_from

    body = {"messages": []}
    for i in range(30):
        body["messages"] += [{"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": f"a{i}"}]
    body["messages"].append({"role": "user", "content": "now"})
    history = history_from(body, times={("user", "q0"): [1234.0]})
    assert len(history) == 60
    assert history[0] == {"role": "user", "content": "q0", "time": 1234.0}
    assert "time" not in history[1]


def test_message_times_from_open_webui_store(monkeypatch):
    from pipe_function import message_times

    class _Chats:
        @staticmethod
        async def get_chat_by_id(chat_id):
            return types.SimpleNamespace(chat={"history": {"messages": {
                "1": {"role": "user", "content": "Ich heiße Toni", "timestamp": 1700000000},
                "2": {"role": "assistant", "content": "Hallo Toni\n\n<details>\n<summary>x\n\ny\n\n</details>", "timestamp": 1700000005},
            }}})

    fake = types.ModuleType("open_webui.models.chats")
    fake.Chats = _Chats
    monkeypatch.setitem(sys.modules, "open_webui", types.ModuleType("open_webui"))
    monkeypatch.setitem(sys.modules, "open_webui.models", types.ModuleType("open_webui.models"))
    monkeypatch.setitem(sys.modules, "open_webui.models.chats", fake)
    times = asyncio.run(message_times("abc"))
    assert times == {("user", "Ich heiße Toni"): [1700000000], ("assistant", "Hallo Toni"): [1700000005]}


def test_message_times_never_breaks_a_question():
    from pipe_function import message_times

    assert asyncio.run(message_times(None)) == {}
    assert asyncio.run(message_times("chat-without-open-webui")) == {}


# --- compaction (0.4.4) -------------------------------------------------------------------------

import compaction  # noqa: E402
import llm  # noqa: E402
from chat_memory import fingerprint, messages_of, needs_summary  # noqa: E402


def _summary_for(history, covered, text="- Toni asked about invoice R-17, total 512,40 EUR"):
    return {"covered": covered, "fingerprint": fingerprint(messages_of(history)[:covered]), "text": text}


def test_summary_replaces_the_old_part_and_questions_stay_listed():
    chat = _chat(60, answer_len=2000)
    text = format_history(chat, now=NOW, budget=20000, recent=6, summary=_summary_for(chat, 100))
    assert "Summary of the first 100 messages" in text and "R-17" in text
    assert "Frage 0: wer ist Frau Beispiel0?" in text
    assert "Antwort 55 " in text and "Antwort 10 " not in text
    assert "not shown" not in text
    assert len(text) < 20000 + 500


def test_summary_is_not_used_while_the_chat_still_fits():
    chat = _chat(5)
    text = format_history(chat, now=NOW, budget=48000, recent=6, summary=_summary_for(chat, 4))
    assert "Summary" not in text and "Antwort 0 " in text


def test_summary_of_an_edited_chat_is_ignored():
    chat = _chat(60, answer_len=2000)
    summary = _summary_for(chat, 100)
    chat[3] = {**chat[3], "content": "edited answer"}
    text = format_history(chat, now=NOW, budget=20000, recent=6, summary=summary)
    assert "Summary" not in text and "not shown" in text


def test_needs_summary_only_for_long_chats():
    assert needs_summary(_chat(3), None, budget=12000, recent=6) == 0
    long_chat = _chat(30, answer_len=1500)
    assert needs_summary(long_chat, None, budget=12000, recent=6) == 54
    assert needs_summary(long_chat, _summary_for(long_chat, 54), budget=12000, recent=6) == 0


def test_next_summary_builds_on_the_previous_one(monkeypatch):
    sent = {}

    def fake_chat(model, messages, **kwargs):
        sent["user"], sent["kwargs"] = messages[-1]["content"], kwargs
        return "- notes"

    monkeypatch.setattr(llm, "chat", fake_chat)
    chat = _chat(40)
    out = compaction.summarise("m", chat, _summary_for(chat, 40, "- old notes"), 70)
    assert "- old notes" in sent["user"] and "Frage 20:" in sent["user"] and "Frage 19:" not in sent["user"]
    assert sent["kwargs"]["profile"] == "exact" and sent["kwargs"]["thinking"] == "off"
    assert out["covered"] == 70 and out["text"] == "- notes"
    assert out["fingerprint"] == fingerprint(messages_of(chat)[:70])


def test_background_summary_waits_until_idle_and_is_stored(tmp_path, monkeypatch):
    monkeypatch.setattr(compaction.config, "MEMORY_DIR", tmp_path)
    monkeypatch.setattr(llm, "chat", lambda model, messages, **kw: "- notes")
    monkeypatch.setattr(compaction.time, "sleep", lambda s: busy.pop())
    busy = [0, 1]  # busy once, then idle
    chat = _chat(30, answer_len=1500)
    compaction._work("chat-a", "m", chat, lambda: busy[-1] if busy else 0)
    stored = compaction.load("chat-a")
    assert stored["covered"] == needs_summary(chat, None) and stored["text"] == "- notes"
    assert compaction.load("chat-b") is None
    assert compaction.remove(["chat-a"]) == 1 and compaction.load("chat-a") is None


def test_a_failing_summary_never_breaks_anything(tmp_path, monkeypatch):
    monkeypatch.setattr(compaction.config, "MEMORY_DIR", tmp_path)

    def broken(*a, **k):
        raise llm.ModelError("down")

    monkeypatch.setattr(llm, "chat", broken)
    compaction._work("chat-a", "m", _chat(30, answer_len=1500), lambda: 0)
    assert compaction.load("chat-a") is None and not compaction._running


def test_a_very_long_chat_still_fits_one_summary_call(monkeypatch):
    sent = {}
    monkeypatch.setattr(llm, "chat", lambda model, messages, **kw: sent.setdefault("user", messages[-1]["content"]) and "- n")
    chat = _chat(400, answer_len=3000)
    compaction.summarise("m", chat, None, 790)
    assert len(sent["user"]) < compaction.CHUNK_TOTAL_CHARS + 400 * 2 * 30 and "Frage 394:" in sent["user"]
