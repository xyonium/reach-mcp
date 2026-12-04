"""linux.do (Discourse) via headless Firefox with a seeded login cookie.

linux.do is behind Cloudflare. The configuration that passes (verified
2026-12-04) is: Firefox + a stable egress + the browser's exact UA + a fresh
cf_clearance/_forum_session cookie. Chromium's TLS/UA fingerprint and the
random proxy IP do not match the cookie, so the old headless-Chromium path
kept getting the JS challenge.

Firefox itself cannot use an authenticated SOCKS5 proxy, but Playwright cannot
either. gacc's ``socks-relay.py`` (vendored as ``_socks_relay.py``) exposes a
loopback no-auth SOCKS5 and authenticates to the upstream proxy. The upstream
is configured via LINUXDO_PROXY_UPSTREAM / LINUXDO_PROXY_USER /
LINUXDO_PROXY_PASS; the browser UA via LINUXDO_USER_AGENT.

Memory contract (same as tiktok/threads): one browser per call, closed in a
finally; playwright imported lazily so the source degrades to unavailable when
playwright/Firefox isn't installed. Requires LINUXDO_COOKIE (the browser
Cookie string with _t + _forum_session + cf_clearance).
"""

from __future__ import annotations

import asyncio
import atexit
import json
import logging
import os
import socket
import subprocess
import sys
from pathlib import Path

from reach_mcp.sources.base import Row

log = logging.getLogger(__name__)

_BASE = "https://linux.do"
_DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64; rv:161.0) Gecko/20100101 Firefox/161.0"
)
_RELAY_PORT = int(os.environ.get("LINUXDO_RELAY_PORT", "12080"))
_RELAY_PROC: subprocess.Popen | None = None
_RELAY_LOCK = asyncio.Lock()


def _user_agent() -> str:
    return os.environ.get("LINUXDO_USER_AGENT", "").strip() or _DEFAULT_UA


def _relay_port_open() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", _RELAY_PORT), timeout=0.2):
            return True
    except OSError:
        return False


def _stop_relay() -> None:
    global _RELAY_PROC
    if _RELAY_PROC is not None and _RELAY_PROC.poll() is None:
        _RELAY_PROC.terminate()
        try:
            _RELAY_PROC.wait(timeout=3)
        except subprocess.TimeoutExpired:
            _RELAY_PROC.kill()
    _RELAY_PROC = None


atexit.register(_stop_relay)


async def _ensure_relay() -> str | None:
    """Start gacc's loopback relay if a proxy is configured; return its URL."""
    global _RELAY_PROC
    upstream = os.environ.get("LINUXDO_PROXY_UPSTREAM", "").strip()
    if not upstream:
        return None
    async with _RELAY_LOCK:
        if _relay_port_open():
            return f"socks5://127.0.0.1:{_RELAY_PORT}"
        if _RELAY_PROC is not None and _RELAY_PROC.poll() is None:
            _RELAY_PROC.terminate()
        script = Path(__file__).with_name("_socks_relay.py")
        env = os.environ.copy()
        env["SOCKS_RELAY_USER"] = os.environ.get("LINUXDO_PROXY_USER", "")
        env["SOCKS_RELAY_PASS"] = os.environ.get("LINUXDO_PROXY_PASS", "")
        _RELAY_PROC = subprocess.Popen(
            [
                sys.executable,
                str(script),
                "--listen",
                f"127.0.0.1:{_RELAY_PORT}",
                "--upstream",
                upstream,
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(50):
            if _relay_port_open():
                return f"socks5://127.0.0.1:{_RELAY_PORT}"
            if _RELAY_PROC.poll() is not None:
                break
            await asyncio.sleep(0.1)
        _stop_relay()
        log.warning("linux.do relay failed to start (upstream=%s)", upstream)
        return None


def _playwright_available() -> bool:
    try:
        import playwright  # noqa: F401
        from playwright.async_api import async_playwright  # noqa: F401
    except ImportError:
        return False
    return True


def _playwright():
    from playwright.async_api import async_playwright

    return async_playwright()


async def _launch_browser(pw, proxy_url: str | None = None):
    kwargs = {"headless": True}
    if proxy_url:
        kwargs["proxy"] = {"server": proxy_url}
    return await pw.firefox.launch(**kwargs)


def parse_topics(topics: list, limit: int) -> list[Row]:
    """Map Discourse topic dicts into Rows (shared by latest/top/search)."""
    rows: list[Row] = []
    for t in topics or []:
        tid = t.get("id")
        title = str(t.get("title") or "").strip()
        slug = str(t.get("slug") or "topic")
        if not tid or not title:
            continue
        rows.append(
            Row(
                source="linuxdo",
                id=str(tid),
                title=title,
                url=f"{_BASE}/t/{slug}/{tid}",
                author=t.get("last_poster_username") or None,
                date=str(t.get("created_at") or "") or None,
                engagement={
                    "posts": t.get("posts_count") or 0,
                    "likes": t.get("like_count") or 0,
                    "views": t.get("views") or 0,
                },
                text=str(t.get("excerpt") or title),
            )
        )
        if len(rows) >= limit:
            break
    return rows


def _cookie_pairs(cookie_str: str) -> list[dict]:
    out = []
    for pair in (cookie_str or "").split(";"):
        pair = pair.strip()
        if "=" not in pair:
            continue
        k, v = pair.split("=", 1)
        out.append({"name": k.strip(), "value": v, "domain": ".linux.do", "path": "/"})
    return out


async def fetch_endpoint(url: str, cookie_str: str, limit: int, timeout: float = 60) -> list[Row]:
    """Open one Discourse JSON endpoint in a cookie-seeded browser and parse
    its topic list. Raises nothing: failures log and return []."""
    if not _playwright_available() or not cookie_str.strip():
        return []
    try:
        return await asyncio.wait_for(_fetch(url, cookie_str, limit), timeout=timeout)
    except Exception as e:  # noqa: BLE001
        log.warning("linux.do playwright fetch failed for %s: %s", url, e)
        return []


async def _fetch(url: str, cookie_str: str, limit: int) -> list[Row]:
    proxy_url = await _ensure_relay()
    async with _playwright() as pw:
        browser = await _launch_browser(pw, proxy_url)
        try:
            context = await browser.new_context(
                locale="zh-CN",
                user_agent=_user_agent(),
            )
            await context.add_cookies(_cookie_pairs(cookie_str))
            page = await context.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=45_000)
            # Cloudflare challenge resolves during this settle window
            await page.wait_for_timeout(5_000)
            body = await page.evaluate("() => document.body.innerText")
            data = json.loads(body)
            # latest/top: topic_list.topics; search.json: topics at top level
            topics = (data.get("topic_list") or {}).get("topics") or data.get("topics") or []
            return parse_topics(topics, limit)
        finally:
            try:
                await browser.close()
            except Exception:  # noqa: BLE001
                pass
