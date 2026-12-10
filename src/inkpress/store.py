"""Where things live in the data folder (/data on the Pi, data-dev/ on the Mac)."""

from __future__ import annotations

import json
from pathlib import Path


def newest_edition(data_dir: Path) -> Path | None:
    """Newest edition.json (Claude) or edition-raw.json (no Claude) under data/editions/."""
    root = data_dir / "editions"
    if not root.exists():
        return None
    for day in sorted((p for p in root.iterdir() if p.is_dir()), reverse=True):
        for name in ("edition.json", "edition-raw.json"):
            if (day / name).exists():
                return day / name
    return None


def newest_run_detail(data_dir: Path) -> dict | None:
    """The newest run.json (full record incl. tokens and every Claude call)."""
    root = data_dir / "editions"
    if not root.exists():
        return None
    for day in sorted((p for p in root.iterdir() if p.is_dir()), reverse=True):
        f = day / "run.json"
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8"))
    return None


def recent_runs(data_dir: Path, n: int = 10) -> list[dict]:
    ledger = data_dir / "runs.jsonl"
    if not ledger.exists():
        return []
    lines = [line for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [json.loads(line) for line in lines[-n:]][::-1]


def cost_breakdown(run: dict | None) -> list[dict]:
    """Where a run's money went: the select call, the summaries (one call per story) and
    the total, each with input/output tokens and $. Output (incl. thinking) costs 5x input
    on Opus, so the split shows which lever matters."""
    if not run or not run.get("calls"):
        return []
    groups: dict[str, dict] = {}
    for c in run["calls"]:
        name = "Auswahl" if c["call"] == "select" else "Zusammenfassungen"
        g = groups.setdefault(name, {"name": name, "n": 0, "in": 0, "out": 0, "usd": 0.0})
        g["n"] += 1
        g["in"] += c.get("in", 0)
        g["out"] += c.get("out", 0)
        g["usd"] += c.get("usd", 0.0)
    rows = list(groups.values())
    rows.append({"name": "Summe", "n": sum(r["n"] for r in rows), "in": sum(r["in"] for r in rows),
                 "out": sum(r["out"] for r in rows), "usd": sum(r["usd"] for r in rows)})
    return rows


def month_cost(runs: list[dict], month: str) -> float:
    return sum(r.get("cost_usd") or 0.0 for r in runs if (r.get("date") or "")[:7] == month)
