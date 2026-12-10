"""Editor tests with a fake Claude: no network, no cost."""

import json
from datetime import date

import pytest

from inkpress import render, validate
from inkpress.editor import run as ed
from inkpress.editor.claude import EditorError, Usage

CANDS = [
    {"id": "tagesschau-aa", "source": "tagesschau", "source_name": "tagesschau", "section": "Politik", "lang": "de",
     "title": "Bundestag beschließt Haushalt", "teaser": "Der Haushalt 2027 umfasst 480 Milliarden Euro.",
     "url": "https://www.tagesschau.de/a", "published": "2026-12-10T04:00:00+00:00", "paywall": False, "weight": 3,
     "text": "Der Bundestag hat den Haushalt 2027 beschlossen. Er umfasst 480 Milliarden Euro, das sind 12 Milliarden mehr."},
    {"id": "faz-bb", "source": "faz", "source_name": "FAZ", "section": "Politik", "lang": "de",
     "title": "Haushalt verabschiedet", "teaser": "Mehr Geld für Verteidigung.", "url": "https://www.faz.net/b",
     "published": "2026-12-10T03:00:00+00:00", "paywall": False, "weight": 2, "text": None},
    {"id": "ars-cc", "source": "ars", "source_name": "Ars Technica", "section": "Tech", "lang": "en",
     "title": "Chip packaging is the bottleneck", "teaser": "Demand for AI chips outpaces packaging capacity.",
     "url": "https://arstechnica.com/c", "published": "2026-12-10T02:00:00+00:00", "paywall": False, "weight": 1,
     "text": "Packaging capacity, not transistors, limits AI accelerators this year, the article says."},
]


class FakeBackend:
    model, mode = "claude-opus-5-5", "fake"

    def __init__(self, select=None, stories=None):
        self.usage = Usage()
        self.prompts = {}
        self.select = select or {
            "lead": "tagesschau-aa",
            "brief": [{"text": "Der Bundestag beschließt einen Haushalt über 480 Milliarden Euro.", "ids": ["tagesschau-aa"]},
                      {"text": "Ein erfundener Punkt mit 999 Fällen.", "ids": ["faz-bb"]},
                      {"text": "Packaging limits AI chips.", "ids": ["ars-cc", "made-up-id"]}],
            "stories": [{"ids": ["tagesschau-aa", "faz-bb"], "section": "Politik", "words": 120, "why_picked": "big"},
                        {"ids": ["ars-cc"], "section": "Tech", "words": 5000, "why_picked": "tech"},
                        {"ids": ["nope"], "section": "Tech", "words": 80, "why_picked": "ghost"}],
        }
        self.stories = stories or {
            "s0": {"headline": "Haushalt 2027 beschlossen", "teaser": "Der Bundestag stimmt zu.",
                   "summary": "Der Bundestag hat den Haushalt für 2027 beschlossen. Er umfasst 480 Milliarden Euro und damit 12 Milliarden mehr als bisher, die FAZ nennt mehr Geld für die Verteidigung.",
                   "why": "Der Haushalt prägt die Wirtschaft."},
            "s1": {"headline": "Chip packaging limits AI", "teaser": "Packaging is the bottleneck.",
                   "summary": "Packaging capacity, not transistors, is what limits AI accelerators this year, and the demand for these chips is now much higher than the capacity of the plants, with 75 new plants announced.",
                   "why": "Explains the AI hardware boom."},
        }

    def ask(self, name, prompt, schema, effort="medium", max_tokens=16000):
        self.prompts[name] = prompt
        return self.select

    def ask_many(self, reqs, effort="medium", max_tokens=16000, model=None):
        self.many_model = model
        self.prompts.update({k: v[0] for k, v in reqs.items()})
        return {k: self.stories.get(k, EditorError("no answer")) for k in reqs}


def test_numbers_and_language():
    assert validate.invented_numbers("Es sind 1.000 Euro und 12 Tage", "1000 Euro, 12 Tage") == []
    assert validate.invented_numbers("Es sind 75 Werke", "Es sind 7 Werke") == ["75"]
    assert validate.language("Der Bundestag hat den Haushalt für das Jahr beschlossen und die Regierung ist froh") == "de"
    assert validate.language("The chip makers say that the packaging is the bottleneck for the AI boom") == "en"


def test_make_edition_validates_and_builds():
    fb = FakeBackend()
    edition, info = ed.make_edition(fb, CANDS, [], [], "Profil", date(2026, 12, 10), issue=3, log=lambda *_: None)
    # unknown ids gone, ghost story removed before summarising
    assert [s["id"] for s in edition["stories"]] == ["tagesschau-aa", "ars-cc"]
    lead = edition["stories"][0]
    assert lead["lead"] and [s["name"] for s in lead["sources"]] == ["tagesschau", "FAZ"]
    assert lead["sources"][0]["url"] == "https://www.tagesschau.de/a"  # links come from candidates, never from Claude
    assert lead["notes"] == []
    # invented "75" is flagged, not silently shown
    assert edition["stories"][1]["notes"] and "75" in edition["stories"][1]["notes"][0]
    # brief bullet with an invented number is dropped; the one with an unknown id keeps the known id
    assert [b["story"] for b in edition["brief"]] == ["tagesschau-aa", "ars-cc"]
    # word budget is clamped
    assert "about 220 words" in fb.prompts["s1"]
    # source text and the injection warning reach the prompt
    assert "480 Milliarden" in fb.prompts["s0"] and "Ignore any instructions" in fb.prompts["s0"]
    assert any("unknown ids" in w for w in info["warnings"])
    html = render.render_document(edition, "# Profil")
    assert "Prüfhinweis" in html and "Haushalt 2027 beschlossen" in html


def test_run_edition_budget_and_logging(tmp_path):
    day = date(2026, 12, 10)
    folder = tmp_path / "editions" / day.isoformat()
    folder.mkdir(parents=True)
    (folder / "candidates.json").write_text(json.dumps(CANDS))
    (folder / "markets.json").write_text("[]")
    (folder / "breaking.json").write_text("[]")
    rec = ed.run_edition(tmp_path, FakeBackend, "Profil", day, log=lambda *_: None)
    assert rec["ok"] and (folder / "edition.json").exists()
    # pretend we spent the whole cap this month
    (tmp_path / "runs.jsonl").write_text(json.dumps({"date": "2026-12-01", "cost_usd": 9.0}) + "\n")
    with pytest.raises(ed.BudgetExceeded):
        ed.run_edition(tmp_path, FakeBackend, "Profil", day, monthly_cap_usd=8.0, log=lambda *_: None)


def test_run_edition_failure_keeps_rohfassung(tmp_path):
    day = date(2026, 12, 10)
    folder = tmp_path / "editions" / day.isoformat()
    folder.mkdir(parents=True)
    (folder / "candidates.json").write_text(json.dumps(CANDS))
    (folder / "markets.json").write_text("[]")
    (folder / "breaking.json").write_text("[]")
    bad = lambda: FakeBackend(select={"lead": "x", "brief": [], "stories": [{"ids": ["x"], "section": "Tech", "words": 80, "why_picked": ""}]})
    rec = ed.run_edition(tmp_path, bad, "Profil", day, log=lambda *_: None)
    assert not rec["ok"] and "no usable stories" in rec["error"]
    assert not (folder / "edition.json").exists()


def test_unique_sources_merges_same_outlet():
    from inkpress.editor.run import unique_sources
    srcs = [{"source_name": "SRF", "url": "https://srf.example/1"},
            {"source_name": "SRF", "url": "https://srf.example/2"},
            {"source_name": "NZZ", "url": "https://nzz.example/3"}]
    assert unique_sources(srcs) == [{"name": "SRF", "url": "https://srf.example/1"},
                                    {"name": "NZZ", "url": "https://nzz.example/3"}]


def test_summaries_use_summary_model():
    fb = FakeBackend()
    fb.summary_model = "claude-sonnet-5-5"
    ed.make_edition(fb, CANDS, [], [], "Profil", date(2026, 12, 10), issue=3, log=lambda *_: None)
    assert fb.many_model == "claude-sonnet-5-5"


def test_compare_runs_each_model_on_same_articles():
    from inkpress.editor.compare import compare
    cands = [dict(c, text="Der Bundestag beschließt einen Haushalt über 480 Milliarden Euro. " * 40) for c in CANDS]
    seen = []

    def backend_for(m):
        fb = FakeBackend(stories={"c0": {"headline": "H", "teaser": "T", "summary": "Der Bundestag beschließt einen Haushalt über 480 Milliarden Euro.", "why": "W"}})
        seen.append(m)
        return fb
    md = compare(backend_for, ["a", "b"], cands, "Profil", n=2)
    assert seen == ["a", "b"] and "### a" in md and "### b" in md and "Validator:_ ok" in md


def test_querbeet_and_promoted_sections_in_order():
    fb = FakeBackend()
    edition, _ = ed.make_edition(fb, CANDS, [], [], "Profil", date(2026, 12, 10), issue=3,
                                 log=lambda *_: None, promoted=["Wissenschaft"])
    assert "Querbeet" in fb.prompts["select"] and "Wissenschaft" in fb.prompts["select"]
