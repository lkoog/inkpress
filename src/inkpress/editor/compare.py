"""Compare models on the same summaries: a tiny eval before switching models.

Picks one candidate with full text per section (newest first), asks each model for the
same summary (same prompt as the real edition) and writes a side-by-side Markdown file
with the source link, the outputs, the validator's notes and the cost per model.
"""

from __future__ import annotations

import json
from pathlib import Path

from .. import validate
from .run import PROMPTS, STORY_SCHEMA, _source_block


def pick(candidates: list[dict], n: int) -> list[dict]:
    out, seen = [], set()
    for c in sorted(candidates, key=lambda c: c.get("published") or "", reverse=True):
        if c.get("text") and not c.get("paywall") and c["section"] not in seen and len(c["text"]) > 1500:
            seen.add(c["section"])
            out.append(c)
        if len(out) == n:
            break
    return out


def compare(backend_for, models: list[str], candidates: list[dict], profile: str, n: int = 4,
            words: int = 150) -> str:
    picked = pick(candidates, n)
    reqs = {f"c{i}": ((PROMPTS / "summarise.md").read_text().format(
        language_name="German" if c["lang"] == "de" else "English", words=words, profile=profile,
        sources=_source_block(c)), STORY_SCHEMA) for i, c in enumerate(picked)}
    results, costs = {}, {}
    for m in models:
        b = backend_for(m)
        results[m] = b.ask_many(reqs, effort="medium")
        costs[m] = b.usage
    lines = ["# Model comparison", ""]
    for m in models:
        u = costs[m]
        lines.append(f"- **{m}**: {u.input_tokens} tokens in, {u.output_tokens} out, ${u.cost_usd:.3f}")
    for i, c in enumerate(picked):
        lines += ["", f"## {c['section']}: {c['title']}", f"Source: {c['source_name']}, {c['url']}", ""]
        for m in models:
            r = results[m].get(f"c{i}")
            lines.append(f"### {m}")
            if not isinstance(r, dict):
                lines += [f"_failed: {r}_", ""]
                continue
            _, notes = validate.check_story(r, f"{c['title']} {c.get('teaser') or ''} {c['text']}", c["lang"])
            lines += [f"**{r['headline']}**", "", r["summary"], "", f"_Warum wichtig:_ {r['why']}",
                      f"_Validator:_ {'; '.join(notes) or 'ok'}", ""]
    return "\n".join(lines)


def newest_candidates(data_dir: Path) -> list[dict]:
    days = sorted((p for p in (data_dir / "editions").iterdir() if (p / "candidates.json").exists()), reverse=True)
    if not days:
        raise SystemExit("no candidates.json yet: run `inkpress collect` first")
    return json.loads((days[0] / "candidates.json").read_text())
