"""The web app: serves the newspaper and stores feedback.

All URLs are relative ("static/...", "api/feedback"), so the app works both at
http://<mac>.local:8099/ and later behind Home Assistant's Ingress proxy, which
serves it under a long, changing path prefix.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import render, store, topics

# Home Assistant's Ingress proxy talks to apps from this address only.
INGRESS_PROXY = "172.30.32.2"

KINDS = Literal["up", "down", "more", "less", "note", "opened"]


class Feedback(BaseModel):
    """One tap. Validated before it's stored: the browser is not trusted either."""

    story: str = Field(max_length=80, pattern=r"^[a-z0-9-]+$")
    kind: KINDS
    note: str | None = Field(default=None, max_length=500)
    edition: str = Field(max_length=10, pattern=r"^\d{4}-\d{2}-\d{2}$")
    ts: str | None = None


def create_app(data_dir: Path, edition_path: Path | None = None, ingress_only: bool = False,
               runner=None, sample: bool = False) -> FastAPI:
    """edition_path: fixed edition; None = newest in data_dir (else the sample).
    ingress_only: on the Pi, answer only HA's Ingress proxy (HA checks the login there).
    runner: job.Runner for the "Jetzt Ausgabe erstellen" button (Pi only)."""
    data_dir.mkdir(parents=True, exist_ok=True)
    feedback_file = data_dir / "feedback.jsonl"
    app = FastAPI(title="inkpress", docs_url=None, redoc_url=None, openapi_url=None)

    if ingress_only:
        @app.middleware("http")
        async def only_ingress(request: Request, call_next):
            if not request.client or request.client.host != INGRESS_PROXY:
                return JSONResponse({"error": "use Home Assistant"}, status_code=403)
            return await call_next(request)

    app.mount("/static", StaticFiles(directory=render.PACKAGE_DIR / "static"), name="static")

    def profile_text() -> str:
        live = data_dir / "profile" / "profile.md"
        return (live if live.exists() else render.SEED_PROFILE).read_text(encoding="utf-8")

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        # Re-read on every request: a new edition or an edited template shows up on reload.
        path = None if sample else (edition_path or store.newest_edition(data_dir))
        runs = store.recent_runs(data_dir, 60)
        return render.render_document(render.load_edition(path), profile_text(),
                                      runs=runs, can_run=runner is not None,
                                      run_detail=store.newest_run_detail(data_dir),
                                      topics=None if sample else topics.overview(data_dir, date.today()))

    @app.post("/api/run")
    def run_now() -> dict:
        if runner is None:
            return {"started": False, "reason": "not available here"}
        # "sync": normal API calls, so the edition is ready in minutes, not after a batch
        return {"started": runner.start(mode="sync")}

    @app.get("/api/status")
    def status() -> dict:
        return {"running": bool(runner and runner.running),
                "error": runner.last_error if runner else None,
                "last": (store.recent_runs(data_dir, 1) or [None])[0],
                "detail": store.newest_run_detail(data_dir)}

    @app.post("/api/feedback")
    def add_feedback(fb: Feedback) -> dict:
        fb.ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
        # Append-only: feedback is raw data and is never rewritten.
        with feedback_file.open("a", encoding="utf-8") as f:
            f.write(fb.model_dump_json(exclude_none=True) + "\n")
        return {"ok": True}

    @app.get("/api/feedback")
    def list_feedback() -> list[dict]:
        if not feedback_file.exists():
            return []
        lines = feedback_file.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    return app
