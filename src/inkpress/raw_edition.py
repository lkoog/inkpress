"""A 'Rohfassung': an edition built from collected items by plain rules, without Claude.

Used to see real data in the layout before the editor (step 3) exists, and later as
the fallback if the Claude run fails: you still get headlines and teasers that morning.
"""

from __future__ import annotations

from datetime import date as Date
from datetime import datetime

from .collect.feeds import load_config
from .render import slug
from .paper import load_paper

WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
          "September", "Oktober", "November", "Dezember"]
PER_SECTION = 3


def german_date(d: Date) -> tuple[str, str]:
    return WEEKDAYS[d.weekday()], f"{d.day}. {MONTHS[d.month - 1]} {d.year}"


def _story(c: dict) -> dict:
    body = c.get("teaser") or ""
    if not c.get("paywall") and c.get("text") and len(body) < 200:
        body = c["text"][:600].rsplit(" ", 1)[0] + " …"
    words = len(body.split())
    return {
        "id": c["id"], "section": c["section"], "lang": c["lang"], "lead": False,
        "headline": c["title"], "teaser": "", "summary": body, "why": "",
        "minutes": max(1, round(words / 220)), "paywall": c.get("paywall", False),
        "sources": [{"name": c["source_name"], "url": c["url"]}],
    }


def build(candidates: list[dict], markets: list[dict], breaking: list[dict], day: Date, issue: int = 0) -> dict:
    sections = []
    for s in load_config()["sources"]:
        if s["section"] not in sections:
            sections.append(s["section"])
    # heavier sources first, newest first within the same weight
    ranked = sorted(candidates, key=lambda c: (-c["weight"], -_ts(c)))
    stories = []
    for sec in sections:
        stories += [_story(c) for c in ranked if c["section"] == sec][:PER_SECTION]
    if stories:
        stories[0]["lead"] = True
    order = {c["id"]: i for i, c in enumerate(ranked)}
    weekday, date_text = german_date(day)
    return {
        **load_paper(), "sample": False, "raw": True,
        "date": day.isoformat(), "weekday": weekday, "date_text": date_text, "issue": issue,
        "reading_minutes": sum(s["minutes"] for s in stories),
        "breaking": breaking[:2],
        "markets": [m for m in markets if "error" not in m],
        "markets_note": "Schlusskurse via ETF (Xetra, EUR) · 4 Wochen",
        "brief": [{"text": s["headline"], "story": s["id"], "sources": [s["sources"][0]["name"]]}
                  for s in sorted(stories, key=lambda st: order[st["id"]])[:6]],
        "sections": [s for s in sections if any(st["section"] == s for st in stories)],
        "stories": stories,
        "changelog": [],
    }


def _ts(c: dict) -> float:
    try:
        return datetime.fromisoformat(c["published"]).timestamp() if c.get("published") else 0.0
    except ValueError:
        return 0.0


__all__ = ["build", "german_date", "slug"]
