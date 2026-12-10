import json
from datetime import date

from inkpress import topics


def _edition(d, story, topic):
    folder = d / "editions" / story[0]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "edition.json").write_text(json.dumps(
        {"date": story[0], "stories": [{"id": story[1], "section": "Querbeet", "topic": topic}]}))


def _vote(d, day, story, kind):
    with (d / "feedback.jsonl").open("a") as f:
        f.write(json.dumps({"edition": day, "story": story, "kind": kind}) + "\n")


def test_promote_after_three_net_upvotes_then_demote(tmp_path):
    for i, day in enumerate(["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]):
        _edition(tmp_path, (day, f"s{i}"), "Wissenschaft")
    _vote(tmp_path, "2026-12-01", "s0", "up")
    _vote(tmp_path, "2026-12-02", "s1", "up")
    _vote(tmp_path, "2026-12-02", "s1", "down")   # changed mind: only the latest vote counts
    _vote(tmp_path, "2026-12-03", "s2", "up")
    assert topics.update(tmp_path, date(2026, 12, 4))["promoted"] == {}
    _vote(tmp_path, "2026-12-04", "s3", "more")   # old button still counts as ▲
    _vote(tmp_path, "2026-12-02", "s1", "up")
    st = topics.update(tmp_path, date(2026, 12, 5))
    assert st["promoted"] == {"Wissenschaft": "2026-12-05"}
    # votes before the promotion don't count towards demotion
    for i, day in enumerate(["2026-12-06", "2026-12-07", "2026-12-08"]):
        _edition(tmp_path, (day, f"d{i}"), "Wissenschaft")
        _vote(tmp_path, day, f"d{i}", "down")
    st = topics.update(tmp_path, date(2026, 12, 9))
    assert st["promoted"] == {}
    moves = topics.overview(tmp_path, date(2026, 12, 9))["moves"]
    assert [m["move"] for m in moves] == ["zurück nach Querbeet", "eigene Rubrik"]


def test_votes_on_stories_without_topic_are_ignored(tmp_path):
    _edition(tmp_path, ("2026-12-01", "x"), "")
    _vote(tmp_path, "2026-12-01", "x", "up")
    assert topics.votes(tmp_path) == []


def test_votes_on_fixed_sections_do_not_move_topics(tmp_path):
    folder = tmp_path / "editions" / "2026-12-01"
    folder.mkdir(parents=True)
    (folder / "edition.json").write_text(json.dumps(
        {"date": "2026-12-01", "stories": [{"id": "t1", "section": "Tech", "topic": "Wissenschaft"}]}))
    _vote(tmp_path, "2026-12-01", "t1", "up")
    assert topics.votes(tmp_path) == []
