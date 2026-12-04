from __future__ import annotations

import pkgutil
from datetime import datetime, timedelta, timezone

import pytest

from reach_mcp.pipeline import (
    CATEGORIES,
    DEFAULT_EXCLUDED,
    LEGACY_SOURCES,
    SourceReport,
    classify_error,
    cluster,
    dedup,
    expand_categories,
    render_source_summary,
    score,
)
from reach_mcp.sources.base import Item, Row, Source


def _item(source, title, url, eng, days_ago=0, score_=0.0):
    date = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
    return Item(
        source=source, id=url, title=title, url=url, engagement=eng, date=date, score=score_
    )


def test_dedup_by_url():
    a = _item("reddit", "T", "https://x.com/a", {"upvotes": 10})
    b = _item("x", "T2", "https://x.com/a", {"likes": 5})  # same URL
    c = _item("hn", "T3", "https://x.com/b", {"points": 7})
    out = dedup([a, b, c])
    assert len(out) == 2
    # keep the higher-scored one at that URL
    assert {i.url for i in out} == {"https://x.com/a", "https://x.com/b"}


def test_score_recency_and_engagement():
    old = _item("reddit", "old", "https://o", {"upvotes": 100}, days_ago=29)
    new = _item("reddit", "new", "https://n", {"upvotes": 10}, days_ago=1)
    scored = score([old, new], days=30)
    new_s = next(i for i in scored if i.url == "https://n").score
    old_s = next(i for i in scored if i.url == "https://o").score
    assert new_s > old_s  # recency outweighs raw upvotes here


def test_cluster_groups_near_dup():
    a = _item("reddit", "OpenAI ships thing", "https://r/1", {})
    b = _item("x", "OpenAI ships thing!!", "https://x/1", {})
    c = _item("hn", "Totally different", "https://h/1", {})
    out = cluster([a, b, c])
    clusters = {i.cluster for i in out}
    assert len(clusters) == 2  # a,b share a cluster; c alone
    ab = [i for i in out if i.url in ("https://r/1", "https://x/1")]
    assert ab[0].cluster == ab[1].cluster


def test_source_report_status():
    r = SourceReport(source="x", status="gated_off", count=0, error=None)
    assert r.status == "gated_off"


def test_classify_error_rate_limited():
    assert classify_error("HTTP 429 Too Many Requests") == "rate_limited"
    assert classify_error("monthly limit exceeded for credits") == "rate_limited"
    assert classify_error("quota exceeded") == "rate_limited"


def test_classify_error_generic():
    assert classify_error("connection reset") == "errored"
    assert classify_error("403 Forbidden") == "errored"


def test_expand_categories_both_empty_is_none():
    assert expand_categories(None, None) is None
    assert expand_categories([], []) is None


def test_expand_categories_expands_and_unions():
    out = expand_categories(["reddit"], ["tech"])
    assert out is not None
    # explicit sources kept, category members appended, no duplicates
    assert out[0] == "reddit"
    assert set(out) == {"reddit", *CATEGORIES["tech"]}
    assert len(out) == len(set(out))
    # passing a source already inside the category must not duplicate it
    out2 = expand_categories(["arxiv"], ["tech"])
    assert out2 is not None and out2.count("arxiv") == 1


def test_expand_categories_unknown_category_ignored():
    assert expand_categories(None, ["bogus"]) is None
    assert expand_categories(["reddit"], ["bogus"]) == ["reddit"]


def test_categories_cover_every_registered_source():
    # Compare against the source modules on disk, not the global registry —
    # other tests (test_registry, test_integration) register stub sources
    # ("free"/"gated"/"stub") into SOURCES that must not leak into categories.
    import reach_mcp.sources as pkg

    on_disk = {
        m.name
        for m in pkgutil.iter_modules(pkg.__path__)
        if m.name not in {"base", "__init__"} and not m.name.startswith("_")
    }
    grouped = {n for names in CATEGORIES.values() for n in names}
    assert grouped == on_disk - set(LEGACY_SOURCES)  # legacy sources are explicit-only


def test_podcast_is_keyless_and_xiaoyuzhou_is_legacy():
    assert CATEGORIES["podcast"] == ["podcast"]
    assert "podcast" in DEFAULT_EXCLUDED
    assert "xiaoyuzhou" not in CATEGORIES["social"]
    assert "xiaoyuzhou" in DEFAULT_EXCLUDED
    assert "xiaoyuzhou" in LEGACY_SOURCES


def test_sources_may_overlap_categories():
    # arxiv/dripstack/hackernews are intentionally in two categories —
    # category expansion unions, so overlap must not error or duplicate.
    assert "arxiv" in CATEGORIES["it"] and "arxiv" in CATEGORIES["tech"]
    out = expand_categories(None, ["it", "tech"])
    assert out is not None and out.count("arxiv") == 1


def test_render_summary_groups_empty_and_shows_counts():
    reports = [
        SourceReport(source="x", status="ok", count=3),
        SourceReport(source="reddit", status="ok", count=5),
        SourceReport(source="rss", status="no_results"),
        SourceReport(source="v2ex", status="gated_off"),
        SourceReport(source="tiktok", status="rate_limited", error="Monthly usage limit exceeded"),
        SourceReport(source="digg", status="errored", error="HTTP 429"),
    ]
    s = render_source_summary(reports)
    assert "reddit:5; x:3" in s or "x:3; reddit:5" in s  # ok sources w/ counts
    assert "EMPTY: rss, v2ex" in s  # silent merged on one line
    assert "QUOTA: tiktok(" in s and "limit" in s  # quota with reason
    assert "ERRORS: digg(" in s


def test_weibo_zhihu_in_social_category():
    """CN sources (2026-08): weibo full search, zhihu hot-list — both social."""
    assert "weibo" in CATEGORIES["social"]
    assert "zhihu" in CATEGORIES["social"]


def test_web_is_a_valid_category():
    """LLM callers keep passing category=["web"] (it's a source name listed in
    the category sentence of the tool description) — accept it as a category
    that expands to the `web` source instead of failing signature validation."""
    assert CATEGORIES["web"] == ["web"]
    assert expand_categories(None, ["web"]) == ["web"]
    # still a social member too — the grouped-covers-every-source invariant
    assert "web" in CATEGORIES["social"]


def test_source_report_notice_field_renders_in_summary():
    """Degraded-but-working sources surface a NOTICE line (e.g. zhihu cookie
    search fell back to the hot list — data is fine but the agent should know)."""
    reports = [
        SourceReport(
            source="zhihu",
            status="ok",
            count=30,
            notice="ZHIHU_COOKIE search failed (403) — showing 热榜 hot list instead; refresh the cookie for real search",
        ),
        SourceReport(source="weibo", status="ok", count=5),
    ]
    s = render_source_summary(reports)
    assert "NOTICE: zhihu" in s
    assert "热榜" in s
    assert "zhihu:30" in s  # still counted as ok
    assert "NOTICE: weibo" not in s


def test_weibo_visitor_failure_reported_when_cookieless_results():
    """If weibo's visitor flow dies entirely it returns no rows — that must NOT
    be a silent EMPTY: the summary should point at the visitor-cookie mechanism."""
    reports = [
        SourceReport(
            source="weibo",
            status="no_results",
            count=0,
            notice="visitor cookie flow failed (genvisitor2 unreachable?) — weibo returns nothing without visitor cookies",
        ),
    ]
    s = render_source_summary(reports)
    assert "NOTICE: weibo" in s
    assert "visitor" in s


@pytest.mark.asyncio
async def test_run_trending_gathers_trending_sources():
    """run_trending queries only supports_trending sources; sources arg optional."""
    from unittest.mock import AsyncMock

    import reach_mcp.pipeline as pl

    fake_rows = [
        Row(source="weibo", id="h1", title="热搜一", url="https://m.weibo.cn/search?q=x"),
    ]

    class _Stub(Source):
        name = "stub_trending"
        supports_trending = True

        async def fetch(self, query, days, limit):
            return []

        async def fetch_trending(self, limit):
            return fake_rows

    pl.SOURCES["stub_trending"] = _Stub()
    try:
        items, reports = await pl.run_trending(["stub_trending"], 5, AsyncMock())
        assert items and items[0].title == "热搜一"
        assert reports[0].status == "ok"
        assert reports[0].count == 1
        # None sources = all available supports_trending sources (includes stub)
        from reach_mcp.sources.base import SOURCES as _S

        assert "stub_trending" in [s.name for s in _S.values() if s.supports_trending]
    finally:
        del pl.SOURCES["stub_trending"]


@pytest.mark.asyncio
async def test_run_trending_skips_non_trending_sources():
    """A source without trending support is reported as skipped, not errored."""
    from unittest.mock import AsyncMock

    import reach_mcp.pipeline as pl

    class _NoTrend(Source):
        name = "stub_notrend"

        async def fetch(self, query, days, limit):
            return []

    pl.SOURCES["stub_notrend"] = _NoTrend()
    try:
        items, reports = await pl.run_trending(["stub_notrend"], 5, AsyncMock())
        assert items == []
        assert reports[0].status == "skipped"
    finally:
        del pl.SOURCES["stub_notrend"]


@pytest.mark.asyncio
async def test_run_trending_runs_gated_search_sources(monkeypatch):
    """A login-gated source (x) whose trending backend is keyless must still
    run in trending mode — available() gates search, not trending."""
    from unittest.mock import AsyncMock

    import reach_mcp.pipeline as pl

    class _Gated(Source):
        name = "stub_gated_trend"
        required_env = ("DEFINITELY_UNSET_VAR",)
        supports_trending = True

        async def fetch(self, query, days, limit):
            return []

        async def fetch_trending(self, limit):
            return [Row(source="x", id="t1", title="trend", url="https://x.com/q")]

    monkeypatch.delenv("DEFINITELY_UNSET_VAR", raising=False)
    pl.SOURCES["stub_gated_trend"] = _Gated()
    try:
        items, reports = await pl.run_trending(["stub_gated_trend"], 5, AsyncMock())
        assert not pl.SOURCES["stub_gated_trend"].available()  # search would gate
        assert items and items[0].title == "trend"  # trending still ran
        assert reports[0].status == "ok"
    finally:
        del pl.SOURCES["stub_gated_trend"]


def test_score_tolerates_naive_and_bad_dates():
    """Regression: naive date strings (no tz) crashed score() with TypeError
    'can't subtract offset-naive and offset-aware datetimes', 500ing search."""
    from reach_mcp.pipeline import score
    from reach_mcp.sources.base import Item

    def it(date):
        return Item(source="web", id="1", title="t", url="u", date=date, engagement={}, text="")

    # Must not raise; naive treated as UTC (recent date -> high decay-based score)
    out = score([it("2026-08-01"), it("2026-08-01T12:00:00"), it("2024-06-12T11:13:52Z")], 30)
    assert len(out) == 3
    # RFC-822 / ISO-z / garbage / None also safe
    score([it("Thu, 10 Sep 2026 14:13:09 +0000"), it("bogus"), it(None)], 30)


def test_score_naive_date_gets_recency_decay_not_zero():
    """A naive recent date should score as recent (not silently collapse to 0)."""
    from datetime import datetime as dt
    from datetime import timedelta as td
    from datetime import timezone as tz

    from reach_mcp.pipeline import score
    from reach_mcp.sources.base import Item

    # 3 days ago, naive (no tz), inside a 30-day window: decay = 1 - 3/30 = 0.9.
    # Single item → engagement z=0 → factor = 0.5 + 0.5*0 = 0.5. score = 0.5*0.9 = 0.45.
    recent_naive = dt.now(tz.utc).replace(tzinfo=None) - td(days=3)
    out = score(
        [
            Item(
                source="web",
                id="1",
                title="t",
                url="u",
                date=recent_naive.isoformat(),
                engagement={},
                text="",
            )
        ],
        30,
    )
    assert out[0].score == pytest.approx(0.45, abs=1e-3), out[0].score
