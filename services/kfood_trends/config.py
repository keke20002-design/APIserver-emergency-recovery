from __future__ import annotations

import os

DEFAULT_QUERIES = (
    "요즘 한국 유행 디저트",
    "SNS 화제 디저트",
    "한국 인기 베이커리 신메뉴",
    "요즘 유행 간식",
    "한국 편의점 인기 간식",
    "SNS 화제 인기 과자",
    "요즘 한국 유행 음식",
    "SNS 화제 먹거리",
    "한국 인기 카페 음료",
    "SNS 화제 음료",
    "제철 인기 간식",
    "계절 한정 디저트",
)


def search_queries() -> tuple[str, ...]:
    raw = os.getenv("KFOOD_TREND_SEARCH_QUERIES", "")
    values = tuple(value.strip() for value in raw.split("|") if value.strip())
    return values or DEFAULT_QUERIES


LOOKBACK_DAYS = 14
RECENT_PRIORITY_DAYS = 7
MAX_CANDIDATES = 5
NEWS_PER_QUERY = 20
MAX_NEWS_RESULTS = 240
EXISTING_LOOKBACK_DAYS = 180
HISTORY_LOOKBACK_DAYS = 730
SAME_GROUP_LOOKBACK_DAYS = 60
DRAFT_SCORE_THRESHOLD = 70
REVIEW_SCORE_THRESHOLD = 50
RELEVANCE_QUERY_INDEXES = frozenset({1, 5, 7, 9})
