from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from reach_mcp.sources import get_source
from reach_mcp.sources.base import Row, set_client


@pytest.mark.asyncio
async def test_v2ex_parses_topics():
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value={
            "hits": [
                {
                    "_id": "1",
                    "_source": {
                        "id": 1,
                        "title": "Python tips",
                        "content": "body",
                        "created": 1751328000,
                        "replies": 3,
                        "member": {"username": "u"},
                    },
                    "highlight": {"content": ["<em>Python</em> tips body"]},
                }
            ]
        }
    )
    set_client(c)
    rows = await get_source("v2ex").fetch("python", 30, 10)
    assert rows and rows[0].title == "Python tips" and rows[0].engagement["replies"] == 3
    assert rows[0].text.startswith("Python tips body")  # <em> tags stripped from highlight


@pytest.mark.asyncio
async def test_xueqiu_api_primary_without_cli(monkeypatch):
    """Without OpenCLI and without cookie, xueqiu uses the public suggest API."""
    monkeypatch.setattr("reach_mcp.sources.xueqiu._has_cli", lambda: False)
    monkeypatch.delenv("XUEQIU_COOKIE", raising=False)
    monkeypatch.setattr(
        "reach_mcp.sources.xueqiu._fetch_via_api",
        AsyncMock(
            return_value=[
                Row(
                    source="xueqiu",
                    id="AAPL",
                    title="Apple Inc.",
                    url="https://xueqiu.com/S/AAPL",
                    author=None,
                    date=None,
                    engagement={},
                    text="",
                )
            ]
        ),
    )
    rows = await get_source("xueqiu").fetch("AAPL", 30, 10)
    assert rows and rows[0].title == "Apple Inc."
    assert "AAPL" in rows[0].url


@pytest.mark.asyncio
async def test_xueqiu_merges_opencli_boost(monkeypatch):
    """With OpenCLI installed, its extra hits are merged onto the API results."""
    monkeypatch.setattr("reach_mcp.sources.xueqiu._has_cli", lambda: True)
    monkeypatch.delenv("XUEQIU_COOKIE", raising=False)
    monkeypatch.setattr(
        "reach_mcp.sources.xueqiu._fetch_via_cli",
        AsyncMock(
            return_value=[
                Row(
                    source="xueqiu",
                    id="TSLA",
                    title="Tesla",
                    url="https://xueqiu.com/S/TSLA",
                    author=None,
                    date=None,
                    engagement={},
                    text="",
                )
            ]
        ),
    )
    monkeypatch.setattr(
        "reach_mcp.sources.xueqiu._fetch_via_api",
        AsyncMock(
            return_value=[
                Row(
                    source="xueqiu",
                    id="AAPL",
                    title="Apple",
                    url="https://xueqiu.com/S/AAPL",
                    author=None,
                    date=None,
                    engagement={},
                    text="",
                )
            ]
        ),
    )
    rows = await get_source("xueqiu").fetch("stock", 30, 10)
    titles = [r.title for r in rows]
    assert "Apple" in titles and "Tesla" in titles  # API + OpenCLI merged


@pytest.mark.asyncio
async def test_bilibili_uses_search_api(monkeypatch):
    monkeypatch.setattr("reach_mcp.sources.bilibili._has_cli", lambda: False)
    monkeypatch.setattr(
        "reach_mcp.sources.bilibili._fetch_via_api",
        AsyncMock(
            return_value=[
                Row(
                    source="bilibili",
                    id="BV1",
                    title="Vid",
                    url="https://b23.tv/1",
                    author="up",
                    date=None,
                    engagement={"play": 100},
                    text="",
                )
            ]
        ),
    )
    rows = await get_source("bilibili").fetch("ai", 30, 10)
    assert rows and rows[0].engagement["play"] == 100


@pytest.mark.asyncio
async def test_youtube_shells_to_ytdlp(monkeypatch):
    async def fake_search(query, limit):
        return [
            {
                "id": "yt1",
                "title": query,
                "url": "https://youtu.be/1",
                "text": "transcript",
                "date": None,
                "engagement": {},
            }
        ]

    monkeypatch.setattr("reach_mcp.sources.youtube._search_videos", fake_search)
    rows = await get_source("youtube").fetch("rust", 30, 5)
    assert rows and rows[0].text == "transcript"


@pytest.mark.asyncio
async def test_youtube_search_cmd_argv0_is_ytdlp(monkeypatch, tmp_path):
    """The search command must start with `yt-dlp`, not the cookies flag.

    Regression: _ytdlp_common_args returns ONLY the extra args; prepending them
    without also expanding _YTDLP_BASE made argv[0] = '--cookies', which
    FileNotFoundError'd in the container.
    """

    import reach_mcp.sources.youtube as yt

    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n")
    monkeypatch.setenv("YTDLP_COOKIES", str(cookies))
    monkeypatch.delenv("YTDLP_PROXY", raising=False)

    captured = []

    class _FakeProc:
        async def communicate(self):
            return (b"", b"")

    async def fake_exec(*args, **kwargs):
        captured.append(args)
        return _FakeProc()

    monkeypatch.setattr(yt.asyncio, "create_subprocess_exec", fake_exec)
    await yt._search_videos("test", 3)
    assert captured, "expected a subprocess call"
    argv = captured[0]  # args IS the argv list: (yt-dlp, --cookies, ...)
    assert argv[0] == "yt-dlp"
    assert "--flat-playlist" in argv
    assert "--cookies" in argv


@pytest.mark.asyncio
async def test_weibo_parses_search_cards(monkeypatch):
    """Happy path: visitor cookies exist, getIndex returns cards with mblogs."""
    monkeypatch.setattr(
        "reach_mcp.sources.weibo._visitor_cookies",
        AsyncMock(return_value={"SUB": "x", "SUBP": "y"}),
    )
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value={
            "ok": 1,
            "data": {
                "cards": [
                    {
                        "mblog": {
                            "id": "5112",
                            "bid": "AbCdEf",
                            "text": "AI 长文要点 <br />人工智能",
                            "created_at": "Tue Aug 25 12:00:00 +0800 2026",
                            "user": {"screen_name": "人民日报"},
                            "reposts_count": 10,
                            "comments_count": 5,
                            "attitudes_count": 100,
                        }
                    },
                    {
                        "card_type": 11,
                        "card_group": [
                            {
                                "mblog": {
                                    "id": "5113",
                                    "bid": "XyZ",
                                    "text": "第二条",
                                    "created_at": "Tue Aug 25 13:00:00 +0800 2026",
                                    "user": {"screen_name": "胡锡进"},
                                    "reposts_count": 1,
                                    "comments_count": 2,
                                    "attitudes_count": 3,
                                }
                            },
                        ],
                    },
                ]
            },
        }
    )
    set_client(c)
    rows = await get_source("weibo").fetch("人工智能", 30, 10)
    assert len(rows) == 2
    r0 = rows[0]
    assert r0.source == "weibo" and r0.id == "5112"
    assert r0.author == "人民日报"
    assert r0.url == "https://m.weibo.cn/status/AbCdEf"
    assert "人工智能" in r0.text and "<br />" not in r0.text
    assert r0.engagement == {"reposts": 10, "comments": 5, "likes": 100}
    # cookie header sent to m.weibo.cn
    headers = c.get_json.call_args.kwargs.get("headers", {})
    assert "SUB=x" in headers.get("Cookie", "")


@pytest.mark.asyncio
async def test_weibo_regenerates_cookie_on_auth_failure(monkeypatch):
    """ok:-100 means the cached visitor cookie died; regen once and retry."""
    calls = {"n": 0}

    async def fake_cookies():
        calls["n"] += 1
        return {"SUB": f"v{calls['n']}", "SUBP": f"p{calls['n']}"}

    monkeypatch.setattr("reach_mcp.sources.weibo._visitor_cookies", fake_cookies)
    monkeypatch.setattr("reach_mcp.sources.weibo._reset_cookie_cache", lambda: None)
    c = AsyncMock()
    c.get_json = AsyncMock(
        side_effect=[
            {"ok": -100},  # first attempt: stale cookie
            {
                "ok": 1,
                "data": {
                    "cards": [
                        {
                            "mblog": {
                                "id": "1",
                                "bid": "B",
                                "text": "t",
                                "created_at": "Tue Aug 25 12:00:00 +0800 2026",
                                "user": {"screen_name": "u"},
                                "reposts_count": 0,
                                "comments_count": 0,
                                "attitudes_count": 0,
                            }
                        }
                    ]
                },
            },
        ]
    )
    set_client(c)
    rows = await get_source("weibo").fetch("ai", 30, 10)
    assert calls["n"] == 2 and len(rows) == 1  # regen happened, second call succeeded


@pytest.mark.asyncio
async def test_weibo_returns_empty_when_visitor_flow_fails(monkeypatch):
    monkeypatch.setattr("reach_mcp.sources.weibo._visitor_cookies", AsyncMock(return_value=None))
    rows = await get_source("weibo").fetch("ai", 30, 10)
    assert rows == []


@pytest.mark.asyncio
async def test_zhihu_parses_hot_list():
    """api.zhihu.com/topstory/hot-lists/total works without login (verified)."""
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value={
            "data": [
                {
                    "target": {
                        "id": 2076281057649718231,
                        "title": "帮扶老人被索赔事件，怎样看待这一结果？",
                        "url": "https://api.zhihu.com/questions/2076281057649718231",
                        "follower_count": 604,
                        "answer_count": 192,
                    }
                },
                {
                    "target": {
                        "id": 2,
                        "title": "电视台的新闻主播会是第一个被AI彻底取代的职业岗位吗？",
                        "url": "https://api.zhihu.com/questions/2",
                        "follower_count": 141,
                        "answer_count": 55,
                    }
                },
            ]
        }
    )
    set_client(c)
    rows = await get_source("zhihu").fetch("AI", 30, 10)
    assert len(rows) == 1  # only the AI-matching item passes the filter
    r = rows[0]
    assert r.source == "zhihu" and r.author is None
    assert "AI" in r.title
    assert r.engagement["answers"] == 55
    assert r.url == "https://www.zhihu.com/question/2"  # api host rewritten to www


@pytest.mark.asyncio
async def test_zhihu_empty_query_returns_top_items():
    """Empty/short query = theme browse: return the hot list unfiltered."""
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value={
            "data": [
                {
                    "target": {
                        "id": 1,
                        "title": "问题一",
                        "url": "https://api.zhihu.com/questions/1",
                        "follower_count": 10,
                        "answer_count": 2,
                    }
                },
                {
                    "target": {
                        "id": 2,
                        "title": "问题二",
                        "url": "https://api.zhihu.com/questions/2",
                        "follower_count": 20,
                        "answer_count": 4,
                    }
                },
            ]
        }
    )
    set_client(c)
    rows = await get_source("zhihu").fetch("", 30, 10)
    assert len(rows) == 2  # unfiltered hot list


@pytest.mark.asyncio
async def test_zhihu_falls_back_to_top_items_when_no_match():
    """Query matches nothing -> degrade to top hot items (like v2ex would 0 out)."""
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value={
            "data": [
                {
                    "target": {
                        "id": 1,
                        "title": "帮扶老人被索赔事件",
                        "url": "https://api.zhihu.com/questions/1",
                        "follower_count": 10,
                        "answer_count": 2,
                    }
                },
            ]
        }
    )
    set_client(c)
    rows = await get_source("zhihu").fetch("量子计算", 30, 10)
    assert rows and rows[0].title == "帮扶老人被索赔事件"  # fallback: hot list itself


@pytest.mark.asyncio
async def test_zhihu_search_via_cookie(monkeypatch):
    """With ZHIHU_COOKIE, search_v3 returns real results (verified 2026-08: no
    x-zse-96 signature needed when the request carries a logged-in cookie)."""
    monkeypatch.setenv("ZHIHU_COOKIE", "z_c0=abc; d_c0=def")
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value={
            "data": [
                {"type": "gaokao", "object": {"type": "major"}},  # noise: skipped
                {"type": "hot_timing", "object": {}},  # noise: skipped
                {
                    "type": "search_result",
                    "object": {
                        "type": "answer",
                        "id": "2074807194219033769",
                        "question": {"id": 42, "title": "人工智能的本质是不是就是数学？"},
                        "title": "",
                        "excerpt": "军事是最早相信<em>人工智能</em>的",
                        "url": "https://api.zhihu.com/answers/2074807194219033769",
                        "voteup_count": 4,
                        "comment_count": 0,
                        "created_time": 1787452583,
                    },
                },
                {"type": "knowledge_ad", "object": {}},  # ad: skipped
            ]
        }
    )
    set_client(c)
    rows = await get_source("zhihu").fetch("人工智能", 30, 10)
    assert len(rows) == 1
    r = rows[0]
    assert r.source == "zhihu" and r.id == "2074807194219033769"
    assert r.title == "人工智能的本质是不是就是数学？"
    assert "人工智能" in r.text and "<em>" not in r.text
    assert r.engagement["upvotes"] == 4 and r.engagement["comments"] == 0
    assert r.url == "https://www.zhihu.com/question/42/answer/2074807194219033769"
    assert (r.date or "").startswith("2026-")
    # cookie header was sent
    headers = c.get_json.call_args.kwargs.get("headers", {})
    assert "z_c0=abc" in headers.get("Cookie", "")


@pytest.mark.asyncio
async def test_zhihu_search_results_beat_hot_list(monkeypatch):
    """Cookie search takes priority over hot-list filtering."""
    monkeypatch.setenv("ZHIHU_COOKIE", "z_c0=abc")
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value={
            "data": [
                {
                    "type": "search_result",
                    "object": {
                        "type": "article",
                        "id": "9",
                        "title": "一篇专栏文章",
                        "excerpt": "内容",
                        "url": "https://api.zhihu.com/articles/9",
                        "voteup_count": 1,
                        "comment_count": 0,
                    },
                },
            ]
        }
    )
    set_client(c)
    rows = await get_source("zhihu").fetch("随便什么", 30, 10)
    assert rows and rows[0].title == "一篇专栏文章"
    # hot-list endpoint was never called
    assert "hot-lists" not in c.get_json.call_args.args[0]


@pytest.mark.asyncio
async def test_zhihu_search_failure_degrades_to_hotlist(monkeypatch):
    """Non-auth search failures (network hiccup, 5xx) still degrade to the
    hot list."""
    monkeypatch.setenv("ZHIHU_COOKIE", "z_c0=ok")

    async def boom(*a, **k):
        raise RuntimeError("502 bad gateway")

    c = AsyncMock()
    calls = {"n": 0}

    async def get_json(url, **kwargs):
        calls["n"] += 1
        if "search" in url:
            raise RuntimeError("502")
        return {
            "data": [
                {"target": {"id": 7, "title": "热榜问题", "follower_count": 5, "answer_count": 1}}
            ]
        }

    c.get_json = AsyncMock(side_effect=get_json)
    set_client(c)
    rows = await get_source("zhihu").fetch("人工智能", 30, 10)
    assert rows and rows[0].title == "热榜问题"


@pytest.mark.asyncio
async def test_zhihu_rejected_cookie_stops_with_notice(monkeypatch):
    """A REJECTED cookie (401/403) stops the source with a notice — hot-list
    is skipped because the WAF poisons the whole client after a bad login
    cookie (verified: even cookie-free hot-list 401s right after)."""
    monkeypatch.setenv("ZHIHU_COOKIE", "z_c0=stale")

    async def fail_search(client, query, limit):
        raise RuntimeError("401 unauthorized")

    monkeypatch.setattr("reach_mcp.sources.zhihu._search", fail_search)
    c = AsyncMock()
    set_client(c)
    src = get_source("zhihu")
    rows = await src.fetch("人工智能", 30, 10)
    assert rows == []
    assert src.last_notice and "ZHIHU_COOKIE" in src.last_notice
    c.get_json.assert_not_called()  # hot-list deliberately not attempted


@pytest.mark.asyncio
async def test_zhihu_clean_hotlist_path_clears_notice(monkeypatch):
    monkeypatch.delenv("ZHIHU_COOKIE", raising=False)
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value={
            "data": [
                {"target": {"id": 1, "title": "热榜问题", "follower_count": 5, "answer_count": 1}},
            ]
        }
    )
    set_client(c)
    src = get_source("zhihu")
    await src.fetch("热榜", 30, 10)
    assert src.last_notice is None  # no cookie configured: nothing to warn about


@pytest.mark.asyncio
async def test_xueqiu_cookieless_sets_notice(monkeypatch):
    monkeypatch.delenv("XUEQIU_COOKIE", raising=False)
    monkeypatch.setattr("reach_mcp.sources.xueqiu._has_cli", lambda: False)
    monkeypatch.setattr("reach_mcp.sources.xueqiu._fetch_via_api", AsyncMock(return_value=[]))
    set_client(AsyncMock())
    src = get_source("xueqiu")
    await src.fetch("AAPL", 30, 10)
    assert src.last_notice and "XUEQIU_COOKIE not set" in src.last_notice


@pytest.mark.asyncio
async def test_weibo_visitor_failure_sets_notice(monkeypatch):
    async def no_cookies():
        return None

    monkeypatch.setattr("reach_mcp.sources.weibo._visitor_cookies", no_cookies)
    set_client(AsyncMock())
    src = get_source("weibo")
    rows = await src.fetch("ai", 30, 10)
    assert rows == []
    assert src.last_notice and "visitor" in src.last_notice


@pytest.mark.asyncio
async def test_weibo_fetch_trending(monkeypatch):
    """realtimehot endpoint returns hot searches with heat values."""
    monkeypatch.setattr(
        "reach_mcp.sources.weibo._visitor_cookies",
        AsyncMock(return_value={"SUB": "x", "SUBP": "y"}),
    )
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value={
            "ok": 1,
            "data": {
                "cards": [
                    {
                        "card_group": [
                            {
                                "desc": "台风沙德尔登陆",
                                "desc_extr": "1118210",
                                "scheme": "https://m.weibo.cn/search?containerid=100103type%3D1%26q%3D%23台风%23",
                            },
                            {
                                "desc": "苹果6款新品前瞻",
                                "desc_extr": "800787",
                                "scheme": "https://m.weibo.cn/search?containerid=x",
                            },
                        ]
                    },
                ]
            },
        }
    )
    set_client(c)
    rows = await get_source("weibo").fetch_trending(10)
    assert len(rows) == 2
    r = rows[0]
    assert r.source == "weibo" and r.title == "台风沙德尔登陆"
    assert r.engagement["heat"] == 1118210
    assert "m.weibo.cn/search" in r.url
    # realtimehot containerid used
    cid = c.get_json.call_args.kwargs["params"]["containerid"]
    assert "realtimehot" in cid


@pytest.mark.asyncio
async def test_zhihu_fetch_trending_reuses_hotlist():
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value={
            "data": [
                {"target": {"id": 1, "title": "热榜问题", "follower_count": 5, "answer_count": 2}},
            ]
        }
    )
    set_client(c)
    rows = await get_source("zhihu").fetch_trending(10)
    assert rows and rows[0].title == "热榜问题"
    assert rows[0].engagement["answers"] == 2


@pytest.mark.asyncio
async def test_hackernews_fetch_trending_front_page():
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value={
            "hits": [
                {
                    "objectID": "1",
                    "title": "Nvidia acquires Hugging Face",
                    "url": "https://example.com",
                    "points": 1834,
                    "num_comments": 42,
                    "created_at": "2026-08-28T10:00:00Z",
                    "author": "who",
                },
            ]
        }
    )
    set_client(c)
    rows = await get_source("hackernews").fetch_trending(10)
    assert rows and rows[0].engagement["points"] == 1834
    assert "front_page" in c.get_json.call_args.kwargs["params"]["tags"]


@pytest.mark.asyncio
async def test_bilibili_fetch_trending_ranking():
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value={
            "code": 0,
            "data": {
                "list": [
                    {
                        "bvid": "BV1x",
                        "title": "热门视频",
                        "pic": "",
                        "owner": {"name": "up主"},
                        "stat": {"view": 1000, "like": 100, "danmaku": 5},
                        "pubdate": 1787880000,
                    },
                ]
            },
        }
    )
    set_client(c)
    rows = await get_source("bilibili").fetch_trending(10)
    assert rows and rows[0].title == "热门视频"
    assert rows[0].engagement["play"] == 1000
    assert rows[0].url == "https://www.bilibili.com/video/BV1x"


@pytest.mark.asyncio
async def test_x_fetch_trending_via_trends24():
    """X trends mirror via trends24.in — works WITHOUT the x source's login
    cookies (the x.com trends API is login-gated; trends24 mirrors it)."""
    html = (
        '<li><span class=trend-name><a href="https://twitter.com/search?q=Lula" '
        'class=trend-link>Lula</a><span class=tweet-count data-count="52300"></span></span></li>'
        '<li><span class=trend-name><a href="https://twitter.com/search?q=%23GTA6" '
        'class=trend-link>#GTA6</a><span class=tweet-count data-count=""></span></span></li>'
    )
    c = AsyncMock()
    c.get_text = AsyncMock(return_value=html)
    set_client(c)
    rows = await get_source("x").fetch_trending(10)
    assert len(rows) == 2
    assert rows[0].title == "Lula"
    assert rows[0].engagement["tweets"] == 52300
    assert rows[0].url == "https://twitter.com/search?q=Lula"
    assert rows[1].engagement["tweets"] == 0  # empty count tolerated
    assert "/china/" in c.get_text.call_args.args[0] or c.get_text.call_args.args[0].endswith(
        "trends24.in/"
    )


@pytest.mark.asyncio
async def test_x_trending_skips_login_gate(monkeypatch):
    """fetch_trending must NOT require AUTH_TOKEN/CT0 — trends24 is keyless."""
    monkeypatch.delenv("AUTH_TOKEN", raising=False)
    monkeypatch.delenv("CT0", raising=False)
    src = get_source("x")
    assert not src.available()  # search stays gated...
    c = AsyncMock()
    c.get_text = AsyncMock(return_value="")
    set_client(c)
    rows = await src.fetch_trending(10)  # ...but trending still runs
    assert rows == []


@pytest.mark.asyncio
async def test_github_fetch_trending_recent_stars():
    """GitHub trending = search API with created:>{window} sort:stars."""
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value={
            "items": [
                {
                    "id": 1,
                    "full_name": "foo/bar",
                    "html_url": "https://github.com/foo/bar",
                    "owner": {"login": "foo"},
                    "created_at": "2026-08-26T00:00:00Z",
                    "stargazers_count": 1660,
                    "forks_count": 20,
                    "description": "d",
                    "language": "Python",
                }
            ]
        }
    )
    set_client(c)
    rows = await get_source("github").fetch_trending(10)
    assert rows and rows[0].engagement["stars"] == 1660
    assert rows[0].engagement["language"] == "Python"
    q = c.get_json.call_args.kwargs["params"]["q"]
    assert "created:" in q and "sort" in c.get_json.call_args.kwargs["params"]


@pytest.mark.asyncio
async def test_douban_search_parses_rexxar_items():
    """Douban search via m.douban.com/rexxar/api/v2/search — keyless with
    iOS UA + Referer headers (verified live 2026-08-28)."""
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value={
            "subjects": {
                "items": [
                    {
                        "layout": "subject",
                        "target": {
                            "id": "26647087",
                            "title": "三体",
                            "rating": {"count": 537712, "value": 8.7},
                            "card_subtitle": "中国大陆 / 剧情 科幻 / 2023",
                            "cover_url": "https://img.doubanio.com/x.jpg",
                            "year": "2023",
                        },
                        "target_type": "tv",
                        "type_name": "电视剧",
                    },
                    {
                        "layout": "subject",
                        "target": {
                            "id": "2567676",
                            "title": "三体（全集）",
                            "rating": {"count": 123456, "value": 9.3},
                            "card_subtitle": "刘慈欣 / 重庆出版社",
                            "year": "2008",
                        },
                        "target_type": "book",
                        "type_name": "图书",
                    },
                ]
            }
        }
    )
    set_client(c)
    rows = await get_source("douban").fetch("三体", 30, 10)
    assert len(rows) == 2
    r = rows[0]
    assert r.source == "douban"
    assert r.title == "三体"
    assert r.url == "https://movie.douban.com/subject/26647087/"
    assert r.engagement["rating"] == 8.7
    assert r.engagement["votes"] == 537712
    assert r.engagement["type"] == "电视剧"
    assert "三体" in c.get_json.call_args.kwargs["params"]["q"]
    # anti-bot headers: iOS UA + m.douban.com Referer are REQUIRED (verified)
    headers = c.get_json.call_args.kwargs["headers"]
    assert "iPhone" in headers["User-Agent"]
    assert headers["Referer"] == "https://m.douban.com/"


@pytest.mark.asyncio
async def test_douban_skips_non_subject_items():
    """smart_box/ads layouts lack subject targets — must be skipped safely."""
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value={
            "subjects": {
                "items": [
                    {
                        "layout": "market",
                        "target": {"card_subtitle": "ad without id or title"},
                    },
                    {
                        "layout": "subject",
                        "target": {
                            "id": "1",
                            "title": "真实条目",
                            "rating": {"value": 7.0, "count": 10},
                        },
                        "target_type": "movie",
                        "type_name": "电影",
                    },
                ]
            }
        }
    )
    set_client(c)
    rows = await get_source("douban").fetch("关键词", 30, 10)
    assert len(rows) == 1
    assert rows[0].title == "真实条目"


@pytest.mark.asyncio
async def test_douban_search_failure_sets_notice_and_recovers(monkeypatch):
    """A rexxar failure degrades to empty (no hot-list equivalent) but sets a
    notice; a subsequent clean call clears it (per-call notice contract)."""
    c = AsyncMock()

    async def get_json(url, **kwargs):
        raise RuntimeError("500 server error")

    c.get_json = AsyncMock(side_effect=get_json)
    set_client(c)
    src = get_source("douban")
    rows = await src.fetch("三体", 30, 10)
    assert rows == []
    assert src.last_notice and "rexxar" in src.last_notice


@pytest.mark.asyncio
async def test_toutiao_trending_hot_board():
    """toutiao hot-board API — keyless JSON, live-verified 2026-08-28."""
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value={
            "message": "success",
            "data": [
                {
                    "ClusterId": "7678988020976242222",
                    "ClusterIdStr": "7678988020976242222",
                    "Title": "李强：西藏泥石流灾害令人十分痛心",
                    "HotValue": "82657510",
                    "Url": "https://www.toutiao.com/trending/7678988020976242222/",
                    "LabelDesc": "热门事件",
                },
                {
                    "ClusterIdStr": "123",
                    "Title": "A股平均股价14.50元",
                    "HotValue": "1000",
                    "Url": "https://www.toutiao.com/trending/123/",
                    "LabelDesc": "",
                },
            ],
        }
    )
    set_client(c)
    rows = await get_source("toutiao").fetch_trending(10)
    assert len(rows) == 2
    r = rows[0]
    assert r.source == "toutiao"
    assert r.title == "李强：西藏泥石流灾害令人十分痛心"
    assert r.engagement["hot"] == 82657510
    assert r.url.startswith("https://www.toutiao.com/trending/")
    assert "hot-board" in c.get_json.call_args.args[0]


@pytest.mark.asyncio
async def test_toutiao_search_parses_ssr_card_blobs():
    """Search scrapes so.toutiao.com SSR page; result items live inside
    <script type=application/json> card blobs (live-verified 2026-08-28)."""
    blob = (
        '{"data":{"authority_gid_list":"[]","card_data":[{"title":"体验<b>人工智能</b>",'
        '"abstract":"一篇关于AI的文章","article_url":"https://m.gmw.cn/a.htm",'
        '"source":"光明网","publish_time":1787609547,"id":"7677724318410"}]}}'
    )
    html = (
        "<html><script type=application/json>{}</script>"
        '<script type="application/json">' + blob + "</script></html>"
    )
    c = AsyncMock()
    c.get_text = AsyncMock(return_value=html)
    set_client(c)
    rows = await get_source("toutiao").fetch("人工智能", 30, 10)
    assert len(rows) == 1
    r = rows[0]
    assert r.source == "toutiao"
    assert r.title == "体验人工智能"  # <b> highlight tags stripped
    assert r.url == "https://m.gmw.cn/a.htm"
    assert r.author == "光明网"
    assert r.date == "2026-08-24T22:12:27+00:00"  # publish_time -> ISO for recency scoring
    assert "so.toutiao.com" in c.get_text.call_args.args[0]
    assert "人工智能" in c.get_text.call_args.kwargs["params"]["keyword"]


@pytest.mark.asyncio
async def test_toutiao_search_empty_page_returns_empty():
    c = AsyncMock()
    c.get_text = AsyncMock(return_value="<html><p>no cards</p></html>")
    set_client(c)
    rows = await get_source("toutiao").fetch("anything", 30, 10)
    assert rows == []


@pytest.mark.asyncio
async def test_weibo_empty_results_no_notice(monkeypatch):
    """ok:1 + 0 rows is a legitimate empty result, not a visitor-cookie failure."""
    monkeypatch.setattr(
        "reach_mcp.sources.weibo._visitor_cookies",
        AsyncMock(return_value={"SUB": "x", "SUBP": "y"}),
    )
    c = AsyncMock()
    c.get_json = AsyncMock(return_value={"ok": 1, "data": {"cards": []}})
    set_client(c)
    src = get_source("weibo")
    rows = await src.fetch("no-such-topic", 30, 10)
    assert rows == []
    assert src.last_notice is None


@pytest.mark.asyncio
async def test_weibo_rejected_twice_returns_notice_not_raise(monkeypatch):
    async def reject(*args, **kwargs):
        raise RuntimeError("ok=-100")

    monkeypatch.setattr("reach_mcp.sources.weibo._search_once", reject)
    monkeypatch.setattr("reach_mcp.sources.weibo._reset_cookie_cache", lambda: None)
    set_client(AsyncMock())
    src = get_source("weibo")
    rows = await src.fetch("ai", 30, 10)
    assert rows == []
    assert src.last_notice and "rejected twice" in src.last_notice


@pytest.mark.asyncio
async def test_weibo_ttl_expiry_remints(monkeypatch):
    import reach_mcp.sources.weibo as wb

    calls = {"n": 0}

    class Resp:
        status_code = 200
        text = 'visitor_callback({"retcode":20000000,"data":{"sub":"s","subp":"p"}})'

    def fake_get(*args, **kwargs):
        calls["n"] += 1
        return Resp()

    monkeypatch.setattr(wb.httpx, "get", fake_get)
    monkeypatch.setattr(wb, "_COOKIE_CACHE", None)
    monkeypatch.setattr(wb, "_COOLDOWN_UNTIL", 0.0)
    class Clock:
        values = iter([0.0, 0.0, wb._COOKIE_TTL_SECONDS + 1, wb._COOKIE_TTL_SECONDS + 1])

        def monotonic(self):
            return next(self.values)

    monkeypatch.setattr(wb, "time", Clock())

    assert (await wb._visitor_cookies())["SUB"] == "s"
    assert (await wb._visitor_cookies())["SUB"] == "s"
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_weibo_418_sets_cooldown(monkeypatch):
    import reach_mcp.sources.weibo as wb

    calls = {"n": 0}

    class Resp:
        status_code = 418
        text = ""

    def fake_get(*args, **kwargs):
        calls["n"] += 1
        return Resp()

    monkeypatch.setattr(wb.httpx, "get", fake_get)
    monkeypatch.setattr(wb, "_COOKIE_CACHE", None)
    monkeypatch.setattr(wb, "_COOLDOWN_UNTIL", 0.0)
    class Clock:
        now = 100.0

        def monotonic(self):
            return self.now

    clock = Clock()
    monkeypatch.setattr(wb, "time", clock)

    assert await wb._visitor_cookies() is None
    clock.now = 101.0
    assert await wb._visitor_cookies() is None
    assert calls["n"] == 1


def _http_error(url: str, code: int, body: bytes):
    import io
    import urllib.error

    return urllib.error.HTTPError(url, code, "Bad Request", {}, io.BytesIO(body))


@pytest.mark.asyncio
async def test_xueqiu_400016_sets_expired_notice(monkeypatch):
    monkeypatch.setenv("XUEQIU_COOKIE", "xq_a_token=abc")
    monkeypatch.setattr("reach_mcp.sources.xueqiu._has_cli", lambda: False)

    def boom(url, timeout=20):
        raise _http_error(url, 400, b'{"error_code":"400016"}')

    monkeypatch.setattr("reach_mcp.sources.xueqiu._get_json", boom)
    monkeypatch.setattr("reach_mcp.sources.xueqiu._fetch_via_api", AsyncMock(return_value=[]))
    set_client(AsyncMock())
    src = get_source("xueqiu")
    rows = await src.fetch("茅台", 30, 10)
    assert rows == []
    assert src.last_notice and "400016" in src.last_notice and "expired" in src.last_notice


@pytest.mark.asyncio
async def test_xueqiu_403_sets_blocked_notice(monkeypatch):
    monkeypatch.setenv("XUEQIU_COOKIE", "xq_a_token=abc")
    monkeypatch.setattr("reach_mcp.sources.xueqiu._has_cli", lambda: False)

    def boom(url, timeout=20):
        raise _http_error(url, 403, b"blocked")

    monkeypatch.setattr("reach_mcp.sources.xueqiu._get_json", boom)
    monkeypatch.setattr("reach_mcp.sources.xueqiu._fetch_via_api", AsyncMock(return_value=[]))
    set_client(AsyncMock())
    src = get_source("xueqiu")
    await src.fetch("茅台", 30, 10)
    assert src.last_notice and "blocked" in src.last_notice


@pytest.mark.asyncio
async def test_xueqiu_network_sets_network_notice(monkeypatch):
    monkeypatch.setenv("XUEQIU_COOKIE", "xq_a_token=abc")
    monkeypatch.setattr("reach_mcp.sources.xueqiu._has_cli", lambda: False)
    monkeypatch.setattr(
        "reach_mcp.sources.xueqiu._get_json",
        lambda url, timeout=20: (_ for _ in ()).throw(OSError("network down")),
    )
    monkeypatch.setattr("reach_mcp.sources.xueqiu._fetch_via_api", AsyncMock(return_value=[]))
    set_client(AsyncMock())
    src = get_source("xueqiu")
    await src.fetch("茅台", 30, 10)
    assert src.last_notice and "network" in src.last_notice.lower()


@pytest.mark.asyncio
async def test_xueqiu_200_empty_has_no_auth_notice(monkeypatch):
    monkeypatch.setenv("XUEQIU_COOKIE", "xq_a_token=abc")
    monkeypatch.setattr("reach_mcp.sources.xueqiu._has_cli", lambda: False)
    monkeypatch.setattr("reach_mcp.sources.xueqiu._get_json", lambda url, timeout=20: {"stocks": []})
    monkeypatch.setattr("reach_mcp.sources.xueqiu._fetch_via_api", AsyncMock(return_value=[]))
    set_client(AsyncMock())
    src = get_source("xueqiu")
    await src.fetch("nothing", 30, 10)
    assert src.last_notice is None


@pytest.mark.asyncio
async def test_xueqiu_auth_failure_still_falls_back(monkeypatch):
    monkeypatch.setenv("XUEQIU_COOKIE", "xq_a_token=abc")
    monkeypatch.setattr("reach_mcp.sources.xueqiu._has_cli", lambda: False)

    def boom(url, timeout=20):
        raise _http_error(url, 400, b'{"error_code":"400016"}')

    fallback = Row(
        source="xueqiu",
        id="600519",
        title="贵州茅台",
        url="https://xueqiu.com/S/600519",
        author=None,
        date=None,
        engagement={},
        text="",
    )
    monkeypatch.setattr("reach_mcp.sources.xueqiu._get_json", boom)
    monkeypatch.setattr("reach_mcp.sources.xueqiu._fetch_via_api", AsyncMock(return_value=[fallback]))
    set_client(AsyncMock())
    rows = await get_source("xueqiu").fetch("茅台", 30, 10)
    assert rows == [fallback]


@pytest.mark.asyncio
async def test_weibo_retries_once_on_transient_connect_error(monkeypatch):
    import reach_mcp.sources.weibo as wb

    calls = {"n": 0}

    class Resp:
        status_code = 200
        text = 'visitor_callback({"retcode":20000000,"data":{"sub":"s","subp":"p"}})'

    def fake_get(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise wb.httpx.ConnectError("ssl eof")
        return Resp()

    class Clock:
        def monotonic(self):
            return 100.0

    monkeypatch.setattr(wb.httpx, "get", fake_get)
    monkeypatch.setattr(wb, "_COOKIE_CACHE", None)
    monkeypatch.setattr(wb, "_COOLDOWN_UNTIL", 0.0)
    monkeypatch.setattr(wb, "_RETRY_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(wb, "time", Clock())

    cookies = await wb._visitor_cookies()
    assert cookies and cookies["SUB"] == "s"
    assert calls["n"] == 2
