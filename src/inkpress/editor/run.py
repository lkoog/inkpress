"""Make today's edition: candidates → Claude (select, summarise) → checks → edition.json.

Order of a run:
1. budget check (monthly cap) — over the cap, no Claude call at all
2. pre-filter candidates in code (newest per source, short teasers) to keep the input small
3. Claude call 1: select (one request)
4. Claude call 2: summarise (one request per story, as one batch)
5. validate, build edition.json, log run.json + runs.jsonl
If anything fails, the caller keeps the Rohfassung.
"""

from __future__ import annotations

import json
from datetime import date as Date
from datetime import datetime, timezone
from pathlib import Path

from .. import validate
from ..collect.feeds import load_config
from ..paper import load_paper
from ..raw_edition import german_date
from .. import topics
from ..topics import QUERBEET, TOPICS
from .claude import EditorError

PROMPTS = Path(__file__).parent / "prompts"
PER_SOURCE = 6          # newest items per source that Claude gets to see
TEASER = 220            # characters of teaser in the select prompt
TEXT = 8000             # characters of article text per source in a summary request
READING_MINUTES = 10
WORDS_PER_MINUTE = 220


class BudgetExceeded(RuntimeError):
    pass


def month_spend(data_dir: Path, today: Date) -> float:
    ledger = data_dir / "runs.jsonl"
    if not ledger.exists():
        return 0.0
    total = 0.0
    for line in ledger.read_text().splitlines():
        r = json.loads(line)
        if r.get("date", "")[:7] == today.isoformat()[:7]:
            total += r.get("cost_usd", 0.0)
    return total


def prefilter(cands: list[dict]) -> list[dict]:
    by_src: dict[str, list[dict]] = {}
    for c in cands:
        by_src.setdefault(c["source"], []).append(c)
    out = []
    for items in by_src.values():
        items.sort(key=lambda c: c.get("published") or "", reverse=True)
        out += items[:PER_SOURCE]
    return out


def unique_sources(srcs: list[dict]) -> list[dict]:
    """One entry per source name (the first, most informative article's link), so a story
    built from three SRF articles reads "SRF", not "SRF · SRF · SRF"."""
    out, seen = [], set()
    for c in srcs:
        if c["source_name"] not in seen:
            seen.add(c["source_name"])
            out.append({"name": c["source_name"], "url": c["url"]})
    return out


def select_schema(sections: list[str]) -> dict:
    ids = {"type": "array", "items": {"type": "string"}}
    topic = {"type": "string", "enum": [""] + TOPICS}
    return {
        "type": "object",
        "properties": {
            "lead": {"type": "string"},
            "brief": {"type": "array", "items": {
                "type": "object",
                "properties": {"text": {"type": "string"}, "ids": ids},
                "required": ["text", "ids"], "additionalProperties": False}},
            "stories": {"type": "array", "items": {
                "type": "object",
                "properties": {"ids": ids, "section": {"type": "string", "enum": sections},
                               "topic": topic,
                               "words": {"type": "integer"}, "why_picked": {"type": "string"}},
                "required": ["ids", "section", "topic", "words", "why_picked"], "additionalProperties": False}},
        },
        "required": ["lead", "brief", "stories"], "additionalProperties": False,
    }


STORY_SCHEMA = {
    "type": "object",
    "properties": {k: {"type": "string"} for k in ("headline", "teaser", "summary", "why")},
    "required": ["headline", "teaser", "summary", "why"], "additionalProperties": False,
}


def _cand_line(c: dict) -> str:
    teaser = (c.get("teaser") or "")[:TEASER]
    pay = " [Paywall]" if c.get("paywall") else ""
    return f"{c['id']} | {c['source_name']}{pay} | {c['section']} | {c['lang']} | {(c.get('published') or '')[:16]} | {c['title']} — {teaser}"


def _source_block(c: dict) -> str:
    body = c.get("teaser") or ""
    if c.get("text") and not c.get("paywall"):
        body = c["text"][:TEXT]
    return (f'<source id="{c["id"]}" name="{c["source_name"]}" lang="{c["lang"]}">\n'
            f"Titel: {c['title']}\n{body}\n</source>")


def make_edition(backend, candidates: list[dict], markets: list[dict], breaking: list[dict],
                 profile: str, day: Date, issue: int, log=print,
                 promoted: list[str] | tuple = ()) -> tuple[dict, dict]:
    sections = []
    for s in load_config()["sources"]:
        if s["section"] not in sections and s["section"] != QUERBEET:
            sections.append(s["section"])
    # topics the reader voted up get their own section, then Querbeet comes last
    sections += [t for t in promoted if t not in sections] + [QUERBEET]
    pool = prefilter(candidates)
    by_id = {c["id"]: c for c in pool}
    log(f"  {len(pool)} of {len(candidates)} candidates go to Claude")

    # 1. select
    prompt = (PROMPTS / "select.md").read_text().format(
        reading_minutes=READING_MINUTES, word_budget=READING_MINUTES * WORDS_PER_MINUTE,
        sections=", ".join(sections), profile=profile, querbeet=QUERBEET,
        topics=", ".join(TOPICS),
        promoted=", ".join(promoted) or "(none yet)",
        candidates="\n".join(_cand_line(c) for c in pool))
    sel = backend.ask("select", prompt, select_schema(sections), effort="medium")
    warnings: list[str] = []

    # code check: only ids we know survive
    stories_in = []
    for st in sel.get("stories", []):
        ids = [i for i in st["ids"] if i in by_id]
        if len(ids) < len(st["ids"]):
            warnings.append(f"unknown ids dropped: {set(st['ids']) - set(ids)}")
        if ids:
            topic = st.get("topic") if st.get("topic") in TOPICS else ""
            if st["section"] == QUERBEET and not topic:
                warnings.append(f"querbeet story {ids[0]} without topic")
            stories_in.append({**st, "topic": topic, "ids": ids[:3], "words": max(60, min(220, int(st["words"])))})
    if not stories_in:
        raise EditorError("select returned no usable stories")

    # 2. summarise, one request per story
    reqs = {}
    for n, st in enumerate(stories_in):
        first = by_id[st["ids"][0]]
        lang = first["lang"]
        reqs[f"s{n}"] = ((PROMPTS / "summarise.md").read_text().format(
            language_name="German" if lang == "de" else "English", words=st["words"], profile=profile,
            sources="\n\n".join(_source_block(by_id[i]) for i in st["ids"])), STORY_SCHEMA)
    results = backend.ask_many(reqs, effort="medium", model=getattr(backend, "summary_model", None))

    # 3. validate + build
    stories = []
    lead_id = sel.get("lead") if sel.get("lead") in by_id else None
    for n, st in enumerate(stories_in):
        res = results.get(f"s{n}")
        srcs = [by_id[i] for i in st["ids"]]
        if not isinstance(res, dict):
            warnings.append(f"story {st['ids'][0]} dropped: {res}")
            continue
        source_text = " ".join(f"{c['title']} {c.get('teaser') or ''} {c.get('text') or ''}" for c in srcs)
        keep, notes = validate.check_story(res, source_text, srcs[0]["lang"])
        if not keep:
            warnings.append(f"story {st['ids'][0]} dropped: {notes}")
            continue
        words = len(res["summary"].split())
        stories.append({
            "id": st["ids"][0], "section": st["section"], "topic": st.get("topic", ""), "lang": srcs[0]["lang"],
            "lead": lead_id in st["ids"],
            "headline": res["headline"].strip(), "teaser": res.get("teaser", "").strip(),
            "summary": res["summary"].strip(), "why": res.get("why", "").strip(),
            "minutes": max(1, round(words / WORDS_PER_MINUTE)),
            "paywall": all(c.get("paywall") or not c.get("text") for c in srcs) and any(c.get("paywall") for c in srcs),
            "sources": unique_sources(srcs),
            "notes": notes, "why_picked": st.get("why_picked", ""),
        })
        if notes:
            warnings.append(f"story {st['ids'][0]}: {notes}")
    if not stories:
        raise EditorError("all stories failed the checks")
    if not any(s["lead"] for s in stories):
        stories[0]["lead"] = True
    # lead story first
    stories.sort(key=lambda s: not s["lead"])

    kept = {s["id"] for s in stories}
    story_of = {i: st["ids"][0] for st in stories_in for i in st["ids"]}
    brief = []
    for b in sel.get("brief", [])[:7]:
        ids = [i for i in b["ids"] if i in by_id]
        if not ids:
            continue
        teasers = " ".join(f"{by_id[i]['title']} {by_id[i].get('teaser') or ''}" for i in ids)
        bad = validate.invented_numbers(b["text"], teasers)
        if bad:
            warnings.append(f"brief bullet dropped, numbers not in source: {bad}")
            continue
        target = next((story_of[i] for i in ids if story_of.get(i) in kept), None)
        brief.append({"text": b["text"], "story": target, "sources": sorted({by_id[i]["source_name"] for i in ids})})

    weekday, date_text = german_date(day)
    edition = {
        **load_paper(), "sample": False, "raw": False,
        "date": day.isoformat(), "weekday": weekday, "date_text": date_text, "issue": issue,
        "reading_minutes": sum(s["minutes"] for s in stories),
        "breaking": breaking[:2],
        "markets": [m for m in markets if "error" not in m],
        "markets_note": "Schlusskurse via ETF (Xetra, EUR) · 4 Wochen",
        "brief": brief,
        "sections": [s for s in sections if any(st["section"] == s for st in stories)],
        "stories": stories,
        "changelog": [],
    }
    run = {"warnings": warnings, "stories": len(stories), "candidates_sent": len(pool)}
    return edition, run


def run_edition(data_dir: Path, backend_factory, profile: str, day: Date | None = None,
                monthly_cap_usd: float = 8.0, log=print) -> dict:
    """Full run with budget guard and logging. Returns the run record."""
    day = day or Date.today()
    folder = data_dir / "editions" / day.isoformat()
    started = datetime.now(timezone.utc)
    record = {"date": day.isoformat(), "started": started.isoformat(timespec="seconds"), "ok": False}
    spent = month_spend(data_dir, day)
    if spent >= monthly_cap_usd:
        record.update(error=f"monthly cap reached: ${spent:.2f} of ${monthly_cap_usd:.2f}", cost_usd=0.0)
        _log_run(data_dir, folder, record)
        raise BudgetExceeded(record["error"])
    backend = backend_factory()
    promoted = list(topics.update(data_dir, day, log=log)["promoted"])
    try:
        cands = json.loads((folder / "candidates.json").read_text())
        edition, info = make_edition(
            backend, cands, json.loads((folder / "markets.json").read_text()),
            json.loads((folder / "breaking.json").read_text()), profile, day,
            issue=len([p for p in (data_dir / "editions").iterdir() if p.is_dir()]), log=log,
            promoted=promoted)
        (folder / "edition.json").write_text(json.dumps(edition, ensure_ascii=False, indent=1), encoding="utf-8")
        record.update(ok=True, **info)
    except EditorError as e:
        record["error"] = str(e)
    finally:
        u = backend.usage
        record.update(model=backend.model, summary_model=getattr(backend, "summary_model", backend.model),
                      mode=backend.mode, input_tokens=u.input_tokens,
                      output_tokens=u.output_tokens, cost_usd=round(u.cost_usd, 4), calls=u.calls,
                      seconds=round((datetime.now(timezone.utc) - started).total_seconds()))
        _log_run(data_dir, folder, record)
    return record


def _log_run(data_dir: Path, folder: Path, record: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "run.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    with (data_dir / "runs.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({k: record.get(k) for k in ("date", "ok", "cost_usd", "model", "mode", "error",
                                                     "input_tokens", "output_tokens", "seconds", "calls")}) + "\n")
