"""Querbeet: topics outside the reader's fixed sections that can earn a section of their own.

Plain code, no AI, so it is predictable:
- Every Querbeet story carries one topic from TOPICS (Claude picks it from this fixed list).
- Each ▲ on a story counts +1 for its topic, each ▼ -1. Only the latest vote per story counts.
- A topic is PROMOTED (own section) when its votes in the last 30 days sum to +3 or more.
- A promoted topic is DEMOTED (back to Querbeet) when the votes since its promotion sum to -3.
- The six fixed sections never move.
State lives in data/profile/topics.json, every move is appended to topics-log.jsonl.
"""

from __future__ import annotations

import json
from datetime import date as Date, timedelta
from pathlib import Path

TOPICS = ["Wissenschaft", "Gesundheit", "Kultur", "Sport", "Reise", "Essen & Trinken",
          "Auto & Verkehr", "Gesellschaft", "Natur & Klima", "Geschichte"]
QUERBEET = "Querbeet"
PROMOTE_AT = 3
DEMOTE_AT = -3
WINDOW_DAYS = 30
VALUE = {"up": 1, "more": 1, "down": -1, "less": -1}  # "more"/"less" = old buttons


def _story_topics(data_dir: Path) -> dict[tuple[str, str], str]:
    out = {}
    root = data_dir / "editions"
    if not root.exists():
        return out
    for f in root.glob("*/edition.json"):
        ed = json.loads(f.read_text(encoding="utf-8"))
        for s in ed.get("stories", []):
            # only Querbeet stories and stories in a promoted topic's own section count;
            # votes on the fixed sections feed the reader profile, not the topics
            if s.get("topic") in TOPICS and s.get("section") in (QUERBEET, s["topic"]):
                out[(ed.get("date", f.parent.name), s["id"])] = s["topic"]
    return out


def votes(data_dir: Path) -> list[dict]:
    """Latest vote per (edition, story) on stories that have a topic."""
    fb = data_dir / "feedback.jsonl"
    if not fb.exists():
        return []
    topic_of = _story_topics(data_dir)
    latest: dict[tuple[str, str], dict] = {}
    for line in fb.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        f = json.loads(line)
        key = (f.get("edition", ""), f.get("story", ""))
        if f.get("kind") in VALUE and key in topic_of:
            latest[key] = {"date": key[0], "topic": topic_of[key], "value": VALUE[f["kind"]]}
    return list(latest.values())


def load_state(data_dir: Path) -> dict:
    f = data_dir / "profile" / "topics.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"promoted": {}}


def update(data_dir: Path, today: Date, log=print) -> dict:
    """Recount, promote/demote, save. Returns {"promoted": {topic: since}, "scores": {...}}."""
    state = load_state(data_dir)
    promoted: dict[str, str] = state.get("promoted", {})
    vs = votes(data_dir)
    since_30 = (today - timedelta(days=WINDOW_DAYS)).isoformat()
    scores = {}
    changes = []
    for t in TOPICS:
        recent = sum(v["value"] for v in vs if v["topic"] == t and v["date"] >= since_30)
        if t in promoted:
            since = sum(v["value"] for v in vs if v["topic"] == t and v["date"] >= promoted[t])
            scores[t] = since
            if since <= DEMOTE_AT:
                del promoted[t]
                changes.append({"date": today.isoformat(), "topic": t, "move": "zurück nach Querbeet", "score": since})
        else:
            scores[t] = recent
            if recent >= PROMOTE_AT:
                promoted[t] = today.isoformat()
                changes.append({"date": today.isoformat(), "topic": t, "move": "eigene Rubrik", "score": recent})
    folder = data_dir / "profile"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "topics.json").write_text(json.dumps({"promoted": promoted}, ensure_ascii=False, indent=1), encoding="utf-8")
    if changes:
        with (folder / "topics-log.jsonl").open("a", encoding="utf-8") as f:
            for c in changes:
                f.write(json.dumps(c, ensure_ascii=False) + "\n")
                log(f"  topic {c['topic']}: {c['move']} (score {c['score']})")
    return {"promoted": promoted, "scores": scores}


def overview(data_dir: Path, today: Date) -> dict:
    """For the Redaktion tab: score and status per topic, plus the move log (newest first)."""
    state = load_state(data_dir)
    promoted = state.get("promoted", {})
    vs = votes(data_dir)
    since_30 = (today - timedelta(days=WINDOW_DAYS)).isoformat()
    rows = []
    for t in TOPICS:
        if t in promoted:
            score = sum(v["value"] for v in vs if v["topic"] == t and v["date"] >= promoted[t])
            rows.append({"topic": t, "score": score, "status": f"eigene Rubrik seit {promoted[t]}",
                         "next": f"zurück bei {DEMOTE_AT}"})
        else:
            score = sum(v["value"] for v in vs if v["topic"] == t and v["date"] >= since_30)
            rows.append({"topic": t, "score": score, "status": "Querbeet", "next": f"eigene Rubrik bei +{PROMOTE_AT}"})
    log_f = data_dir / "profile" / "topics-log.jsonl"
    moves = [json.loads(x) for x in log_f.read_text(encoding="utf-8").splitlines() if x.strip()][::-1] if log_f.exists() else []
    return {"rows": sorted(rows, key=lambda r: -r["score"]), "moves": moves[:10]}
