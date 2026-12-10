"""The morning job: collect → Rohfassung → Claude edition. Used by the scheduler and the "run now" button."""

from __future__ import annotations

import json
import threading
import traceback
from datetime import date as Date
from pathlib import Path

from . import render
from .collect.run import collect_all
from .raw_edition import build as build_raw


def morning(data_dir: Path, model: str, mode: str, cap: float, use_claude: bool, log=print,
            summary_model: str | None = None) -> dict:
    day = Date.today()
    log(f"[inkpress] morning run {day} (model {model}, summaries {summary_model or model}, mode {mode})")
    collect_all(data_dir, day, log=log)
    folder = data_dir / "editions" / day.isoformat()
    raw = build_raw(json.loads((folder / "candidates.json").read_text()),
                    json.loads((folder / "markets.json").read_text()),
                    json.loads((folder / "breaking.json").read_text()), day,
                    issue=len([p for p in (data_dir / "editions").iterdir() if p.is_dir()]))
    (folder / "edition-raw.json").write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
    if not use_claude:
        log("[inkpress] no API key set: Rohfassung only")
        return {"ok": True, "raw_only": True}
    from .editor.claude import ClaudeBackend
    from .editor.run import BudgetExceeded, run_edition

    live = data_dir / "profile" / "profile.md"
    profile = (live if live.exists() else render.SEED_PROFILE).read_text(encoding="utf-8")
    try:
        rec = run_edition(data_dir, lambda: ClaudeBackend(model, mode, log=log, summary_model=summary_model), profile,
                          day, monthly_cap_usd=cap, log=log)
    except BudgetExceeded as e:
        log(f"[inkpress] {e}: Rohfassung only")
        return {"ok": False, "error": str(e)}
    log(f"[inkpress] edition {'ok' if rec['ok'] else 'FAILED: ' + rec.get('error', '')}, ${rec['cost_usd']:.3f}")
    return rec


class Runner:
    """Runs the morning job in a background thread, at most one at a time."""

    def __init__(self, data_dir: Path, settings: dict):
        self.data_dir, self.settings = data_dir, settings
        self._lock = threading.Lock()
        self.running = False
        self.last_error: str | None = None

    def start(self, mode: str | None = None) -> bool:
        with self._lock:
            if self.running:
                return False
            self.running = True
        threading.Thread(target=self._run, args=(mode,), daemon=True).start()
        return True

    def _run(self, mode: str | None) -> None:
        s = self.settings
        try:
            self.last_error = None
            morning(self.data_dir, s["model"], mode or s["mode"], s["monthly_cap_usd"], s["use_claude"],
                    summary_model=s.get("summary_model"))
        except Exception as e:  # the job must never take the web app down
            self.last_error = f"{type(e).__name__}: {e}"
            traceback.print_exc()
        finally:
            self.running = False
