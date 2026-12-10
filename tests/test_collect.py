"""Collector tests run offline: httpx.MockTransport answers instead of the internet."""

import json
from datetime import date, datetime, timedelta, timezone

import httpx

from inkpress import raw_edition, render
from inkpress.collect import breaking, feeds, http, markets
from inkpress.collect.run import collect_all

NOW = datetime(2026, 12, 10, 5, 0, tzinfo=timezone.utc)

RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>T</title>
<item><title>Neue Brücke &amp; mehr</title><link>https://example.org/a</link>
<description>&lt;p&gt;Ein &lt;b&gt;Anriss&lt;/b&gt; mit HTML.&lt;/p&gt;</description>
<pubDate>Thu, 10 Dec 2026 04:00:00 GMT</pubDate></item>
<item><title>Uralt</title><link>https://example.org/old</link><pubDate>Mon, 01 Dec 2026 04:00:00 GMT</pubDate></item>
<item><title>Böser Link</title><link>javascript:alert(1)</link></item>
</channel></rss>"""

ATOM = """<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom"><title>A</title>
<entry><title>Chip news</title><link href="https://example.com/chip"/><updated>2026-12-10T03:00:00Z</updated>
<summary>Packaging is the bottleneck.</summary></entry></feed>"""

HOME = """<html><head><link rel="alternate" type="application/rss+xml" href="/feed.xml"></head><body>x</body></html>"""

TAGESSCHAU = {"news": [
    {"title": "Eilmeldung: Etwas ist passiert", "breakingNews": True, "date": "2026-12-10T04:12:00.000+01:00",
     "shareURL": "https://www.tagesschau.de/x"},
    {"title": "Normale Meldung", "breakingNews": False}]}

def yahoo(symbol):
    t0 = int(datetime(2025, 12, 10, tzinfo=timezone.utc).timestamp())
    ts = [t0 + i * 86400 for i in range(366)]
    closes = [100 + i * 0.1 for i in range(366)]
    closes[5] = None
    return {"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [{"close": closes}]}}]}}


def handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if url == "https://good.example/rss":
        return httpx.Response(200, text=RSS)
    if url == "https://atom.example/feed":
        return httpx.Response(200, text=ATOM)
    if url == "https://home.example/":
        return httpx.Response(200, text=HOME)
    if url == "https://home.example/feed.xml":
        return httpx.Response(200, text=RSS.replace("example.org", "home.example"))
    if "tagesschau.de/api2u" in url:
        return httpx.Response(200, json=TAGESSCHAU)
    if "finance.yahoo.com" in url:
        return httpx.Response(200, json=yahoo(url))
    if url.startswith("https://example.org/a") or url.startswith("https://home.example/a"):
        return httpx.Response(200, text="<html><body><article><p>" + "Volltext des Artikels. " * 40 + "</p></article></body></html>")
    return httpx.Response(404)


def c():
    return http.client(httpx.MockTransport(handler))


def src(**kw):
    base = dict(id="good", name="Gut", section="Politik", url="https://good.example/rss")
    base.update(kw)
    return feeds.Source(**base)


def test_rss_is_parsed_cleaned_and_filtered():
    r = feeds.collect_source(c(), src(), {}, now=NOW)
    assert r.feed_url == "https://good.example/rss"
    assert [i.title for i in r.items] == ["Neue Brücke & mehr"]  # old item and javascript: link dropped
    assert r.items[0].teaser == "Ein Anriss mit HTML."  # tags and entities stripped


def test_atom_feed():
    r = feeds.collect_source(c(), src(url="https://atom.example/feed", lang="en"), {}, now=NOW)
    assert r.items[0].url == "https://example.com/chip"


def test_auto_discovery_when_url_fails():
    r = feeds.collect_source(c(), src(url="https://broken.example/rss", site="https://home.example/"), {}, now=NOW)
    assert r.discovered and r.feed_url == "https://home.example/feed.xml"
    assert len(r.items) == 1


def test_failure_is_reported_not_raised():
    r = feeds.collect_source(c(), src(url="https://broken.example/rss"), {}, now=NOW)
    assert r.feed_url is None and "404" in r.error


def test_breaking_only_flagged_items():
    items = breaking.fetch(c(), "https://www.tagesschau.de/api2u/news/")
    assert items == [{"time": "04:12", "text": "Eilmeldung: Etwas ist passiert", "source": "tagesschau",
                      "url": "https://www.tagesschau.de/x"}]


def test_markets_summary():
    out = markets.fetch_markets(c(), {"provider": "yahoo", "items": [{"name": "STOXX Europe 600", "symbol": "EXSA.DE"}]})
    m = out[0]
    assert "error" not in m
    assert m["last"] == round(100 + 365 * 0.1, 2)
    assert len(m["series"]) == 29  # daily closes of the trailing 4 weeks (fixture: one per day)
    assert m["change_day_pct"] > 0


def test_dedupe_keeps_heavier_source():
    a = feeds.Candidate("a-1", "a", "A", "Politik", "de", "Gleiche Nachricht", "", "https://x/1", None, False, 1)
    b = feeds.Candidate("b-1", "b", "B", "Politik", "de", "gleiche Nachricht!", "", "https://y/2", None, False, 3)
    assert [i.source for i in feeds.dedupe([a, b])] == ["b"]


def test_collect_all_and_raw_edition_render(tmp_path, monkeypatch):
    cfg = {
        "sources": [
            {"id": "good", "name": "Gut", "section": "Politik", "url": "https://good.example/rss", "weight": 3},
            {"id": "home", "name": "Heim", "section": "Lokal", "site": "https://home.example/"},
            {"id": "pay", "name": "Bezahl", "section": "Wirtschaft & Finanzen", "url": "https://broken.example/x",
             "paywall": True},
        ],
        "breaking": {"url": "https://www.tagesschau.de/api2u/news/"},
        "markets": {"provider": "yahoo", "items": [{"name": "Gold", "symbol": "4GLD.DE"}]},
    }
    monkeypatch.setattr(feeds, "load_config", lambda path=None: cfg)
    import inkpress.collect.run as run_mod
    monkeypatch.setattr(run_mod.feeds, "load_config", lambda path=None: cfg)
    monkeypatch.setattr(raw_edition, "load_config", lambda path=None: cfg)
    report = collect_all(tmp_path, date(2026, 12, 10), transport=httpx.MockTransport(handler), log=lambda *_: None, now=NOW)
    assert report["candidates"] == 1  # "home" repeats the same headline: deduped
    assert [s["id"] for s in report["sources"] if s["error"]] == ["pay"]
    assert json.loads((tmp_path / "feeds-discovered.json").read_text()) == {"home": "https://home.example/feed.xml"}

    day = tmp_path / "editions" / "2026-12-10"
    cands = json.loads((day / "candidates.json").read_text())
    assert any(c["text"] for c in cands)  # full text extracted for free articles
    ed = raw_edition.build(cands, json.loads((day / "markets.json").read_text()),
                           json.loads((day / "breaking.json").read_text()), date(2026, 12, 10), issue=1)
    assert ed["weekday"] == "Donnerstag" and ed["stories"][0]["lead"]
    html = render.render_document(ed, "# Profil")
    assert "Rohfassung" in html and "Eilmeldung: Etwas ist passiert" in html


def test_skip_patterns_and_size_limit():
    rss = RSS.replace("https://example.org/a", "https://example.org/video/a")
    t = httpx.MockTransport(lambda r: httpx.Response(200, text=rss))
    r = feeds.collect_source(http.client(t), src(), {}, now=NOW, skip=["/video/"])
    assert r.items == []
    big = httpx.MockTransport(lambda r: httpx.Response(200, text=RSS + " " * 6_000_000))
    assert feeds.collect_source(http.client(big), src(), {}, now=NOW).feed_url is None
    assert feeds.collect_source(http.client(big), src(max_mb=15), {}, now=NOW).feed_url is not None


def test_first_items_cuts_long_feeds():
    items = "".join(f"<item><title>T{i}</title><link>https://e.org/{i}</link></item>" for i in range(100))
    xml = f'<?xml version="1.0"?><rss version="2.0"><channel><title>P</title>{items}<item><title>broken &bad;</title></item></channel></rss>'
    cut = feeds.first_items(xml.encode(), 10)
    d = feeds.feedparser.parse(cut)
    assert [e.title for e in d.entries] == [f"T{i}" for i in range(10)]
    assert feeds.first_items(b"<rss><channel><item></item></channel></rss>", 10).endswith(b"</channel></rss>")


def test_podcast_episode_without_link_uses_enclosure():
    xml = """<?xml version="1.0"?><rss version="2.0"><channel><title>P</title>
<item><title>#621 Folge</title><guid isPermaLink="false">abc-123</guid>
<enclosure url="https://traffic.example/ep621.mp3" type="audio/mpeg" length="1"/>
<pubDate>Thu, 10 Dec 2026 04:00:00 GMT</pubDate><description>Shownotes</description></item></channel></rss>"""
    t = httpx.MockTransport(lambda r: httpx.Response(200, text=xml))
    r = feeds.collect_source(http.client(t), src(), {}, now=NOW)
    assert [i.url for i in r.items] == ["https://traffic.example/ep621.mp3"]
    assert r.items[0].audio


def test_podcast_episode_links_to_show_page_not_mp3():
    xml = """<?xml version="1.0"?><rss version="2.0"><channel><title>P</title><link>https://show.example/</link>
<item><title>#622 Folge</title><guid isPermaLink="false">abc-124</guid>
<enclosure url="https://traffic.example/ep622.mp3" type="audio/mpeg" length="1"/>
<pubDate>Thu, 10 Dec 2026 04:00:00 GMT</pubDate></item></channel></rss>"""
    t = httpx.MockTransport(lambda r: httpx.Response(200, text=xml))
    r = feeds.collect_source(http.client(t), src(), {}, now=NOW)
    assert [i.url for i in r.items] == ["https://show.example/"]
    assert r.items[0].audio


def test_markets_trailing_four_weeks():
    from inkpress.collect.markets import summarise
    day = 86400
    times = [i * day for i in range(60)]          # 60 daily closes
    closes = [100.0 + i for i in range(60)]
    m = summarise(times, closes)
    assert m["series"][0] == 100.0 + 31            # close exactly 28 days before the last one
    assert len(m["series"]) == 29 and m["series"][-1] == 159.0
    assert m["change_window_pct"] == round((159 / 131 - 1) * 100, 1)
    assert m["window_days"] == 28


def test_consent_wall_is_not_an_article():
    from inkpress.collect.articles import looks_like_consent
    assert looks_like_consent("Wir und unsere Partner nutzen Cookies. Mit Ihrer Zustimmung … oder golem pur-Abo.")
    assert not looks_like_consent("Der Bundestag hat am Donnerstag den Haushalt beschlossen. " * 80)


def test_consent_notice_inside_article_is_kept():
    from inkpress.collect.articles import looks_like_consent
    text = "SSD-Preise steigen weiter. " * 40 + "Mit Ihrer Zustimmung wird hier ein externes Video geladen. Datenschutzerklärung"
    assert not looks_like_consent(text[:2900])


def test_article_split_over_several_blocks_is_joined():
    from inkpress.collect.articles import _multi_block
    para = "<p>" + "Relativity Space plant den Erstflug Mitte 2027 und hat Aufträge über sieben Milliarden. " * 6 + "</p>"
    page = ("<html><body><article><div class='post-content first'>" + para + "</div><aside>Ad</aside>"
            "<div class='post-content'>" + para.replace("Relativity", "Zweiter Teil:") + "</div></article></body></html>")
    out = _multi_block(page, "kurz")
    assert "Zweiter Teil" in out and "Relativity" in out
