"""Read-only credential probes used by ``reach-mcp doctor``.

Every probe is one cheap request (or one file read). Probes never log in, never
refresh a token, and never retry. A failed probe must not make the situation
worse: in particular Zhihu is deliberately not probed, because a rejected
cookie can poison its WAF for the cookie-free hot list too.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

log = logging.getLogger(__name__)


@dataclass
class ProbeResult:
    state: str  # ok | expired | blocked | missing | error
    detail: str = ""
    http_status: int | None = None
    error_code: str | None = None


async def probe_weibo() -> ProbeResult:
    """Visitor cookies are keyless; a successful mint is the health signal."""
    from reach_mcp.sources import weibo

    try:
        cookies = await weibo._visitor_cookies()
    except Exception as exc:  # noqa: BLE001 - probe must report, not raise
        return ProbeResult("error", f"genvisitor2 failed: {type(exc).__name__}")
    if cookies and cookies.get("SUB") and cookies.get("SUBP"):
        return ProbeResult("ok", "genvisitor2 200 (SUB/SUBP minted)")
    return ProbeResult("error", "genvisitor2 returned no SUB/SUBP")


async def probe_xueqiu() -> ProbeResult:
    from reach_mcp.sources import xueqiu

    if not os.environ.get("XUEQIU_COOKIE", "").strip():
        return ProbeResult("missing", "XUEQIU_COOKIE not set (suggest-only fallback)")
    try:
        rows = await xueqiu._search_stock("600519", 1)
    except xueqiu.XueqiuAuthError:
        return ProbeResult("expired", "400016 re-login required", error_code="400016")
    except xueqiu.XueqiuBlockedError as exc:
        return ProbeResult("blocked", f"WAF/rate limited: {exc}")
    except Exception as exc:  # noqa: BLE001
        return ProbeResult("error", f"search failed: {type(exc).__name__}")
    return ProbeResult("ok", f"200 ({len(rows)} row(s))")


_YOUTUBE_AUTH_COOKIES = frozenset(
    {
        "SID",
        "HSID",
        "SSID",
        "APISID",
        "SAPISID",
        "LOGIN_INFO",
        "__Secure-1PSID",
        "__Secure-3PSID",
        "__Secure-1PAPISID",
        "__Secure-3PAPISID",
        "__Secure-1PSIDTS",
        "__Secure-3PSIDTS",
    }
)


def probe_youtube() -> ProbeResult:
    raw = os.environ.get("YTDLP_COOKIES", "").strip()
    if not raw:
        return ProbeResult("missing", "YTDLP_COOKIES not set")
    path = Path(raw)
    if not path.exists():
        return ProbeResult("missing", "YTDLP_COOKIES is a browser name, not a probeable file")
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return ProbeResult("error", f"cannot read cookies.txt: {exc}")

    cookies: list[tuple[str, int]] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_") :]
        elif line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        try:
            expiry = int(parts[4])
        except ValueError:
            continue
        if expiry > 0:
            cookies.append((parts[5], expiry))
    if not cookies:
        return ProbeResult("error", "cookies.txt has no expiry column")

    # YSC/visitor cookies are short-lived by design; the login state lives in
    # the auth cookies (SID/LOGIN_INFO/...). Judging by the minimum expiry makes
    # a perfectly valid file look "expired" within a day. Use the longest-lived
    # auth cookie instead, and mention the shortest cookie as secondary info.
    auth = [expiry for name, expiry in cookies if name in _YOUTUBE_AUTH_COOKIES]
    relevant = auth or [expiry for _, expiry in cookies]
    latest = max(relevant)
    shortest = min(expiry for _, expiry in cookies)
    when = datetime.fromtimestamp(latest, tz=timezone.utc)
    label = "login" if auth else "cookies.txt"
    if latest <= int(datetime.now(timezone.utc).timestamp()):
        return ProbeResult("expired", f"{label} expired {when:%Y-%m-%d}")
    detail = f"{label} expires {when:%Y-%m-%d}"
    if shortest < latest:
        short_when = datetime.fromtimestamp(shortest, tz=timezone.utc)
        detail += f" (shortest cookie {short_when:%Y-%m-%d})"
    if when <= datetime.now(timezone.utc) + timedelta(days=14):
        return ProbeResult("ok", detail.replace("expires", "expires soon", 1))
    return ProbeResult("ok", detail)

async def probe_xiaohongshu() -> ProbeResult:
    url = os.environ.get("XHS_MCP_URL", "").strip()
    if not url:
        return ProbeResult("missing", "XHS_MCP_URL not set")
    endpoint = url.rstrip("/") + "/message"
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            init = await client.post(
                endpoint,
                json={
                    "jsonrpc": "2.0",
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "reach-mcp-doctor", "version": "0.1"},
                    },
                    "id": 1,
                },
                headers=headers,
            )
            sid = init.headers.get("mcp-session-id", "")
            call_headers = dict(headers)
            if sid:
                call_headers["mcp-session-id"] = sid
            resp = await client.post(
                endpoint,
                json={
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "params": {"name": "check_login_status", "arguments": {}},
                    "id": 2,
                },
                headers=call_headers,
            )
    except Exception as exc:  # noqa: BLE001
        return ProbeResult("error", f"companion unreachable: {type(exc).__name__}")
    if resp.status_code != 200:
        return ProbeResult("error", f"companion HTTP {resp.status_code}", http_status=resp.status_code)
    try:
        payload = resp.json()
    except ValueError:
        return ProbeResult("error", "companion returned non-JSON")
    result = payload.get("result") or {}
    if result.get("isError"):
        return ProbeResult("error", "check_login_status returned an error")
    text = ""
    for block in result.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            text = str(block.get("text") or "")
            break
    try:
        status = json.loads(text)
    except (TypeError, ValueError):
        status = None
    if isinstance(status, dict):
        logged_in = status.get("logged_in", status.get("is_logged_in"))
        if logged_in is True:
            return ProbeResult("ok", "companion logged in")
        if logged_in is False:
            return ProbeResult("expired", "companion logged out — QR re-login required")
    # xiaohongshu-mcp v2 returns plain text ("✅ 已登录" / "❌ 未登录"),
    # not the JSON blob its README suggests.
    lowered = text.lower()
    if "未登录" in text or "登录已过期" in text or "expired" in lowered:
        return ProbeResult("expired", "companion logged out — QR re-login required")
    if "已登录" in text or "logged in" in lowered:
        return ProbeResult("ok", "companion logged in")
    return ProbeResult("error", "cannot parse check_login_status")


async def probe_xiaoyuzhou() -> ProbeResult:
    access = os.environ.get("XIAOYUZHOU_ACCESS_TOKEN", "").strip()
    refresh = os.environ.get("XIAOYUZHOU_REFRESH_TOKEN", "").strip()
    if access and refresh:
        # Presence is not validity: testing the refresh token would rotate it.
        # 2026-12-04: the stored token was already 401, so "tokens present" must
        # not be reported as ok.
        return ProbeResult("unknown", "tokens present; refresh not probed")
    return ProbeResult("missing", "XIAOYUZHOU_ACCESS_TOKEN/REFRESH_TOKEN incomplete")


PROBES = {
    "weibo": probe_weibo,
    "xueqiu": probe_xueqiu,
    "youtube": probe_youtube,
    "xiaohongshu": probe_xiaohongshu,
    "xiaoyuzhou": probe_xiaoyuzhou,
}
