"""
Last clean-up of every answer before the user sees it: no long dashes and
no emojis (house style). The prompts already ask the model for this; this
catches what slips through.

Long dashes (— and –), in this order:
  - at the start of a line (a list): a hyphen
  - right before a number after a space, "(", "|" or ":", it is a minus
    sign (German documents often print –120,50 €): a hyphen
  - an en dash between numbers is a range (3–5, 1.–3. März, 5 % – 10 %),
    and so is one between short labels (Mo – Fr, Q1 – Q2): a hyphen
  - alone in a table cell: a hyphen
  - an en dash inside a word (Nord–Süd): a hyphen
  - anywhere else it is a pause in the sentence and becomes a comma
Nothing ever joins two lines.

Emojis are removed: the colourful pictographs, and any symbol the model
marked as emoji (with the invisible emoji selector, like ⚠️). Symbols that
can be real content of a document stay: ✓ ✔ ✗ ☐ ☑ ☒ ★ ☆ ♀ ♂ © ™ → ⚠ (plain).

Code (``` or ~~~ blocks and `inline code`) is left exactly as it is.
"""

from __future__ import annotations

import re

_DASH = "—–"
_SP = r"[ \t]"

_EMOJI_CHARS = (
    "\U0001F000-\U0001FAFF"          # pictographs, smileys, transport, flags, ...
    "⌚⌛⏩-⏳⏸-⏺"  # watch, hourglass, alarm clock, media keys
    "☔☕♈-♓♿⚓⚡⚪⚫⚽⚾⛄⛅"
    "⛎⛔⛪⛲⛳⛵⛺⛽"  # emoji-style symbols of U+26xx
    "✅✈✊✋✨❌❎❓-❕❗❤➕-➗"
    "➰➿⬛⬜⭐⭕"
)
_EMOJI = (
    rf"(?:[0-9#*]️?⃣"                       # keycaps 1️⃣ #️⃣
    rf"|[©® -⯿]️"            # any symbol marked as emoji (⚠️ ‼️)
    rf"|[{_EMOJI_CHARS}][️\U0001F3FB-\U0001F3FF]?)"
    rf"(?:‍[^\s]️?)*"                       # joined sequences (families, ...)
)
_EMOJIS = rf"(?:{_EMOJI})+"

_CODE = re.compile(r"(```.*?```|~~~.*?~~~|`[^`\n]+`)", re.DOTALL)
_LABEL = r"(?:[A-ZÄÖÜ][\wäöüß]{0,2}|\w*\d\w*)"


def _tidy_text(text: str) -> str:
    text = re.sub(rf"^({_SP}*)[{_DASH}](?={_SP})", r"\1-", text, flags=re.M)            # – list item
    text = re.sub(rf"(^|[(|:])([ \t]*)[{_DASH}][ \t]?(?=\d)", r"\1\2-", text, flags=re.M)  # | – 2 St. |, : – 12,00 €
    text = re.sub(rf"(^|[ \t(|:])[{_DASH}](?=\d)", r"\1-", text, flags=re.M)             # –120,50 €
    text = re.sub(rf"(\d\.?|\d{_SP}?[%€$])({_SP}*)–{_SP}*(?=\d)", r"\1-", text)          # 3–5, 1.–3.
    text = re.sub(r"(?<=\d)—(?=\d)", "-", text)                                          # 3—5
    text = re.sub(rf"\b({_LABEL}){_SP}+–{_SP}+(?={_LABEL}\b)", r"\1-", text)             # Mo – Fr
    text = re.sub(rf"(?<=\|)({_SP}*)[{_DASH}]+({_SP}*)(?=\|)", r"\1-\2", text)           # | — |
    text = re.sub(r"(?<=\w)–(?=\w)", "-", text)                                          # Nord–Süd
    text = re.sub(rf"{_SP}*[{_DASH}]+{_SP}*", ", ", text)                                # pause
    text = re.sub(rf",{_SP}*([,.;:!?)])", r"\1", text)                                   # ", ." -> "."
    text = re.sub(rf"([:;!?]){_SP}*,{_SP}*", r"\1 ", text)                               # ": ," -> ": "
    text = re.sub(rf"(^|\(){_SP}*,{_SP}*", r"\1", text, flags=re.M)                     # nothing before it
    text = re.sub(rf"(^|(?<=[ \t]))(\*\*|__),{_SP}*", r"\1\2", text, flags=re.M)         # "**, Wichtig**"
    text = re.sub(rf",{_SP}+(\*\*|\*|__|_)(?={_SP}|$)", r",\1", text, flags=re.M)        # "Wichtig, **"
    text = re.sub(rf"{_SP}*,{_SP}*$", "", text, flags=re.M)                              # nothing after it
    # Emojis: at the start of a line or list item take the space after it along,
    # elsewhere the space before it ("Fertig ✅" -> "Fertig").
    text = re.sub(rf"^({_SP}*(?:[-*+]|\d+\.)?{_SP}*){_EMOJIS}{_SP}*", r"\1", text, flags=re.M)
    return re.sub(rf"{_SP}*{_EMOJIS}", "", text)


def tidy(answer: str) -> str:
    """The answer without long dashes and emojis; code untouched."""
    if not answer:
        return answer
    parts = _CODE.split(answer)
    for i in range(0, len(parts), 2):  # even parts are outside code
        parts[i] = _tidy_text(parts[i])
    return "".join(parts)
