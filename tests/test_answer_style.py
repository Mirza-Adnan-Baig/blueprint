"""
Tests for how answers look: no long dashes or emojis, file notes folded
under the answer, and the logic of scripts/parallel_check.py (the parts
that don't need a Mac). Offline, like the other tests.

Run:  uv run pytest -q
"""

import asyncio
import sys
from pathlib import Path

import pytest

from tidy import tidy

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "openwebui"))


# --- no long dashes, no emojis ------------------------------------------------------------

@pytest.mark.parametrize("raw, clean", [
    ("Seiten 3–5 und 10 – 12", "Seiten 3-5 und 10-12"),
    ("Der Bestand — laut Liste — ist gut.", "Der Bestand, laut Liste, ist gut."),
    ("– erster Punkt\n– zweiter Punkt", "- erster Punkt\n- zweiter Punkt"),
    ("| Lager | Menge |\n|---|---|\n| Berlin | — |", "| Lager | Menge |\n|---|---|\n| Berlin | - |"),
    ("Strecke Nord–Süd", "Strecke Nord-Süd"),
    ("Das ist alles —", "Das ist alles"),
    ("Summe 5 —.", "Summe 5."),
    ("Hinweis: — siehe unten", "Hinweis: siehe unten"),
    ("(— Randnotiz)", "(Randnotiz)"),
    ("Fertig ✅", "Fertig"),
    ("✅ Fertig\n- 🚀 Start\n1. 📌 Punkt", "Fertig\n- Start\n1. Punkt"),
    ("Achtung ⚠️ bitte prüfen", "Achtung bitte prüfen"),
    ("Familie 👨‍👩‍👧 und 👍🏽 weg", "Familie und weg"),
    ("Projektplan: Phase 2 — Umsetzung — beginnt im März.", "Projektplan: Phase 2, Umsetzung, beginnt im März."),
    # Never joins lines, never loses a minus sign, keeps ranges and bold intact.
    ("Lager 2\n– 3 Kartons fehlen", "Lager 2\n- 3 Kartons fehlen"),
    ("Stand 2026\n\n— 15 Positionen offen", "Stand 2026\n\n- 15 Positionen offen"),
    ("Temperatur: –5 °C bis –10 °C", "Temperatur: -5 °C bis -10 °C"),
    ("Gutschrift –120,50 €", "Gutschrift -120,50 €"),
    ("| Saldo | —5 |", "| Saldo | -5 |"),
    ("1.–3. März, 10–20 €, 5 % – 10 %", "1.-3. März, 10-20 €, 5 %-10 %"),
    ("Mo – Fr, Q1 – Q2", "Mo-Fr, Q1-Q2"),
    ("**Wichtig –** bitte prüfen", "**Wichtig,** bitte prüfen"),
    ("bitte **– Wichtig**", "bitte **Wichtig**"),
    ("Teil 1 — 2 Seiten", "Teil 1, 2 Seiten"),
    ("⏰ Frist morgen, Flug ✈ heute, 1️⃣ Erstens", "Frist morgen, Flug heute, Erstens"),
])
def test_answers_lose_long_dashes_and_emojis(raw, clean):
    assert tidy(raw) == clean


def test_cleanup_keeps_document_symbols_normal_hyphens_and_code():
    kept = ("Haken ✓ ✔ ✗, Kästchen ☐ ☑ ☒, © ™ → bleiben. Artikel A-00012, 2026-03-01, -5 °C, ---\n"
            "Bewertung ★★★★☆, ♀ ♂, ♠ ♥, ♪, ⚠ Achtung, ☎ 030 123")
    assert tidy(kept) == kept
    code = "Vorher — danach\n```\nx = a — b  # ✅\n```\nEnde `a – b` und\n~~~\nc — d\n~~~"
    assert tidy(code) == "Vorher, danach\n```\nx = a — b  # ✅\n```\nEnde `a – b` und\n~~~\nc — d\n~~~"
    assert tidy("") == "" and tidy("Kurz.") == "Kurz."


def test_prompts_ask_for_no_dashes_and_no_emojis():
    import prompts

    for prompt in (prompts.ANSWER, prompts.TEXT, prompts.CHAT):
        assert "without long dashes" in prompt and "without emojis" in prompt
        assert "—" in prompt  # the rule names the character; the model must still not use it


# --- answer first, file notes in a dropdown ---------------------------------------------

def test_file_notes_fold_under_the_answer_problems_stay_on_top():
    from pipe_function import TEXT, with_notes

    reply = with_notes(
        "Es sind 12 Aufgaben offen.",
        ["Die Datei alt.doc konnte nicht geöffnet werden."],
        ["Hinweis: plan.xlsx hat doppelte Zeilen.", "Hinweis: 2 von 5 Seiten von bericht.pdf sind Scans."],
        2, TEXT["de"],
    )
    problem, answer, folded = reply.split("\n\n", 2)
    assert problem.startswith("Die Datei alt.doc") and answer == "Es sind 12 Aufgaben offen."
    # Open WebUI 0.13.5 only renders <details> with these line breaks.
    assert folded.startswith("<details>\n<summary>Hinweise zu den Dateien (2)</summary>\n\n- plan.xlsx hat")
    assert folded.endswith("Scans.\n\n</details>")
    assert with_notes("Antwort.", [], [], 0, TEXT["de"]) == "Antwort."
    assert "Notes about the file (1)" in with_notes("Answer.", [], ["Note: x"], 1, TEXT["en"])


def test_folded_notes_are_not_sent_back_to_the_model_as_history():
    from pipe_function import history_from

    body = {"messages": [
        {"role": "user", "content": "Wie viele Aufgaben sind offen?"},
        {"role": "assistant", "content": "12.\n\n<details>\n<summary>Hinweise zur Datei (1)</summary>\n\n- x\n\n</details>"},
        {"role": "user", "content": "Und erledigt?"},
    ]}
    assert history_from(body)[1] == {"role": "assistant", "content": "12."}


def test_download_link_has_no_emoji(monkeypatch):
    import pipe_function

    class Reply:
        status_code = 200

        def __init__(self, data):
            self._data = data

        def raise_for_status(self):
            pass

        def json(self):
            return self._data

    monkeypatch.setattr(pipe_function.requests, "post", lambda url, **k: Reply(
        {"answer": "Hier ist die Liste.", "export": {"name": "liste.xlsx", "token": "t"}}))
    monkeypatch.setattr(pipe_function.requests, "get", lambda *a, **k: Reply({"busy": 0}))
    monkeypatch.setattr(pipe_function.Pipe, "_publish_export", lambda self, export, request: "/api/v1/files/1/content")
    body = {"model": "document_intelligence.main", "messages": [{"role": "user", "content": "Als Excel bitte"}]}
    answer = asyncio.run(pipe_function.Pipe().pipe(body, __chat_id__="c"))
    assert answer == "Hier ist die Liste.\n\nDownload: [liste.xlsx](/api/v1/files/1/content)"


def test_waiting_message_only_when_every_slot_is_taken(monkeypatch):
    import pipe_function

    class Reply:
        def __init__(self, data):
            self._data = data

        def json(self):
            return self._data

    pipe = pipe_function.Pipe()
    for status, waits in [({"busy": 0, "slots": 1}, False), ({"busy": 1, "slots": 1}, True),
                          ({"busy": 2, "slots": 3}, False), ({"busy": 3, "slots": 3}, True),
                          ({"busy": 1}, True)]:  # an older pipeline without "slots"
        monkeypatch.setattr(pipe_function.requests, "get", lambda *a, _s=status, **k: Reply(_s))
        assert pipe._busy() is waits


# --- parallel_check: reading the Mac's numbers and choosing ---------------------------------

def test_parallel_check_reads_memory_and_swap():
    import parallel_check as pc

    assert pc.free_percent("The system has 68719476736 (4194304 pages with a page size of 16384).\n"
                           "System-wide memory free percentage: 42%") == 42
    assert pc.free_percent("nothing") is None
    assert pc.swap_used_mb("vm.swapusage: total = 2048.00M  used = 512.25M  free = 1535.75M  (encrypted)") == 512.25
    assert pc.swap_used_mb("vm.swapusage: total = 4.00G  used = 1.50G  free = 2.50G") == 1536.0
    assert pc.swap_used_mb("") is None


def test_parallel_check_judges_and_recommends():
    import parallel_check as pc

    alone = 10.0
    rows = [
        pc.judge(pc.Row(131072, 1, gpu_percent=100, free_percent=40, swap_growth_mb=0, seconds=10), alone),
        pc.judge(pc.Row(131072, 2, gpu_percent=100, free_percent=30, swap_growth_mb=0, seconds=14), alone),
        pc.judge(pc.Row(131072, 3, gpu_percent=100, free_percent=10, swap_growth_mb=0, seconds=18), alone),
        pc.judge(pc.Row(65536, 3, gpu_percent=100, free_percent=25, swap_growth_mb=0, seconds=17), alone),
        pc.judge(pc.Row(65536, 4, gpu_percent=100, free_percent=20, swap_growth_mb=0, seconds=30), alone),
        pc.judge(pc.Row(65536, 6, gpu_percent=87, free_percent=20, seconds=20), alone),
    ]
    assert [r.ok for r in rows] == [True, True, False, True, False, False]
    assert "memory left" in rows[2].problem and "slower" in rows[4].problem and "GPU" in rows[5].problem
    assert rows[1].slowdown == pytest.approx(1.4)
    # Two slots must beat waiting in line (1.5x), never worse than 2.5x.
    assert [pc.slowdown_limit(n) for n in (1, 2, 3, 4, 6)] == [2.5, 1.5, 2.0, 2.5, 2.5]
    in_line = pc.judge(pc.Row(131072, 2, gpu_percent=100, free_percent=40, seconds=16), alone)
    assert "waiting in line" in in_line.problem
    assert "memory use" in pc.judge(pc.Row(131072, 2, gpu_percent=None, seconds=12), alone).problem
    assert pc.full_name("qwen4") == "qwen4:latest" and pc.full_name("qwen4:35b") == "qwen4:35b"
    best = pc.recommend(rows)
    assert (best.slots, best.context) == (3, 65536)
    # Same number of slots: the bigger context wins.
    assert pc.recommend(rows[:2] + [pc.Row(65536, 2, seconds=12)]).context == 131072
    assert pc.recommend([pc.Row(131072, 1, problem="failed: x")]) is None
    swapping = pc.judge(pc.Row(131072, 2, gpu_percent=100, free_percent=30, swap_growth_mb=2000, seconds=12), alone)
    assert "swapping" in swapping.problem


def test_parallel_check_changes_only_the_named_env_settings():
    import parallel_check as pc

    env = "MAIN_MODEL=qwen4\nNUM_CTX=131072\n# comment NUM_CTX=1\nOLLAMA_NUM_PARALLEL=1\n"
    new = pc.set_env_value(pc.set_env_value(env, "NUM_CTX", "65536"), "TEXT_FULL_BUDGET_CHARS", "120000")
    assert new == "MAIN_MODEL=qwen4\nNUM_CTX=65536\n# comment NUM_CTX=1\nOLLAMA_NUM_PARALLEL=1\nTEXT_FULL_BUDGET_CHARS=120000\n"
    assert pc.env_value(new, "NUM_CTX") == "65536" and pc.env_value(new, "MISSING", "d") == "d"
    assert pc.env_value('MAIN_MODEL="qwen4:35b"\n', "MAIN_MODEL") == "qwen4:35b"
    assert pc.budget_for(65536, 240000, 131072) == 120000
    assert pc.budget_for(65536, 200000, 131072) == 100000  # a custom ratio is kept


def test_parallel_check_refuses_to_run_off_the_mac(monkeypatch, capsys):
    import parallel_check as pc

    monkeypatch.setattr(pc.sys, "platform", "win32")
    monkeypatch.setattr(pc.sys, "argv", ["parallel_check.py", "--yes"])
    assert pc.main() == 1
    assert "runs on the Mac" in capsys.readouterr().out


def _fake_mac(pc, tmp_path, monkeypatch):
    """parallel_check on a pretend Mac: launchctl and Ollama are simulated."""
    import plistlib
    import subprocess

    plist = tmp_path / "com.docintel.ollama.plist"
    plist.write_bytes(plistlib.dumps({"Label": pc.LABEL, "EnvironmentVariables": {
        "OLLAMA_CONTEXT_LENGTH": "131072", "OLLAMA_NUM_PARALLEL": "1"}}))
    monkeypatch.setattr(pc, "PLIST", plist)
    monkeypatch.setattr(pc, "BACKUP", tmp_path / "backup.plist")
    monkeypatch.setattr(pc, "ENV_FILE", tmp_path / "missing.env")
    monkeypatch.setattr(pc, "LOG_FILE", tmp_path / "parallel_check.txt")
    monkeypatch.setattr(pc.sys, "platform", "darwin")
    monkeypatch.setattr(pc.os, "getuid", lambda: 501, raising=False)
    monkeypatch.setattr(pc.os, "geteuid", lambda: 501, raising=False)
    monkeypatch.setattr(pc.time, "sleep", lambda s: None)
    monkeypatch.setattr(pc, "busy", lambda: False)
    monkeypatch.setattr(pc, "http", lambda *a, **k: {})
    state = {"up": True, "settings": []}

    def fake_run(cmd):
        if cmd[:2] == ["launchctl", "bootout"]:
            state["up"] = False
        if cmd[:2] == ["launchctl", "bootstrap"]:
            state["up"] = True
            state["settings"].append(plistlib.loads(plist.read_bytes())["EnvironmentVariables"]["OLLAMA_NUM_PARALLEL"])
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(pc, "run", fake_run)
    monkeypatch.setattr(pc, "answering", lambda url=None: state["up"])
    return plist, state


def test_parallel_check_puts_ollama_back_when_stopped(tmp_path, monkeypatch):
    import parallel_check as pc

    plist, state = _fake_mac(pc, tmp_path, monkeypatch)
    original = plist.read_bytes()
    calls = []

    def measure(ollama, context, slots, **kwargs):
        calls.append(slots)
        ollama.restart(context, slots)  # the test settings are really written ...
        if slots == 2:
            raise KeyboardInterrupt  # ... and then Control + C
        return pc.Row(context, slots, gpu_percent=100, free_percent=50, seconds=5)

    monkeypatch.setattr(pc, "measure", measure)
    monkeypatch.setattr(pc.sys, "argv", ["parallel_check.py", "--yes"])
    assert pc.main() == 1
    assert calls == [1, 2] and state["settings"] == ["1", "2", "1"]
    assert plist.read_bytes() == original and not pc.BACKUP.exists() and state["up"]


def test_parallel_check_first_undoes_a_run_that_was_cut_off(tmp_path, monkeypatch):
    import parallel_check as pc

    plist, state = _fake_mac(pc, tmp_path, monkeypatch)
    original = plist.read_bytes()
    pc.BACKUP.write_bytes(original)  # left behind by a run that lost power
    pc.Ollama("m").restart(131072, 6)  # Ollama still on the test settings
    monkeypatch.setattr(pc, "measure", lambda *a, **k: pc.Row(131072, 1, gpu_percent=100, free_percent=50, seconds=5))
    monkeypatch.setattr(pc.sys, "argv", ["parallel_check.py", "--yes", "--slots", "1", "--contexts", "131072", "--skip-long"])
    assert pc.main() == 0
    assert plist.read_bytes() == original and not pc.BACKUP.exists()
    assert "Recommendation: 1 question(s)" in pc.LOG_FILE.read_text(encoding="utf-8")


def test_note_count_includes_notes_not_listed_and_notes_survive_an_error(monkeypatch):
    import pipe_function
    from pipe_function import TEXT, with_notes

    notes = ["a", "b", "(3 weitere Hinweise zu x.xlsx; fragen Sie nach der Datei, um sie zu hören.)"]
    assert "Hinweise zur Datei (5)" in with_notes("Antwort.", [], notes, 1, TEXT["de"])

    class Reply:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"warnings_text": ["Hinweis: Scan."]}

    def post(url, **kwargs):
        if url.endswith("/ingest"):
            return Reply()
        raise pipe_function.requests.ConnectionError()

    monkeypatch.setattr(pipe_function.requests, "post", post)
    monkeypatch.setattr(pipe_function.requests, "get", lambda *a, **k: Reply())
    monkeypatch.setattr(pipe_function, "read_file", lambda ref: b"data")
    body = {"model": "document_intelligence.main", "messages": [{"role": "user", "content": "Was steht drin?"}]}
    files = [{"type": "file", "file": {"id": "f1", "filename": "scan.pdf", "path": "x"}}]
    answer = asyncio.run(pipe_function.Pipe().pipe(body, __files__=files, __chat_id__="c"))
    assert answer.startswith(TEXT["de"]["service_down"]) and "- Scan." in answer
