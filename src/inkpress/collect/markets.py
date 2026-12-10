"""Daily closes for the Märkte box, behind a small adapter so the data source can be swapped.

Provider "yahoo": Yahoo Finance's chart endpoint (JSON). Free and widely used, but not an
official API, so it can change without notice. That's why the rest of inkpress only sees
`fetch_markets()` and its plain dict output.
"""

from __future__ import annotations

from datetime import datetime, timezone

import httpx

from . import http

YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range={range}&interval=1d"


def _yahoo(c: httpx.Client, symbol: str, rng: str) -> tuple[list[int], list[float]]:
    j = http.get(c, YAHOO.format(symbol=symbol, range=rng)).json()
    r = j["chart"]["result"][0]
    closes = r["indicators"]["quote"][0]["close"]
    pairs = [(t, v) for t, v in zip(r["timestamp"], closes) if v is not None]
    return [t for t, _ in pairs], [round(v, 2) for _, v in pairs]


WINDOW_DAYS = 28  # the chart and its % show a trailing 4-week window


def summarise(times: list[int], closes: list[float], window_days: int = WINDOW_DAYS) -> dict:
    """Last close, % vs. previous close, and % over the trailing window (default 4 weeks),
    with every daily close of that window as the sparkline series."""
    last, prev = closes[-1], closes[-2]
    cutoff = times[-1] - window_days * 86400
    # the window starts at the last close on or before the cutoff, so "4 weeks ago" is a real close
    start = max((i for i, t in enumerate(times) if t <= cutoff), default=0)
    series = closes[start:]
    return {
        "last": last,
        "change_day_pct": round((last / prev - 1) * 100, 2),
        "change_window_pct": round((last / series[0] - 1) * 100, 1),
        "window_days": window_days,
        "as_of": datetime.fromtimestamp(times[-1], timezone.utc).date().isoformat(),
        "series": series,
    }


def fetch_markets(c: httpx.Client, cfg: dict) -> list[dict]:
    if cfg.get("provider") != "yahoo":
        raise ValueError(f"unknown market data provider {cfg.get('provider')!r}")
    out = []
    for item in cfg["items"]:
        entry = {"name": item["name"], "unit": item.get("unit", ""), "symbol": item["symbol"]}
        try:
            times, closes = _yahoo(c, item["symbol"], cfg.get("range", "3mo"))
            if len(closes) < 2:
                raise ValueError("not enough data")
            entry.update(summarise(times, closes))
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as e:
            entry["error"] = str(e)[:200]
        out.append(entry)
    return out
