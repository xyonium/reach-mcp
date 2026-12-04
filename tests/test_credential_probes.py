from __future__ import annotations

import json
import time

import pytest

from reach_mcp.credential_probes import (
    probe_weibo,
    probe_xiaohongshu,
    probe_xiaoyuzhou,
    probe_xueqiu,
    probe_youtube,
)
from reach_mcp.sources.xueqiu import XueqiuAuthError, XueqiuBlockedError


@pytest.mark.asyncio
async def test_probe_weibo_ok(monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(
        "reach_mcp.sources.weibo._visitor_cookies",
        AsyncMock(return_value={"SUB": "a", "SUBP": "b"}),
    )
    result = await probe_weibo()
    assert result.state == "ok"


@pytest.mark.asyncio
async def test_probe_weibo_error(monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setattr("reach_mcp.sources.weibo._visitor_cookies", AsyncMock(return_value=None))
    result = await probe_weibo()
    assert result.state == "error"
    assert "genvisitor2" in result.detail.lower()


@pytest.mark.asyncio
async def test_probe_xueqiu_ok(monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setenv("XUEQIU_COOKIE", "xq_a_token=abc")
    monkeypatch.setattr(
        "reach_mcp.sources.xueqiu._search_stock", AsyncMock(return_value=[object()])
    )
    assert (await probe_xueqiu()).state == "ok"


@pytest.mark.asyncio
async def test_probe_xueqiu_400016(monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setenv("XUEQIU_COOKIE", "xq_a_token=abc")
    monkeypatch.setattr(
        "reach_mcp.sources.xueqiu._search_stock", AsyncMock(side_effect=XueqiuAuthError("400016"))
    )
    result = await probe_xueqiu()
    assert result.state == "expired"
    assert result.error_code == "400016"


@pytest.mark.asyncio
async def test_probe_xueqiu_403(monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setenv("XUEQIU_COOKIE", "xq_a_token=abc")
    monkeypatch.setattr(
        "reach_mcp.sources.xueqiu._search_stock", AsyncMock(side_effect=XueqiuBlockedError("403"))
    )
    assert (await probe_xueqiu()).state == "blocked"


@pytest.mark.asyncio
async def test_probe_xueqiu_network(monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setenv("XUEQIU_COOKIE", "xq_a_token=abc")
    monkeypatch.setattr(
        "reach_mcp.sources.xueqiu._search_stock", AsyncMock(side_effect=RuntimeError("boom"))
    )
    assert (await probe_xueqiu()).state == "error"


@pytest.mark.asyncio
async def test_probe_xueqiu_missing(monkeypatch):
    monkeypatch.delenv("XUEQIU_COOKIE", raising=False)
    assert (await probe_xueqiu()).state == "missing"


def _netscape(path, expiry, name="SID"):
    path.write_text(
        "# Netscape HTTP Cookie File\n"
        f"#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t{expiry}\t{name}\tvalue\n",
        encoding="utf-8",
    )


def test_probe_youtube_ok(tmp_path, monkeypatch):
    path = tmp_path / "cookies.txt"
    _netscape(path, int(time.time()) + 30 * 86400)
    monkeypatch.setenv("YTDLP_COOKIES", str(path))
    assert probe_youtube().state == "ok"


def test_probe_youtube_ignores_short_lived_cookie(tmp_path, monkeypatch):
    now = int(time.time())
    path = tmp_path / "cookies.txt"
    path.write_text(
        "# Netscape HTTP Cookie File\n"
        f".youtube.com\tTRUE\t/\tTRUE\t{now - 86400}\tYSC\tshort\n"
        f"#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t{now + 365 * 86400}\tLOGIN_INFO\tlong\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("YTDLP_COOKIES", str(path))
    result = probe_youtube()
    assert result.state == "ok"
    assert "login" in result.detail.lower()


def test_probe_youtube_auth_cookie_expiry_wins_over_future_ysc(tmp_path, monkeypatch):
    now = int(time.time())
    path = tmp_path / "cookies.txt"
    path.write_text(
        "# Netscape HTTP Cookie File\n"
        f".youtube.com\tTRUE\t/\tTRUE\t{now + 365 * 86400}\tYSC\tfuture\n"
        f"#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t{now - 86400}\tLOGIN_INFO\told\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("YTDLP_COOKIES", str(path))
    assert probe_youtube().state == "expired"


def test_probe_youtube_auth_cookie_expires_soon(tmp_path, monkeypatch):
    now = int(time.time())
    path = tmp_path / "cookies.txt"
    path.write_text(
        "# Netscape HTTP Cookie File\n"
        f".youtube.com\tTRUE\t/\tTRUE\t{now + 365 * 86400}\tYSC\tfuture\n"
        f"#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t{now + 5 * 86400}\tLOGIN_INFO\tsoon\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("YTDLP_COOKIES", str(path))
    result = probe_youtube()
    assert result.state == "ok"
    assert "soon" in result.detail.lower()


def test_probe_youtube_expired(tmp_path, monkeypatch):
    path = tmp_path / "cookies.txt"
    _netscape(path, int(time.time()) - 86400)
    monkeypatch.setenv("YTDLP_COOKIES", str(path))
    assert probe_youtube().state == "expired"


def test_probe_youtube_missing(monkeypatch):
    monkeypatch.delenv("YTDLP_COOKIES", raising=False)
    assert probe_youtube().state == "missing"


class _FakeResponse:
    def __init__(self, payload):
        self.status_code = 200
        self.headers = {"mcp-session-id": "s1"}
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, logged_in):
        self.logged_in = logged_in

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, **kwargs):
        body = kwargs.get("json") or {}
        if body.get("method") == "initialize":
            return _FakeResponse({"jsonrpc": "2.0", "id": 1, "result": {}})
        payload = {
            "jsonrpc": "2.0",
            "id": 2,
            "result": {
                "content": [
                    {"type": "text", "text": json.dumps({"logged_in": self.logged_in})}
                ]
            },
        }
        return _FakeResponse(payload)


@pytest.mark.asyncio
async def test_probe_xiaohongshu_logged_in(monkeypatch):
    monkeypatch.setenv("XHS_MCP_URL", "http://xiaohongshu-mcp:18060/mcp")
    monkeypatch.setattr(
        "reach_mcp.credential_probes.httpx.AsyncClient", lambda **kw: _FakeClient(True)
    )
    assert (await probe_xiaohongshu()).state == "ok"


@pytest.mark.asyncio
async def test_probe_xiaohongshu_logged_out(monkeypatch):
    monkeypatch.setenv("XHS_MCP_URL", "http://xiaohongshu-mcp:18060/mcp")
    monkeypatch.setattr(
        "reach_mcp.credential_probes.httpx.AsyncClient", lambda **kw: _FakeClient(False)
    )
    assert (await probe_xiaohongshu()).state == "expired"


@pytest.mark.asyncio
async def test_probe_xiaoyuzhou_tokens_present(monkeypatch):
    monkeypatch.setenv("XIAOYUZHOU_ACCESS_TOKEN", "a")
    monkeypatch.setenv("XIAOYUZHOU_REFRESH_TOKEN", "r")
    assert (await probe_xiaoyuzhou()).state == "unknown"


@pytest.mark.asyncio
async def test_probe_xiaoyuzhou_missing(monkeypatch):
    monkeypatch.delenv("XIAOYUZHOU_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("XIAOYUZHOU_REFRESH_TOKEN", raising=False)
    assert (await probe_xiaoyuzhou()).state == "missing"


class _TextClient:
    def __init__(self, text):
        self.text = text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, **kwargs):
        body = kwargs.get("json") or {}
        if body.get("method") == "initialize":
            return _FakeResponse({"jsonrpc": "2.0", "id": 1, "result": {}})
        payload = {
            "jsonrpc": "2.0",
            "id": 2,
            "result": {"content": [{"type": "text", "text": self.text}]},
        }
        return _FakeResponse(payload)


@pytest.mark.asyncio
async def test_probe_xiaohongshu_plain_text_logged_in(monkeypatch):
    monkeypatch.setenv("XHS_MCP_URL", "http://xiaohongshu-mcp:18060/mcp")
    monkeypatch.setattr(
        "reach_mcp.credential_probes.httpx.AsyncClient",
        lambda **kw: _TextClient("✅ 已登录\n用户名: 小红薯6A701A5A\n\n你可以使用其他功能了。"),
    )
    assert (await probe_xiaohongshu()).state == "ok"


@pytest.mark.asyncio
async def test_probe_xiaohongshu_plain_text_logged_out(monkeypatch):
    monkeypatch.setenv("XHS_MCP_URL", "http://xiaohongshu-mcp:18060/mcp")
    monkeypatch.setattr(
        "reach_mcp.credential_probes.httpx.AsyncClient", lambda **kw: _TextClient("❌ 未登录")
    )
    assert (await probe_xiaohongshu()).state == "expired"
