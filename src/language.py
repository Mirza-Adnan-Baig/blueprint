"""
Which language a question is written in: English or German.

Decided by code, not by the model, so the answer language can't drift. The
documents are German and most users write German; the administrator writes
English. Old setups failed exactly here: the model saw a German document
and a German chat history and slid into German for an English question,
then ignored "please answer in English".

The rule: each question is judged on its own. English function words
("what", "the", "how many") against German ones ("was", "die", "wie
viele"), plus umlauts and ß as German evidence. German words from the
document inside an English question ("What is the total Menge in Lager
Hamburg?") don't flip it, because those are nouns, not function words.

A question with no evidence either way ("4711?") takes the language of the
previous question, and German when there is none.
"""

from __future__ import annotations

import re

_WORD = re.compile(r"[a-zäöüß]+", re.IGNORECASE)

_EN = {
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "what", "which", "who", "whom", "whose",
    "how", "many", "much", "where", "when", "why", "please", "show", "list", "give", "tell", "me", "my",
    "of", "in", "on", "for", "with", "from", "to", "and", "or", "not", "does", "do", "did", "can", "could",
    "would", "should", "there", "this", "that", "these", "those", "it", "its", "i", "you", "your", "we",
    "our", "they", "their", "all", "each", "every", "total", "sum", "average", "count", "number", "than",
    "more", "less", "about", "file", "document", "table", "page", "explain", "translate", "meaning",
    "mean", "means", "summarize", "summary", "compare", "difference", "between", "only", "by", "per",
    "into", "as", "if", "then", "make", "create", "export", "hello", "hi", "thanks", "thank", "yes", "no",
    "have", "has", "had", "get", "find", "first", "last", "second", "other", "same", "highest", "lowest",
}

_DE = {
    "der", "die", "das", "den", "dem", "des", "ein", "eine", "einen", "einem", "einer", "und", "oder",
    "nicht", "ist", "sind", "war", "waren", "wie", "viele", "viel", "welche", "welcher", "welches", "wer",
    "wo", "wann", "warum", "was", "bitte", "zeige", "zeig", "gib", "mir", "mich", "ich", "sie", "du", "wir",
    "ihr", "es", "mit", "für", "fur", "auf", "von", "vom", "zu", "zum", "zur", "im", "in", "an", "am", "aus",
    "bei", "nach", "über", "uber", "unter", "alle", "jede", "jeden", "insgesamt", "gesamt", "summe",
    "durchschnitt", "anzahl", "als", "mehr", "weniger", "gibt", "haben", "hat", "hast", "habe", "kann",
    "können", "konnen", "soll", "sollte", "datei", "dokument", "tabelle", "seite", "erkläre", "erklare",
    "übersetze", "ubersetze", "bedeutet", "zusammenfassung", "fasse", "vergleiche", "unterschied",
    "zwischen", "nur", "pro", "je", "wenn", "dann", "mache", "erstelle", "hallo", "danke", "ja", "nein",
    "noch", "auch", "schon", "dieser", "diese", "dieses", "erste", "ersten", "letzte", "letzten", "andere",
    "gleiche", "höchste", "niedrigste", "steht", "stehen", "liste", "auflisten", "wieviel", "wieviele",
}

# Words that are function words in both languages or too ambiguous to count.
_BOTH = {"in", "an", "am", "was", "die", "also", "so", "war", "hat", "will", "man", "hier"}


def detect_language(text: str, previous: str | None = None) -> str:
    """'en' or 'de' for one question."""
    words = [w.lower() for w in _WORD.findall(text or "")]
    en = sum(1 for w in words if w in _EN and w not in _BOTH)
    de = sum(1 for w in words if w in _DE and w not in _BOTH)
    # Umlauts also appear in German names inside English questions
    # ("stock in München"), so they only strengthen existing German evidence.
    if de and re.search(r"[äöüß]", text or "", re.IGNORECASE):
        de += 1
    # "die" and "was" are very common German function words; count them
    # for German only when nothing English is around.
    if not en:
        de += sum(1 for w in words if w in ("die", "was", "hat", "war"))
    if en > de:
        return "en"
    if de > en:
        return "de"
    return previous if previous in ("en", "de") else "de"


LANGUAGE_NAMES = {"en": "English", "de": "German"}
