"""Model settings per step and the guard against other scripts (0.4.4)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import config  # noqa: E402
import llm  # noqa: E402
import pipeline_api  # noqa: E402


def test_exact_steps_are_greedy_and_capped():
    options = llm.options_for("exact", "off", 1024)
    assert options["temperature"] == 0.0 and options["num_predict"] == 1024
    assert options["num_ctx"] == config.NUM_CTX


def test_thinking_uses_the_model_card_values_with_room_to_think():
    options = llm.options_for("exact", "high", 1024)
    assert (options["temperature"], options["top_p"], options["top_k"]) == (1.0, 0.95, 20)
    assert options["num_predict"] == 1024 + config.THINKING_EXTRA_TOKENS


def test_no_presence_penalty_because_it_mixes_languages():
    for profile in llm.SAMPLING:
        assert llm.options_for(profile, "off")["presence_penalty"] == 0.0
    assert "num_predict" not in llm.options_for("chat", "off", 0)


def test_chinese_word_in_a_german_answer_is_caught():
    answer = "Die Erstattung erfolgt und可能的 Zollrückvergütung wird geprüft."
    assert pipeline_api._foreign_script(answer, "Frage auf Deutsch")
    assert not pipeline_api._foreign_script(answer, "Artikel: 可能的 Adapter")
    assert not pipeline_api._foreign_script("Nur deutscher Text.", "")


def test_guard_rewrites_an_answer_with_chinese(monkeypatch):
    calls = []
    monkeypatch.setattr(pipeline_api, "_ask", lambda *a, **k: calls.append(a) or "Die Erstattung wird geprüft.")
    out = pipeline_api._guard_language("m", "Die Erstattung erfolgt und可能的 Zollrückvergütung.", "de", "Frage")
    assert out == "Die Erstattung wird geprüft." and len(calls) == 1
