"""RSS/Atom feeds: load the source list, fetch, find feeds on a homepage, normalise items.

Principle: a feed is a small XML file a website publishes with its newest articles
(title, link, teaser, date). Readers poll it instead of scraping the page. Many sites
announce their feed in the HTML head as <link rel="alternate" type="application/rss+xml">;
following that link is called "auto-discovery".
"""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

import feedparser
import httpx
import yaml

from . import http

FEEDS_FILE = Path(__file__).parents[3] / "newspaper" / "feeds.yaml"
TEASER_CHARS = 500


@dataclass
class Source:
    id: str
    name: str
    section: str
    lang: str = "de"
    url: str = ""
    site: str = ""
    weight: int = 1
    paywall: bool = False
    pinned: bool = False  # the reader chose this source; Claude may not drop it
    max_mb: int = 5  # podcast feeds with a long back catalogue need more


@dataclass
class Candidate:
    """One article the editor may pick. Everything here came from outside: untrusted text."""

    id: str
    source: str
    source_name: str
    section: str
    lang: str
    title: str
    teaser: str
    url: str
    published: str | None
    paywall: bool
    weight: int
    text: str | None = None  # full text, filled by articles.py for free articles
    audio: bool = False      # podcast episode: url is the show page, there is no article text

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SourceResult:
    source: Source
    feed_url: str | None = None
    discovered: bool = False
    items: list[Candidate] = field(default_factory=list)
    error: str | None = None


def load_config(path: Path = FEEDS_FILE) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_sources(path: Path = FEEDS_FILE) -> list[Source]:
    return [Source(**s) for s in load_config(path)["sources"]]


def skip_patterns() -> list[str]:
    return load_config().get("skip_url_patterns", [])


def clean_text(raw: str | None, limit: int = TEASER_CHARS) -> str:
    """Strip HTML tags and entities from feed text, collapse whitespace, cut at `limit`."""
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0] + " …"
    return text


class _FeedLinkParser(HTMLParser):
    TYPES = {"application/rss+xml", "application/atom+xml", "application/feed+json"}

    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag != "link":
            return
        a = dict(attrs)
        if "alternate" in (a.get("rel") or "").lower().split() and (a.get("type") or "").lower() in self.TYPES:
            if a.get("href"):
                self.links.append(a["href"])


def discover(c: httpx.Client, site: str) -> list[str]:
    """Find feed URLs announced in a homepage's HTML head."""
    r = http.get(c, site)
    p = _FeedLinkParser()
    p.feed(r.text[:300_000])
    return [urljoin(str(r.url), href) for href in p.links]


MAX_ITEMS = 60


def first_items(content: bytes, n: int = MAX_ITEMS) -> bytes:
    """Keep only the first n items of a feed and close the XML again.

    Feeds list the newest items first. A podcast feed can hold its whole back catalogue
    (hundreds of episodes, megabytes); we only need this week. Cutting early also keeps
    a broken entry deep in the archive from spoiling the parse.
    """
    for end_tag, closing in ((b"</item>", b"</channel></rss>"), (b"</entry>", b"</feed>")):
        pos, count = 0, 0
        while count < n:
            nxt = content.find(end_tag, pos)
            if nxt < 0:
                break
            pos, count = nxt + len(end_tag), count + 1
        if count == n and content.find(end_tag, pos) >= 0:
            return content[:pos] + closing
    return content


MEDIA_EXT = (".mp3", ".m4a", ".mp4", ".ogg", ".opus", ".aac", ".wav")


def entry_link(e) -> str:
    """The item's web link. Podcast episodes often have none: then use the guid if it's a
    URL, else the audio file (enclosure), so every episode still has a unique source link."""
    for cand in (e.get("link"), e.get("id")):
        if cand and cand.startswith(("https://", "http://")):
            return cand
    for lk in e.get("links", []):
        href = lk.get("href") or ""
        if lk.get("rel") == "enclosure" and href.startswith(("https://", "http://")):
            return href
    return ""


def parse(content: bytes, src: Source, max_age: timedelta | None, now: datetime,
          skip: list[str] | None = None) -> list[Candidate]:
    d = feedparser.parse(first_items(content))
    if d.bozo and not d.entries:
        raise ValueError(f"not a feed ({d.bozo_exception.__class__.__name__})")
    out = []
    for e in d.entries:
        link = entry_link(e)
        title = clean_text(e.get("title"), 300)
        if not link.startswith(("https://", "http://")) or not title:
            continue
        if skip and any(p in link for p in skip):
            continue
        published = None
        t = e.get("published_parsed") or e.get("updated_parsed")
        if t:
            dt = datetime(*t[:6], tzinfo=timezone.utc)
            if max_age and now - dt > max_age:
                continue
            published = dt.isoformat()
        teaser = clean_text(e.get("summary") or e.get("description"))
        cid = src.id + "-" + hashlib.sha1(link.encode()).hexdigest()[:8]
        url, audio = link, link.lower().split("?")[0].endswith(MEDIA_EXT)
        if audio and d.feed.get("link", "").startswith(("https://", "http://")):
            url = d.feed["link"]  # an episode's audio file is no page to read: show the podcast's page
        out.append(Candidate(cid, src.id, src.name, src.section, src.lang, title, teaser, url,
                             published, src.paywall, src.weight, audio=audio))
    return out


def collect_source(c: httpx.Client, src: Source, known: dict[str, str], max_age: timedelta | None = timedelta(hours=36),
                   now: datetime | None = None, skip: list[str] | None = None) -> SourceResult:
    """Try the configured URL, then a previously discovered one, then auto-discovery."""
    now = now or datetime.now(timezone.utc)
    res = SourceResult(src)
    tried: list[str] = []
    for url in [src.url, known.get(src.id, "")]:
        if url and url not in tried:
            tried.append(url)
            try:
                res.items = parse(http.get(c, url, src.max_mb * 1_000_000).content, src, max_age, now, skip)
                res.feed_url = url
                res.discovered = url != src.url  # came from feeds-discovered.json
                return res
            except (httpx.HTTPError, ValueError) as e:
                res.error = f"{url}: {e}"
    if src.site:
        try:
            for url in discover(c, src.site):
                if url in tried:
                    continue
                tried.append(url)
                try:
                    res.items = parse(http.get(c, url, src.max_mb * 1_000_000).content, src, max_age, now, skip)
                    res.feed_url, res.discovered, res.error = url, True, None
                    return res
                except (httpx.HTTPError, ValueError) as e:
                    res.error = f"{url}: {e}"
            if res.error is None:
                res.error = f"no feed link found on {src.site}"
        except httpx.HTTPError as e:
            res.error = f"{src.site}: {e}"
    elif res.error is None:
        res.error = "no url and no site configured"
    return res


def dedupe(items: list[Candidate]) -> list[Candidate]:
    """Same link or same title (case-insensitive) counts as one; keep the heavier source."""
    seen_url, seen_title, out = set(), set(), []
    for it in sorted(items, key=lambda i: -i.weight):
        key_t = re.sub(r"\W+", " ", it.title.lower()).strip()
        if it.url in seen_url or key_t in seen_title:
            continue
        seen_url.add(it.url)
        seen_title.add(key_t)
        out.append(it)
    return out
