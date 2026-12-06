"""
http.py - Shared HTTP session for all scrapers
============================================================
One place for headers, retries, backoff and polite delays.

Note on Accept-Encoding: brotli ("br") is deliberately NOT advertised.
requests only decodes brotli when the optional `brotli` package is
installed; advertising it without the decoder returns raw binary that
silently parses as zero listings. gzip/deflate are always supported.
============================================================
"""

from __future__ import annotations

import logging
import os
import random
import threading
import time

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from config import settings

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Referer": "https://www.google.com/",
    "sec-ch-ua": '"Chromium";v="122", "Not(A:Brand";v="24"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Upgrade-Insecure-Requests": "1",
}

_local = threading.local()
_last_request_at = 0.0
_throttle_lock = threading.Lock()


def get_session() -> requests.Session:
    """
    Returns a thread-local session. requests.Session is not thread-safe,
    and the app scrapes from background threads, so each thread gets its own.
    """
    session = getattr(_local, "session", None)
    if session is None:
        session = requests.Session()
        session.headers.update(DEFAULT_HEADERS)
        is_serverless = bool(os.getenv("VERCEL"))
        retry = Retry(
            total=0 if is_serverless else 2,
            backoff_factor=0.3 if is_serverless else 1.5,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset(["GET"]),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry, pool_connections=4, pool_maxsize=8)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        _local.session = session
    return session


def _throttle() -> None:
    """Global politeness gate that spaces out requests across threads."""
    global _last_request_at
    with _throttle_lock:
        jitter = 0.0 if settings.scrape_delay < 0.5 else random.uniform(0, 0.6)
        delay = settings.scrape_delay + jitter
        elapsed = time.monotonic() - _last_request_at
        if elapsed < delay:
            time.sleep(delay - elapsed)
        _last_request_at = time.monotonic()


def fetch(url: str, params: dict | None = None, timeout: int | None = None) -> str | None:
    """
    Polite GET returning decoded text, or None on failure.
    Never raises — scraping failures are expected and handled by callers.
    """
    _throttle()
    effective_timeout = timeout or settings.scrape_timeout
    if os.getenv("VERCEL") and isinstance(effective_timeout, (int, float)):
        effective_timeout = (min(3.0, float(effective_timeout)), float(effective_timeout))

    try:
        response = get_session().get(
            url,
            params=params,
            timeout=effective_timeout,
            allow_redirects=True,
        )
    except requests.RequestException as exc:
        logger.warning("GET failed %s: %s", url, exc)
        return None

    if response.status_code != 200:
        logger.info("GET %s -> HTTP %s", url, response.status_code)
        return None

    # Guard against undecoded compressed payloads slipping through — a page
    # that arrives as raw binary parses as zero listings rather than failing.
    #
    # Strip a leading UTF-8 BOM first: hamariweb serves one before its
    # doctype, and treating that as binary rejected every page from a
    # perfectly good source.
    text = response.text
    if text.startswith("﻿"):
        text = text.lstrip("﻿")

    if text and text.lstrip()[:1] not in {"<", "{", "["}:
        logger.warning("GET %s returned non-text payload (encoding issue)", url)
        return None

    return text
