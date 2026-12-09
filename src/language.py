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

Other languages: a question in another script (Arabic, Cyrillic, Chinese,
...), or a sentence of three or more words with no German or English
function word at all ("tumko mera nam yaad hai?"), is "other". Then the
model answers in the language of the question, and says so when it does
not understand it. A short follow-up ("acha", "ok") stays in the language
of the conversation. Lines of capitalised words ("Umsatz Filiale Hamburg")
are German nouns and names, not another language, so they stay German.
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
    "mach", "mache", "machen", "mal", "genau", "gut", "super", "okay", "kein", "keine", "sehr", "jetzt", "da",
    "dass", "aber", "weil", "doch", "eben", "gerne", "gern", "kurz", "alles", "nichts", "etwas", "wieder",
    "heute", "gestern", "morgen", "sag", "sage", "schau", "guck", "prüfe", "prüfen", "passt", "stimmt",
    "richtig", "falsch", "weiter", "nochmal", "schnell", "bin", "bist", "wird", "werden", "wurde", "mein",
    "meine", "dein", "deine", "uns", "euch", "ihm", "ihn", "hier", "dort", "einfach", "klar", "toll",
}

# Words that are function words in both languages or too ambiguous to count.
_BOTH = {"in", "an", "am", "was", "die", "also", "so", "war", "hat", "will", "man", "hier"}


_OTHER_SCRIPT = re.compile(
    r"[\u0370-\u03ff\u0400-\u052f\u0590-\u05ff\u0600-\u06ff\u0750-\u077f\u0900-\u0dff"
    r"\u0e00-\u0e7f\u1100-\u11ff\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]"
)
_LATIN_WORD = re.compile(r"[^\W\d_]+")


def _other_language(text: str, words: list[str]) -> bool:
    letters = [ch for ch in text if ch.isalpha()]
    if letters and sum(1 for ch in letters if _OTHER_SCRIPT.match(ch)) > len(letters) / 2:
        return True
    raw = _LATIN_WORD.findall(text)
    if len(raw) < 3 or any(ch in text.lower() for ch in "äöüß"):
        return False
    capitalised = sum(1 for w in raw if w[0].isupper())
    return capitalised <= len(raw) / 2


def detect_language(text: str, previous: str | None = None) -> str:
    """'en', 'de' or 'other' for one question."""
    if _OTHER_SCRIPT.search(text or "") and _other_language(text, []):
        return "other"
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
    # Switching away from German or English needs a real sentence (five words);
    # a short colloquial German line ("mach mal schnell") must never count.
    if en == de == 0 and _other_language(text or "", words) and (previous == "other" or len(words) >= 5):
        return "other"
    return previous if previous in ("en", "de", "other") else "de"


def chat_language(questions: list[str]) -> str | None:
    """The language of the conversation so far: each earlier question judged
    with the one before it, so short replies like "ok" keep their language."""
    language = None
    for question in questions[-10:]:
        language = detect_language(question, previous=language)
    return language


LANGUAGE_NAMES = {
    "en": "English",
    "de": "German",
    "other": "the language of the user's newest message (German if that message is German "
             "or too short to tell)",
}
