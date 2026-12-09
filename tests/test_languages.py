"""Other languages: follow the user, never drift away from German (0.4.4)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pipeline_api  # noqa: E402
from language import LANGUAGE_NAMES, chat_language, detect_language  # noqa: E402


@pytest.mark.parametrize("text", [
    "mach mal schnell", "genau so machen", "Umsatz Filiale Hamburg Januar", "Danke!", "ok",
    "hol mir die zahlen aus der liste raus", "Bestand Artikel 4711 Filiale Köln", "4711?",
])
def test_short_or_noun_only_german_stays_german(text):
    assert detect_language(text, "de") == "de"


@pytest.mark.parametrize("text", [
    "tumko mera nam yaad hai?", "meri tabiyat kafi khrab hai", "Привет, как дела?", "مجھے بتاؤ کہ یہ کیا ہے",
])
def test_another_language_is_followed(text):
    assert detect_language(text, "de") == "other"


def test_short_reply_keeps_the_conversation_language():
    assert chat_language(["my name is Mirza", "tumko mera nam yaad hai?", "acha"]) == "other"
    assert chat_language(["Wie viel Menge?", "acha"]) == "de"


def test_other_language_order_still_prefers_german():
    assert "German if that message is German" in LANGUAGE_NAMES["other"]


def test_guard_does_not_force_german_or_english_on_another_language(monkeypatch):
    monkeypatch.setattr(pipeline_api, "_ask", lambda *a, **k: pytest.fail("no rewrite expected"))
    answer = "Haan, tumhara naam Mirza hai. Main is chat mein yaad rakh sakta hoon."
    assert pipeline_api._guard_language("m", answer, "other", "tumko mera nam yaad hai?") == answer


def test_assistant_name_comes_from_the_settings():
    import config
    import prompts

    assert f"You are {config.ASSISTANT_NAME}," in prompts.SITUATION
    assert "{name}" not in prompts.CHAT
