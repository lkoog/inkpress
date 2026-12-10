"""Command line.

  inkpress dev               serve the newspaper on the local network (newest edition, else the sample)
  inkpress export OUT        write a static copy (no server, feedback stays in the browser)
  inkpress feeds check       test every source in newspaper/feeds.yaml
  inkpress collect           fetch everything for today and build a 'Rohfassung' (no Claude)
"""

from __future__ import annotations

import argparse
import json
import shutil
import socket
from datetime import date as Date
from pathlib import Path

from . import render
from .store import newest_edition

DEFAULT_DATA = render.PROJECT_DIR / "data-dev"


def local_hostname() -> str:
    """The Bonjour name other devices use (e.g. My-Mac.local).

    On macOS `hostname` can differ from the Bonjour name; scutil asks the system for it.
    """
    try:
        import subprocess

        name = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True,
                              timeout=2).stdout.strip()
        if name:
            return name + ".local"
    except (OSError, subprocess.SubprocessError):
        pass
    host = socket.gethostname()
    return host if host.endswith(".local") else host + ".local"


def main() -> None:
    p = argparse.ArgumentParser(prog="inkpress")
    sub = p.add_subparsers(dest="cmd", required=True)

    dev = sub.add_parser("dev", help="serve the newspaper on the local network")
    dev.add_argument("--port", type=int, default=8099)
    dev.add_argument("--edition", type=Path, help="edition JSON (default: newest in --data, else the sample)")
    dev.add_argument("--sample", action="store_true", help="always show the sample edition")
    dev.add_argument("--data", type=Path, default=DEFAULT_DATA)

    exp = sub.add_parser("export", help="write a static copy")
    exp.add_argument("out", type=Path)
    exp.add_argument("--edition", type=Path)

    fd = sub.add_parser("feeds", help="work with newspaper/feeds.yaml")
    fd.add_argument("action", choices=["check"])
    fd.add_argument("--data", type=Path, default=DEFAULT_DATA)

    col = sub.add_parser("collect", help="fetch today's sources and build a Rohfassung")
    col.add_argument("--data", type=Path, default=DEFAULT_DATA)
    col.add_argument("--no-text", action="store_true", help="skip full-text extraction (faster)")

    ed = sub.add_parser("edition", help="let Claude make today's edition from the collected candidates")
    ed.add_argument("--data", type=Path, default=DEFAULT_DATA)
    ed.add_argument("--sync", action="store_true", help="normal API calls instead of a batch (faster, 2x price)")
    ed.add_argument("--model", default=None, help="default: claude-opus-5-5")
    ed.add_argument("--summary-model", default=None, help="model for the summaries (default: same as --model)")
    ed.add_argument("--cap", type=float, default=8.0, help="monthly spend cap in USD (default 8)")
    ed.add_argument("--collect", action="store_true", help="run `collect` first")

    cmp_ = sub.add_parser("compare", help="summarise the same articles with several models (tiny eval)")
    cmp_.add_argument("--data", type=Path, default=DEFAULT_DATA)
    cmp_.add_argument("--models", default="claude-opus-5-5,claude-sonnet-5-5")
    cmp_.add_argument("--n", type=int, default=4, help="articles, one per section")
    cmp_.add_argument("--sync", action="store_true", help="normal API calls instead of a batch (2x price)")
    cmp_.add_argument("--out", type=Path, default=Path("compare.md"))

    args = p.parse_args()

    if args.cmd == "dev":
        import uvicorn

        from .app import create_app

        print(f"\n  Edition: {'sample' if args.sample else (args.edition or newest_edition(args.data) or 'sample')}")
        print(f"  On the iPad (same Wi-Fi): http://{local_hostname()}:{args.port}/\n")
        # 0.0.0.0 = listen on all network interfaces, so other devices in the LAN can connect.
        uvicorn.run(create_app(args.data, args.edition, sample=args.sample), host="0.0.0.0", port=args.port)

    elif args.cmd == "export":
        args.out.mkdir(parents=True, exist_ok=True)
        html = render.render_document(render.load_edition(args.edition),
                                      render.SEED_PROFILE.read_text(encoding="utf-8"), static=True)
        (args.out / "index.html").write_text(html, encoding="utf-8")
        shutil.copytree(render.PACKAGE_DIR / "static", args.out / "static", dirs_exist_ok=True)
        print(f"wrote {args.out / 'index.html'}")

    elif args.cmd == "feeds":
        from .collect import feeds, http

        known_file = args.data / "feeds-discovered.json"
        known = json.loads(known_file.read_text()) if known_file.exists() else {}
        bad = 0
        with http.client() as c:
            for src in feeds.load_sources():
                r = feeds.collect_source(c, src, known, max_age=None, skip=feeds.skip_patterns())
                if r.feed_url:
                    newest = max((i.published or "" for i in r.items), default="")[:16]
                    tag = "found " if r.discovered else "ok    "
                    print(f"{tag} {src.id:16} {len(r.items):3} items, newest {newest or '?':16}  {r.feed_url}")
                    if r.discovered:
                        known[src.id] = r.feed_url
                else:
                    bad += 1
                    print(f"FAILED {src.id:16} {r.error}")
        args.data.mkdir(parents=True, exist_ok=True)
        known_file.write_text(json.dumps(known, indent=1))
        print(f"\n{bad} source(s) failed." if bad else "\nAll sources deliver.")
        if any(True for _ in known):
            print(f"Discovered feed URLs saved in {known_file} (copy them into feeds.yaml when you like).")

    elif args.cmd == "collect":
        from .collect.run import collect_all
        from .raw_edition import build

        day = Date.today()
        print(f"Collecting for {day} …")
        report = collect_all(args.data, day, with_text=not args.no_text)
        out = args.data / "editions" / day.isoformat()
        cands = json.loads((out / "candidates.json").read_text())
        edition = build(cands, json.loads((out / "markets.json").read_text()),
                        json.loads((out / "breaking.json").read_text()), day,
                        issue=len(list((args.data / "editions").iterdir())))
        (out / "edition-raw.json").write_text(json.dumps(edition, ensure_ascii=False, indent=1), encoding="utf-8")
        failed = [s["id"] for s in report["sources"] if s["error"]]
        print(f"\n{report['candidates']} candidates, {len(edition['stories'])} stories in the Rohfassung.")
        print(f"Breaking news: {report['breaking']}  Markets: {[m['name'] for m in report['markets'] if m['ok']]}")
        if failed:
            print(f"Failed sources: {', '.join(failed)}")
        print(f"Wrote {out}/. Run `uv run inkpress dev` to see it on the iPad.")

    elif args.cmd == "compare":
        from .editor.claude import ClaudeBackend
        from .editor.compare import compare, newest_candidates
        live_profile = args.data / "profile" / "profile.md"
        profile = (live_profile if live_profile.exists() else render.SEED_PROFILE).read_text(encoding="utf-8")
        md = compare(lambda m: ClaudeBackend(m, "sync" if args.sync else "batch"),
                     args.models.split(","), newest_candidates(args.data), profile, n=args.n)
        args.out.write_text(md, encoding="utf-8")
        print(md.split("\n## ")[0])
        print(f"written to {args.out}")

    elif args.cmd == "edition":
        if args.collect:
            from .collect.run import collect_all
            collect_all(args.data, Date.today())
        from .editor.claude import MODEL, ClaudeBackend
        from .editor.run import BudgetExceeded, run_edition

        live_profile = args.data / "profile" / "profile.md"
        profile = (live_profile if live_profile.exists() else render.SEED_PROFILE).read_text(encoding="utf-8")
        try:
            rec = run_edition(args.data, lambda: ClaudeBackend(args.model or MODEL, "sync" if args.sync else "batch", summary_model=args.summary_model),
                              profile, monthly_cap_usd=args.cap)
        except BudgetExceeded as e:
            print(f"Skipped: {e}. The Rohfassung stays.")
            return
        print(f"\n{'OK' if rec['ok'] else 'FAILED: ' + rec.get('error', '')}  {rec.get('stories', 0)} stories, "
              f"{rec['input_tokens']} in / {rec['output_tokens']} out tokens, ${rec['cost_usd']:.3f}, {rec['seconds']} s")
        for w in rec.get("warnings", []):
            print("  warning:", w)


if __name__ == "__main__":
    main()
