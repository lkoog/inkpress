"""Entry point inside the Home Assistant app (container).

Reads the options the user set in HA (/data/options.json), starts the daily scheduler
and serves the web app on the Ingress port. Secrets come only from those options.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import uvicorn

from .app import create_app
from .job import Runner

DATA = Path("/data")


def load_settings() -> dict:
    opts = json.loads((DATA / "options.json").read_text()) if (DATA / "options.json").exists() else {}
    key = (opts.get("anthropic_api_key") or "").strip()
    if key:
        os.environ["ANTHROPIC_API_KEY"] = key  # read by the Claude client; never written anywhere else
    return {
        "model": opts.get("model", "claude-opus-5-5"),
        "summary_model": None if opts.get("summary_model", "same") == "same" else opts["summary_model"],
        "mode": opts.get("mode", "batch"),
        "run_time": opts.get("run_time", "05:00"),
        "monthly_cap_usd": float(opts.get("monthly_cap_usd", 8)),
        "use_claude": bool(key),
    }


def scheduler(runner: Runner, run_time: str, tz: ZoneInfo) -> None:
    """Sleep until run_time each day, then start the job. Simple and restart-safe:
    after a restart it waits for the next run_time instead of running twice."""
    hh, mm = map(int, run_time.split(":"))
    while True:
        now = datetime.now(tz)
        nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        print(f"[inkpress] next edition at {nxt:%Y-%m-%d %H:%M %Z}", flush=True)
        while datetime.now(tz) < nxt:
            time.sleep(min(60, max(1, (nxt - datetime.now(tz)).total_seconds())))
        runner.start()


def main() -> None:
    settings = load_settings()
    tz = ZoneInfo(os.environ.get("TZ") or "Europe/Berlin")
    runner = Runner(DATA, settings)
    threading.Thread(target=scheduler, args=(runner, settings["run_time"], tz), daemon=True).start()
    print(f"[inkpress] started: model {settings['model']}, summaries {settings['summary_model'] or 'same'}, mode {settings['mode']}, "
          f"Claude {'on' if settings['use_claude'] else 'off (no API key)'}, cap ${settings['monthly_cap_usd']}", flush=True)
    app = create_app(DATA, ingress_only=True, runner=runner)
    uvicorn.run(app, host="0.0.0.0", port=8099, log_level="warning")


if __name__ == "__main__":
    main()
