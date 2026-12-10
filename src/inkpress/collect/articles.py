"""Full article text for free articles (never for paywalled ones).

trafilatura reads a news page's HTML and keeps only the article body: no menus,
ads or comments. The text is only used as input for the summary and is deleted
after 7 days (see the plan, §8).
"""

from __future__ import annotations

import httpx
import lxml.etree
import lxml.html
import trafilatura

from . import http

MAX_TEXT = 8_000  # characters; enough for a 200-word summary, keeps the Claude input small

# Cookie/consent walls (e.g. Golem) look like a short "article". Two or more of these words at
# the START of a short text = it's the consent page. (Only the start: real articles can contain
# embed notices like "Mit Ihrer Zustimmung … Datenschutzerklärung" further down.)
CONSENT_WORDS = ("cookie", "zustimm", "einwilligung", "tracking", "werbefrei", "pur-abo",
                 "datenschutzerklärung", "consent", "akzeptieren", "partner")


def looks_like_consent(text: str) -> bool:
    low = text[:300].lower()
    return len(text) < 3000 and sum(w in low for w in CONSENT_WORDS) >= 2


def extract(c: httpx.Client, url: str) -> str | None:
    try:
        page = http.get(c, url).text
    except httpx.HTTPError:
        return None
    text = trafilatura.extract(page, include_comments=False, include_tables=False, favor_precision=True)
    text = _multi_block(page, text)
    if not text or looks_like_consent(text):
        return None
    return text[:MAX_TEXT]


def _multi_block(page: str, text: str | None) -> str | None:
    """Some sites (Ars Technica) split an article over several <div class="post-content"> blocks
    and trafilatura keeps only the first. If there are several, extract each and join them."""
    if "post-content" not in page:
        return text
    try:
        tree = lxml.html.fromstring(page)
    except (ValueError, lxml.etree.ParserError):
        return text
    blocks = tree.xpath('//div[contains(concat(" ", normalize-space(@class), " "), " post-content ")]')
    if len(blocks) < 2:
        return text
    parts = [trafilatura.extract("<html><body><article>" + lxml.html.tostring(b, encoding="unicode")
                                 + "</article></body></html>", include_comments=False, include_tables=False)
             or b.text_content().strip() for b in blocks]
    joined = "\n\n".join(p for p in parts if p)
    return joined if len(joined) > len(text or "") else text
