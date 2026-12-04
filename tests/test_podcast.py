from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import reach_mcp.sources.podcast as podcast
from reach_mcp.sources import get_source
from reach_mcp.sources.base import set_client


def _itunes(*pods):
    return {
        "resultCount": len(pods),
        "results": [
            {
                "collectionId": i,
                "collectionName": name,
                "artistName": f"Host {i}",
                "feedUrl": feed,
            }
            for i, (name, feed) in enumerate(pods, 1)
        ],
    }


def _feed(items):
    body = ""
    for it in items:
        body += (
            "<item>"
            f"<title>{it['title']}</title>"
            f"<link>{it.get('link', 'https://example.com/e')}</link>"
            f"<guid>{it.get('guid', it['title'])}</guid>"
            f"<pubDate>{it['pub']}</pubDate>"
            f"<description>{it.get('desc', '')}</description>"
            f'<enclosure url="{it.get("audio", "")}" type="audio/mpeg" length="1"/>'
            f"<itunes:duration>{it.get('duration', '')}</itunes:duration>"
            "</item>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">'
        f"<channel><title>Cast</title>{body}</channel></rss>"
    )


@pytest.fixture(autouse=True)
def _clear_cache():
    podcast._FEED_CACHE.clear()
    yield
    podcast._FEED_CACHE.clear()


@pytest.mark.asyncio
async def test_podcast_parses_itunes_and_rss():
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value=_itunes(
            ("Cast One", "https://feed.example/one.xml"),
            ("Cast Two", "https://feed.example/two.xml"),
        )
    )
    c.get_text = AsyncMock(
        side_effect=[
            _feed(
                [
                    {
                        "title": "Ep One",
                        "link": "https://example.com/ep1",
                        "guid": "ep1",
                        "pub": "Wed, 03 Dec 2026 10:00:00 GMT",
                        "desc": "<p>Hello &amp; world</p>",
                        "audio": "https://cdn.example/ep1.mp3",
                        "duration": "1:02:03",
                    }
                ]
            ),
            _feed(
                [
                    {
                        "title": "Ep Two",
                        "link": "https://example.com/ep2",
                        "guid": "ep2",
                        "pub": "Thu, 04 Dec 2026 10:00:00 GMT",
                        "audio": "https://cdn.example/ep2.mp3",
                        "duration": "00:05:00",
                    }
                ]
            ),
        ]
    )
    set_client(c)
    rows = await get_source("podcast").fetch("商业", 30, 10)

    assert len(rows) == 2
    assert rows[0].source == "podcast"
    assert rows[0].title == "Ep One"
    assert rows[0].author == "Cast One"
    assert rows[0].audio_url == "https://cdn.example/ep1.mp3"
    assert rows[0].duration_min == 62
    assert "Hello & world" in rows[0].text
    assert rows[0].date and rows[0].date.startswith("2026-12-03")
    assert rows[1].author == "Cast Two"

    params = c.get_json.call_args.kwargs["params"]
    assert params["media"] == "podcast"
    assert params["term"] == "商业"
    assert params["country"] == "cn"


@pytest.mark.asyncio
async def test_podcast_skips_non_rss_feed():
    c = AsyncMock()
    c.get_json = AsyncMock(
        return_value=_itunes(
            ("Bad", "https://feed.example/bad.xml"),
            ("Good", "https://feed.example/good.xml"),
        )
    )
    c.get_text = AsyncMock(
        side_effect=[
            "<html>not a feed</html>",
            _feed(
                [
                    {
                        "title": "Good Ep",
                        "pub": "Wed, 03 Dec 2026 10:00:00 GMT",
                        "audio": "https://cdn.example/g.mp3",
                    }
                ]
            ),
        ]
    )
    set_client(c)
    rows = await get_source("podcast").fetch("x", 30, 10)
    assert [r.title for r in rows] == ["Good Ep"]


@pytest.mark.asyncio
async def test_podcast_filters_by_days():
    c = AsyncMock()
    c.get_json = AsyncMock(return_value=_itunes(("Cast", "https://feed.example/one.xml")))
    c.get_text = AsyncMock(
        return_value=_feed(
            [
                {
                    "title": "Old",
                    "pub": "Wed, 03 Dec 2025 10:00:00 GMT",
                    "audio": "https://cdn.example/old.mp3",
                },
                {
                    "title": "New",
                    "pub": "Wed, 03 Dec 2026 10:00:00 GMT",
                    "audio": "https://cdn.example/new.mp3",
                },
            ]
        )
    )
    set_client(c)
    rows = await get_source("podcast").fetch("x", 7, 10)
    assert [r.title for r in rows] == ["New"]


@pytest.mark.asyncio
async def test_podcast_itunes_failure_sets_notice():
    c = AsyncMock()
    c.get_json = AsyncMock(side_effect=RuntimeError("itunes down"))
    set_client(c)
    src = get_source("podcast")
    rows = await src.fetch("x", 30, 10)
    assert rows == []
    assert src.last_notice and "iTunes" in src.last_notice


@pytest.mark.asyncio
async def test_podcast_all_feeds_fail_sets_notice():
    c = AsyncMock()
    c.get_json = AsyncMock(return_value=_itunes(("Cast", "https://feed.example/one.xml")))
    c.get_text = AsyncMock(side_effect=RuntimeError("feed down"))
    set_client(c)
    src = get_source("podcast")
    rows = await src.fetch("x", 30, 10)
    assert rows == []
    assert src.last_notice and "feed" in src.last_notice.lower()


@pytest.mark.asyncio
async def test_podcast_feed_cache_avoids_refetch():
    c = AsyncMock()
    c.get_json = AsyncMock(return_value=_itunes(("Cast", "https://feed.example/one.xml")))
    c.get_text = AsyncMock(
        return_value=_feed(
            [
                {
                    "title": "Ep",
                    "pub": "Wed, 03 Dec 2026 10:00:00 GMT",
                    "audio": "https://cdn.example/e.mp3",
                }
            ]
        )
    )
    set_client(c)
    src = get_source("podcast")
    await src.fetch("one", 30, 10)
    await src.fetch("two", 30, 10)
    assert c.get_text.await_count == 1
    assert c.get_json.await_count == 2


@pytest.mark.asyncio
async def test_podcast_source_is_keyless():
    src = get_source("podcast")
    assert src.available() is True
    assert src.needs_auth is False
    assert src.required_env == ()
