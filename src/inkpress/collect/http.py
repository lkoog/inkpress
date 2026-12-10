"""One HTTP client for all collectors: polite user agent, timeouts, size limit."""

from __future__ import annotations

import httpx

USER_AGENT = "inkpress/0.1 (personal newspaper; RSS reader)"
MAX_BYTES = 5_000_000  # a feed or article page bigger than 5 MB is not what we want


def client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT, "Accept-Language": "de,en;q=0.8"},
        timeout=httpx.Timeout(15.0, connect=10.0),
        follow_redirects=True,
        transport=transport,
    )


def get(c: httpx.Client, url: str, max_bytes: int = MAX_BYTES) -> httpx.Response:
    """GET with a size limit. Raises httpx.HTTPError on network/HTTP problems."""
    if not url.startswith(("https://", "http://")):
        raise httpx.InvalidURL(f"not a web URL: {url!r}")
    r = c.get(url)
    r.raise_for_status()
    if len(r.content) > max_bytes:
        raise httpx.HTTPError(f"response too large: {len(r.content)} bytes")
    return r
