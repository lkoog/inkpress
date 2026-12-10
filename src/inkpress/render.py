"""Turn an edition (JSON) into one HTML document with all pages.

Every page is a fixed 1404 x 1872 px canvas, the resolution of the e-ink panel.
The browser scales the canvas to fit the screen, so the iPad shows exactly what
the panel will show later, only smaller.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import markdown
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from . import store
from .paper import load_paper

PACKAGE_DIR = Path(__file__).parent
PROJECT_DIR = PACKAGE_DIR.parents[1]  # inkpress/
SAMPLE_EDITION = PROJECT_DIR / "fixtures" / "edition-sample.json"
SEED_PROFILE = PROJECT_DIR / "newspaper" / "profile.seed.md"

PAGE_W, PAGE_H = 1404, 1872


def sparkline(series: list[float], width: int = 300, height: int = 80) -> Markup:
    """Draw a price series as a small black SVG line chart.

    Plain SVG instead of a chart library: crisp at any scale, pure black/white
    (good for e-ink), and no JavaScript needed.
    """
    lo, hi = min(series), max(series)
    span = (hi - lo) or 1.0
    step = width / (len(series) - 1)
    pts = " ".join(
        f"{i * step:.1f},{height - (v - lo) / span * (height - 6) - 3:.1f}"
        for i, v in enumerate(series)
    )
    first_y = height - (series[0] - lo) / span * (height - 6) - 3
    return Markup(
        f'<svg class="spark" viewBox="0 0 {width} {height}" preserveAspectRatio="none">'
        f'<line x1="0" y1="{first_y:.1f}" x2="{width}" y2="{first_y:.1f}" class="spark-base"/>'
        f'<polyline points="{pts}" class="spark-line"/></svg>'
    )


def truncate_words(text: str, n: int) -> str:
    """Cut after the sentence that crosses n words (front page teaser of the lead story)."""
    words = text.split()
    if len(words) <= n:
        return text
    cut = " ".join(words[:n])
    end = text.find(". ", len(cut))
    return text if end < 0 else text[: end + 1]


def fmt_num(value: float, decimals: int = 2) -> str:
    """German number format: 1.234,56"""
    s = f"{value:,.{decimals}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_pct(value: float) -> str:
    sign = "+" if value > 0 else ("−" if value < 0 else "±")
    return f"{sign}{fmt_num(abs(value), 1 if abs(value) >= 10 else 2)} %"


def load_edition(path: Path | None = None) -> dict:
    return json.loads((path or SAMPLE_EDITION).read_text(encoding="utf-8"))


def build_pages(edition: dict) -> dict:
    """Group stories into the page sequence: front page, then one page per section."""
    stories = edition["stories"]
    by_id = {s["id"]: s for s in stories}
    lead = next((s for s in stories if s.get("lead")), stories[0])
    sections = []
    for name in edition["sections"]:
        sec_stories = [s for s in stories if s["section"] == name]
        if sec_stories:
            sections.append({"name": name, "slug": slug(name), "stories": sec_stories})
    return {"lead": lead, "sections": sections, "by_id": by_id}


def slug(text: str) -> str:
    table = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "&": "", " ": "-"})
    out = text.lower().translate(table)
    while "--" in out:
        out = out.replace("--", "-")
    return out.strip("-")


def render_document(edition: dict, profile_md: str, static: bool = False,
                    runs: list[dict] | None = None, can_run: bool = False,
                    run_detail: dict | None = None, topics: dict | None = None) -> str:
    env = Environment(
        loader=FileSystemLoader(PACKAGE_DIR / "templates"),
        autoescape=select_autoescape(["html"]),  # escape everything: feed text is untrusted
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters.update(truncate_words=truncate_words, num=fmt_num, pct=fmt_pct, spark=sparkline, slug=slug)
    # editions saved before paper.yaml existed have no place/reader: take them from paper.yaml
    edition = {**load_paper(), **edition}
    pages = build_pages(edition)
    # Our own file, not feed content. Lines the reader wrote himself carry <!-- fest -->;
    # show them with a visible "fest" badge (Claude may not remove those).
    profile_md = profile_md.replace("<!-- fest -->", '<span class="fest">fest</span>')
    profile_html = Markup(markdown.markdown(profile_md))
    return env.get_template("document.html").render(
        ed=edition,
        pages=pages,
        profile_html=profile_html,
        static=static,
        runs=(runs or [])[:10],
        costs=store.cost_breakdown(run_detail),
        topics=topics,
        month_usd=store.month_cost(runs or [], date.today().isoformat()[:7]),
        can_run=can_run,
        page_w=PAGE_W,
        page_h=PAGE_H,
    )
