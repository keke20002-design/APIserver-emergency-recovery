from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import re
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit

import httpx

from services.naver_api import search_news

from .config import (
    LOOKBACK_DAYS, MAX_NEWS_RESULTS, NEWS_PER_QUERY,
    RELEVANCE_QUERY_INDEXES, search_queries,
)
from .schemas import EvidenceArticle

logger = logging.getLogger(__name__)


def _normalize_url(value: str) -> str:
    parts = urlsplit(value.strip())
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", ""))


def _publisher(url: str) -> str:
    host = urlsplit(url).netloc.lower().removeprefix("www.")
    return host or "unknown"


def _parse_date(value: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _similar_title(left: str, right: str) -> bool:
    compact_left = "".join(left.lower().split())
    compact_right = "".join(right.lower().split())
    return SequenceMatcher(None, compact_left, compact_right).ratio() >= 0.88


_PROMO_TERMS = (
    "할인", "쿠폰", "이벤트", "프로모션", "특가", "증정", "무료배송",
    "맛집 추천", "맛집 탐방", "오픈 기념", "체험단", "협찬", "광고",
)


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(value or ""))).strip()


def _article_text(title: str, summary: str) -> str:
    return re.sub(r"[^0-9a-z가-힣]", "", f"{title} {summary}".lower())


def _same_press_release(title: str, summary: str, row: EvidenceArticle) -> bool:
    left, right = _article_text(title, summary), _article_text(row.title, row.summary)
    if not left or not right:
        return False
    return SequenceMatcher(None, left, right).ratio() >= 0.82


def _promo(title: str, summary: str) -> bool:
    text = f"{title} {summary}".lower()
    return any(term in text for term in _PROMO_TERMS)


async def collect_recent_news() -> tuple[list[EvidenceArticle], int]:
    queries = search_queries()
    async with httpx.AsyncClient(timeout=10.0) as client:
        results = await asyncio.gather(
            *(search_news(
                query,
                display=NEWS_PER_QUERY,
                sort="sim" if index in RELEVANCE_QUERY_INDEXES else "date",
                client=client,
            ) for index, query in enumerate(queries)),
            return_exceptions=True,
        )
    cutoff = datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)
    articles: list[EvidenceArticle] = []
    seen_urls: set[str] = set()
    excluded = {"old": 0, "missing_date": 0, "missing_fields": 0,
                "url_duplicate": 0, "similar_title": 0,
                "press_reprint": 0, "promotion": 0}
    for query, result in zip(queries, results):
        if isinstance(result, BaseException):
            logger.warning("K-food Naver search failed query=%s: %s", query, result)
            continue
        for item in result:
            published_at = _parse_date(item.get("pub_date", ""))
            if published_at is None:
                excluded["missing_date"] += 1
                continue
            if published_at.astimezone(timezone.utc) < cutoff:
                excluded["old"] += 1
                continue
            url = _normalize_url(item.get("link", ""))
            title = _clean(item.get("title", ""))
            summary = _clean(item.get("description", ""))
            if not url or not title or not summary:
                excluded["missing_fields"] += 1
                continue
            if _promo(title, summary):
                excluded["promotion"] += 1
                continue
            if url in seen_urls:
                excluded["url_duplicate"] += 1
                continue
            if any(_similar_title(title, row.title) for row in articles):
                excluded["similar_title"] += 1
                continue
            if any(_same_press_release(title, summary, row) for row in articles):
                excluded["press_reprint"] += 1
                continue
            seen_urls.add(url)
            independent_key = hashlib.sha256(_article_text(title, summary).encode()).hexdigest()[:32]
            articles.append(EvidenceArticle(
                title=title, url=url, publisher=_publisher(url),
                published_at=published_at, summary=summary,
                independent_key=independent_key,
            ))
            if len(articles) >= MAX_NEWS_RESULTS:
                break
        if len(articles) >= MAX_NEWS_RESULTS:
            break
    articles.sort(key=lambda row: row.published_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    logger.info(
        "K-food news collected articles=%d api_calls=%d excluded=%s",
        len(articles), len(queries), excluded,
    )
    return articles[:MAX_NEWS_RESULTS], len(queries)
