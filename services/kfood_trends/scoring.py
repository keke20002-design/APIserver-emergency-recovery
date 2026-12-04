from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone

from .config import SAME_GROUP_LOOKBACK_DAYS
from .schemas import EvidenceArticle, TrendCandidate


def normalize_name(value: str) -> str:
    value = unicodedata.normalize("NFKC", value or "").lower()
    return re.sub(r"[^0-9a-z가-힣ぁ-んァ-ヶ一-龥]", "", value)


def candidate_names(candidate: TrendCandidate) -> set[str]:
    return {n for value in [candidate.food_name, candidate.canonical_name, *candidate.aliases]
            if (n := normalize_name(value))}


def existing_names(row: dict) -> set[str]:
    aliases = row.get("aliases") if isinstance(row.get("aliases"), list) else []
    return {n for value in [row.get("title_ko", ""), row.get("canonical_name", ""), *aliases]
            if (n := normalize_name(str(value)))}


def duplicate_reason(candidate: TrendCandidate, existing: list[dict], now: datetime | None = None) -> str | None:
    now = now or datetime.now(timezone.utc)
    names, group = candidate_names(candidate), normalize_name(candidate.trend_group)
    for row in existing:
        created = _as_datetime(row.get("created_at"))
        if created is None:
            continue
        age = (now - created).days
        if age <= 180 and names & existing_names(row):
            return f"same_food:{row.get('id')}:{row.get('status')}"
        if group and group == normalize_name(str(row.get("trend_group") or "")) and age <= SAME_GROUP_LOOKBACK_DAYS:
            return f"same_group:{row.get('id')}:{row.get('status')}"
    return None


def score_candidate(candidate: TrendCandidate, evidence: list[EvidenceArticle],
                    existing: list[dict], now: datetime | None = None) -> tuple[int, dict[str, int]]:
    now = now or datetime.now(timezone.utc)
    dated = [row.published_at for row in evidence if row.published_at is not None]
    newest_age = min(((now - value.astimezone(timezone.utc)).days for value in dated), default=999)
    recency = 25 if newest_age <= 3 else 20 if newest_age <= 7 else 10 if newest_age <= 14 else 0
    independent = len({row.independent_key or row.publisher for row in evidence})
    sources = 25 if independent >= 4 else 20 if independent == 3 else 15 if independent == 2 else 0
    prior = _older_related(candidate, existing, now)
    freshness = 15 if prior is None else 10 if prior > 180 else 5
    breakdown = {
        "recency": recency,
        "independent_sources": sources,
        "popularity_evidence": max(0, min(25, candidate.popularity_evidence_score)),
        "freshness": freshness,
        "japan_relevance": max(0, min(10, candidate.japan_relevance_score)),
    }
    return sum(breakdown.values()), breakdown


def _older_related(candidate: TrendCandidate, existing: list[dict], now: datetime) -> int | None:
    names, group, ages = candidate_names(candidate), normalize_name(candidate.trend_group), []
    for row in existing:
        if not (names & existing_names(row)) and group != normalize_name(str(row.get("trend_group") or "")):
            continue
        created = _as_datetime(row.get("created_at"))
        if created is not None:
            ages.append((now - created).days)
    return min(ages) if ages else None


def _as_datetime(value) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
