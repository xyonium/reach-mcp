"""Podcast search via the Apple Podcasts index + public RSS (keyless).

Why: the Xiaoyuzhou app API needs an App token that current web/creator logins
do not issue. This source searches Apple's podcast index (which covers many
Chinese shows), then reads each show's public RSS feed for episodes. Episode
audio URLs are kept so ``fetch_content`` can transcribe them with the existing
Whisper path — no account, token, or CAPTCHA is involved.
"""

from __future__ import annotations

import calendar
import html
import logging
import re
import time
from collections import OrderedDict
from datetime import datetime, timezone

import feedparser

from reach_mcp.sources.base import Row, Source, get_client, register_source, snip

log = logging.getLogger(__name__)

_ITUNES = "https://itunes.apple.com/search"
_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
_FEED_TTL_SECONDS = 10 * 60
_FEED_CACHE_MAX = 4
_FEED_CACHE: OrderedDict[str, tuple[float, str]] = OrderedDict()
_CJK = re.compile(r"[\u4e00-\u9fff]")


def _country(query: str) -> str:
    return "cn" if _CJK.search(query) else "us"


def _clean_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _duration_min(value: object) -> int:
    if value is None:
        return 0
    parts = str(value).strip().split(":")
    try:
        nums = [int(part) for part in parts]
    except (TypeError, ValueError):
        return 0
    if len(nums) == 3:
        seconds = nums[0] * 3600 + nums[1] * 60 + nums[2]
    elif len(nums) == 2:
        seconds = nums[0] * 60 + nums[1]
    elif len(nums) == 1:
        seconds = nums[0]
    else:
        return 0
    return seconds // 60


def _entry_date(entry: dict) -> str | None:
    for key in ("published_parsed", "updated_parsed"):
        parsed = entry.get(key)
        if parsed:
            try:
                return datetime.fromtimestamp(
                    calendar.timegm(parsed), tz=timezone.utc
                ).isoformat()
            except (TypeError, ValueError, OverflowError):
                pass
    for key in ("published", "updated"):
        raw = entry.get(key)
        if not raw:
            continue
        try:
            return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).astimezone(
                timezone.utc
            ).isoformat()
        except ValueError:
            return str(raw)
    return None


def _within_days(date_iso: str | None, days: int) -> bool:
    if not date_iso:
        return True
    try:
        parsed = datetime.fromisoformat(date_iso)
    except ValueError:
        return True
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    age = datetime.now(timezone.utc) - parsed
    return age.total_seconds() <= days * 86400


def _audio_url(entry: dict) -> str:
    for enc in entry.get("enclosures") or []:
        href = enc.get("href") or enc.get("url")
        if href and (not enc.get("type") or str(enc.get("type")).startswith("audio")):
            return str(href)
    for link in entry.get("links") or []:
        if link.get("rel") == "enclosure" and link.get("href"):
            return str(link["href"])
    return ""


def _rows_from_feed(
    xml: str, podcast_name: str, podcast_id: str, days: int, limit: int
) -> list[Row]:
    feed = feedparser.parse(xml)
    rows: list[Row] = []
    for entry in feed.entries:
        title = (entry.get("title") or "").strip()
        if not title:
            continue
        date = _entry_date(entry)
        if not _within_days(date, days):
            continue
        audio = _audio_url(entry)
        url = entry.get("link") or audio
        rows.append(
            Row(
                source="podcast",
                id=f"{podcast_id}:{entry.get('id') or entry.get('guid') or url or title}",
                title=title,
                url=url,
                author=podcast_name,
                date=date,
                engagement={},
                text=snip(_clean_html(entry.get("summary") or entry.get("description") or "")),
                audio_url=audio,
                duration_min=_duration_min(entry.get("itunes_duration")),
            )
        )
        if len(rows) >= limit:
            break
    return rows


async def _get_feed(client, url: str) -> str:
    now = time.monotonic()
    cached = _FEED_CACHE.get(url)
    if cached and now - cached[0] < _FEED_TTL_SECONDS:
        _FEED_CACHE.move_to_end(url)
        return cached[1]
    xml = await client.get_text(
        url,
        headers={
            "User-Agent": _UA,
            "Accept": "application/rss+xml, application/xml, text/xml, */*",
        },
        timeout=30,
        follow_redirects=True,
    )
    _FEED_CACHE[url] = (now, xml)
    _FEED_CACHE.move_to_end(url)
    while len(_FEED_CACHE) > _FEED_CACHE_MAX:
        _FEED_CACHE.popitem(last=False)
    return xml


@register_source
class Podcast(Source):
    name = "podcast"
    description = (
        "Podcast search via the Apple Podcasts index + public RSS (keyless). "
        "Episodes include audio_url for Whisper transcription. Replaces the "
        "login-gated xiaoyuzhou source for the podcast category."
    )
    host = "itunes.apple.com"
    needs_auth = False
    required_env = ()

    async def fetch(self, query: str, days: int, limit: int) -> list[Row]:
        client = get_client()
        self.last_notice = None
        n_pods = 2 if limit >= 4 else 1
        per_pod = max(1, (limit + n_pods - 1) // n_pods)
        try:
            data = await client.get_json(
                _ITUNES,
                params={
                    "media": "podcast",
                    "term": query,
                    "limit": str(max(5, n_pods * 3)),
                    "country": _country(query),
                },
                timeout=20,
            )
        except Exception as exc:  # noqa: BLE001
            self.last_notice = f"iTunes podcast search failed ({type(exc).__name__})"
            log.warning("podcast: iTunes search failed: %s", exc)
            return []

        results = data.get("results") if isinstance(data, dict) else []
        pods = [
            item
            for item in (results or [])
            if isinstance(item, dict) and item.get("feedUrl")
        ][:n_pods]
        rows: list[Row] = []
        feed_attempts = 0
        feed_ok = 0
        for pod in pods:
            feed_url = str(pod.get("feedUrl") or "")
            name = str(pod.get("collectionName") or pod.get("artistName") or "podcast")
            pod_id = str(pod.get("collectionId") or feed_url)
            feed_attempts += 1
            try:
                xml = await _get_feed(client, feed_url)
            except Exception as exc:  # noqa: BLE001
                log.debug("podcast: feed failed %s: %s", feed_url, exc)
                continue
            feed_ok += 1
            rows.extend(_rows_from_feed(xml, name, pod_id, days, per_pod))
            if len(rows) >= limit:
                break

        if not rows and feed_attempts and not feed_ok:
            self.last_notice = "podcast feeds unavailable (all RSS fetches failed)"
        return rows[:limit]
