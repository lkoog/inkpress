"""Run all collectors for one day and write the results to data/editions/<date>/."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date as Date
from datetime import datetime, timezone
from pathlib import Path

import httpx

from . import articles, breaking, feeds, http, markets

TEXT_PER_SOURCE = 6
MEDIA = (".mp3", ".m4a", ".mp4", ".ogg", ".wav")  # audio/video: nothing to extract  # fetch full text only for the newest few per source (politeness + speed)


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)  # atomic: a reader never sees a half-written file


def collect_all(data_dir: Path, day: Date | None = None, with_text: bool = True,
                transport: httpx.BaseTransport | None = None, log=print, now: datetime | None = None) -> dict:
    day = day or Date.today()
    out_dir = data_dir / "editions" / day.isoformat()
    cfg = feeds.load_config()
    sources = [feeds.Source(**s) for s in cfg["sources"]]
    known_file = data_dir / "feeds-discovered.json"
    known = json.loads(known_file.read_text()) if known_file.exists() else {}
    report: dict = {"started": datetime.now(timezone.utc).isoformat(timespec="seconds"), "sources": []}

    with http.client(transport) as c:
        all_items: list[feeds.Candidate] = []
        for src in sources:
            r = feeds.collect_source(c, src, known, now=now, skip=cfg.get("skip_url_patterns", []))
            status = "ok" if r.feed_url else "FAILED"
            log(f"  {status:6} {src.id:16} {len(r.items):3} items  {r.feed_url or r.error}")
            report["sources"].append({"id": src.id, "feed_url": r.feed_url, "discovered": r.discovered,
                                      "items": len(r.items), "error": None if r.feed_url else r.error})
            if r.discovered and r.feed_url:
                known[src.id] = r.feed_url
            all_items.extend(r.items)
        _write(known_file, known)

        items = feeds.dedupe(all_items)
        if with_text:
            todo = []
            for src in sources:
                if src.paywall:
                    continue
                mine = sorted((i for i in items if i.source == src.id and not i.audio and not i.url.lower().endswith(MEDIA)),
                              key=lambda i: i.published or "", reverse=True)
                todo.extend(mine[:TEXT_PER_SOURCE])
            log(f"  extracting text of {len(todo)} free articles …")
            with ThreadPoolExecutor(max_workers=6) as pool:
                for it, text in zip(todo, pool.map(lambda i: articles.extract(c, i.url), todo)):
                    it.text = text
            # the same "text" for several articles of one source = a wall page, not articles
            by_src: dict[str, list] = {}
            for it in todo:
                if it.text:
                    by_src.setdefault((it.source, it.text[:300]), []).append(it)
            for same in by_src.values():
                if len(same) > 1:
                    for it in same:
                        it.text = None

        try:
            br = breaking.fetch(c, cfg["breaking"]["url"], cfg["breaking"].get("name", "tagesschau"))
            report["breaking"] = {"ok": True, "items": len(br)}
        except (httpx.HTTPError, ValueError) as e:
            br, report["breaking"] = [], {"ok": False, "error": str(e)[:200]}
        mk = markets.fetch_markets(c, cfg["markets"])
        report["markets"] = [{"name": m["name"], "ok": "error" not in m, "error": m.get("error")} for m in mk]

    _write(out_dir / "candidates.json", [i.to_dict() for i in items])
    _write(out_dir / "breaking.json", br)
    _write(out_dir / "markets.json", mk)
    report["candidates"] = len(items)
    report["finished"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _write(out_dir / "collect-report.json", report)
    return report
