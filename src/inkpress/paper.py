"""The paper's identity: title, dateline place and reader name.

They live in newspaper/paper.yaml, next to the feeds and the reader profile, and not in
the code. Principle (separate code from data): the code is the same for everyone, the
data folder makes it *your* paper. That's what lets a private copy and a public copy
share every line of code.
"""

from __future__ import annotations

from pathlib import Path

import yaml

PAPER_FILE = Path(__file__).parents[2] / "newspaper" / "paper.yaml"
DEFAULTS = {"title": "Die Morgenpost", "place": "", "reader": ""}


def load_paper(path: Path = PAPER_FILE) -> dict:
    """paper.yaml merged over the defaults. A missing file just means the defaults."""
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None
    return {**DEFAULTS, **{k: str(v) for k, v in (data or {}).items() if k in DEFAULTS and v is not None}}
