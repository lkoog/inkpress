"""Checks on everything Claude returns, before a reader sees it. Plain code, no AI.

Principle: the model does the fuzzy work, code checks what must be exact. A failed hard
check drops the story; a soft check adds a visible note ("Prüfhinweis") to the story.
"""

from __future__ import annotations

import re

DE_WORDS = {"der", "die", "das", "und", "ist", "nicht", "mit", "für", "auf", "den", "von", "ein", "eine", "sich", "dem", "im"}
EN_WORDS = {"the", "and", "is", "of", "to", "in", "for", "with", "on", "that", "a", "an", "are", "was", "by", "it"}


def numbers(text: str) -> set[str]:
    """Digit groups in a text, normalised: '1.234,5' and '1,234.5' both give {'1234', '5'}... see below.

    We compare loosely on purpose: every run of digits (thousands separators removed) in the
    summary must appear somewhere in the source. Formatting differences (1.000 vs 1000) pass;
    an invented figure does not.
    """
    cleaned = re.sub(r"(?<=\d)[., '’ ](?=\d{3}\b)", "", text)
    return set(re.findall(r"\d+", cleaned))


def invented_numbers(summary: str, source: str) -> list[str]:
    src = numbers(source)
    # one-digit numbers are often spelled out in the source ("drei") — only flag 2+ digits
    return sorted(n for n in numbers(summary) - src if len(n) >= 2)


def language(text: str) -> str | None:
    words = re.findall(r"[a-zäöüß]+", text.lower())
    de = sum(w in DE_WORDS for w in words)
    en = sum(w in EN_WORDS for w in words)
    if de + en < 5:
        return None
    return "de" if de > en else "en"


def check_story(story: dict, source_text: str, lang: str) -> tuple[bool, list[str]]:
    """Returns (keep, notes). Hard: required fields present and non-empty."""
    for f in ("headline", "summary"):
        if not isinstance(story.get(f), str) or not story[f].strip():
            return False, [f"missing {f}"]
    notes = []
    body = " ".join(str(story.get(f, "")) for f in ("headline", "teaser", "summary"))
    bad = invented_numbers(body, source_text)
    if bad:
        notes.append("Zahl(en) nicht in der Quelle gefunden: " + ", ".join(bad[:5]))
    got = language(story["summary"])
    if got and got != lang:
        notes.append(f"Sprache {got} statt {lang}")
    return True, notes
