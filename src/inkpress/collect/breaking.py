"""Eilmeldungen from the tagesschau API: items flagged breakingNews = true."""

from __future__ import annotations

from datetime import datetime

import httpx

from . import http
from .feeds import clean_text


def fetch(c: httpx.Client, url: str, name: str = "tagesschau") -> list[dict]:
    data = http.get(c, url).json()
    out = []
    for n in data.get("news", []):
        if not n.get("breakingNews"):
            continue
        when = n.get("date") or ""
        try:
            time = datetime.fromisoformat(when).strftime("%H:%M")
        except ValueError:
            time = ""
        link = n.get("shareURL") or n.get("detailsweb") or ""
        out.append({
            "time": time,
            "text": clean_text(n.get("title"), 200),
            "source": name,
            "url": link if link.startswith("https://") else "",
        })
    return out
