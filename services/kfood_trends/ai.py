from __future__ import annotations

import asyncio
import json
import logging
from difflib import SequenceMatcher

from google.genai import types
from pydantic import TypeAdapter, ValidationError

from services.gemini_service import _MODEL_NAME, _make_client
from .schemas import EvidenceArticle, TrendCandidate, TrendDraft
from .config import MAX_CANDIDATES

logger = logging.getLogger(__name__)
_limit = asyncio.Semaphore(2)


async def _generate_json(prompt: str, schema: dict, retries: int = 2) -> tuple[dict | list, dict]:
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            async with _limit:
                client = _make_client()
                async with client.aio as ai:
                    async with asyncio.timeout(45):
                        response = await ai.models.generate_content(
                            model=_MODEL_NAME,
                            contents=prompt,
                            config=types.GenerateContentConfig(
                                response_mime_type="application/json",
                                response_json_schema=schema,
                                temperature=0.2,
                            ),
                        )
            usage = response.usage_metadata
            return json.loads(response.text), {
                "prompt_tokens": int(getattr(usage, "prompt_token_count", 0) or 0),
                "output_tokens": int(getattr(usage, "candidates_token_count", 0) or 0),
                "total_tokens": int(getattr(usage, "total_token_count", 0) or 0),
            }
        except (json.JSONDecodeError, ValidationError, TimeoutError, ValueError) as exc:
            last_error = exc
            logger.warning("K-food Gemini JSON attempt %d failed: %s", attempt + 1, exc)
    raise RuntimeError("Gemini returned invalid structured data") from last_error


async def select_candidates(
    articles: list[EvidenceArticle], existing: list[dict] | None = None,
) -> tuple[list[TrendCandidate], dict]:
    indexed = [{"index": i, **article.model_dump(mode="json")} for i, article in enumerate(articles)]
    existing = existing or []
    compact_existing = [
        {key: row.get(key) for key in (
            "title_ko", "canonical_name", "aliases", "trend_group",
            "category", "status", "created_at",
        )}
        for row in existing
    ]
    adapter = TypeAdapter(list[TrendCandidate])
    prompt = f"""Select 0-5 Korean food trend candidates from the supplied evidence.
Return only foods, desserts, drinks, or convenience-store products useful to
Japanese users of a Korean cooking app. Return [] when no candidate qualifies.

Strict selection rules:
- Every candidate needs at least two genuinely independent articles from
  different publishers. Syndicated copies of one press release count once.
- Prefer evidence published in the last 7 days.
- Merge aliases, abbreviations and spelling variants into one canonical_name.
- Put related variants in a stable trend_group and reuse an existing group id
  from EXISTING_TRENDS whenever possible.
- Do not select the same food, an alias, renamed variant, or same recent trend
  group as any Draft, Published, or Rejected item in EXISTING_TRENDS.
- Distinguish a real consumer trend from a single brand product launch. Exclude
  press releases, ads, discounts, coupons, restaurant promotion and pop-ups
  unless multiple independent reports demonstrate broader consumer interest.
- Exclude foods that are merely famous but have no current trend evidence.
- Base popularity_evidence_score (0-25) only on article-supported SNS spread,
  consumer interest, multiple companies joining, sell-outs or waiting lines.
- Base japan_relevance_score (0-10) on value to Japanese users.
- Never invent sales, rankings, SNS views, companies, or facts.
- category must be dessert, snack, food, drink, or seasonal.
- Use evidence_indexes for the supporting article indexes.

EXISTING_TRENDS={json.dumps(compact_existing, ensure_ascii=False)}
NEWS={json.dumps(indexed, ensure_ascii=False)}"""
    raw, usage = await _generate_json(prompt, adapter.json_schema())
    candidates = adapter.validate_python(raw)
    valid = []
    for candidate in candidates:
        indexes = list(dict.fromkeys(candidate.evidence_indexes))
        evidence = [articles[i] for i in indexes if 0 <= i < len(articles)]
        publishers = {row.publisher for row in evidence}
        independent = {row.independent_key or row.publisher for row in evidence}
        if (candidate.suitable_for_japan and len(evidence) == len(indexes)
                and len(evidence) >= 2 and len(publishers) >= 2 and len(independent) >= 2
                and all(row.published_at is not None for row in evidence)):
            candidate.evidence_indexes = indexes
            valid.append(candidate)
    return valid[:MAX_CANDIDATES], usage


async def generate_draft(candidate: TrendCandidate, evidence: list[EvidenceArticle]) -> tuple[TrendDraft, dict]:
    prompt = f"""You are a Japanese food-app editor introducing Korean food trends.
Create a concise, natural Japanese draft for an app card and detail screen.
Lead with taste, texture, ingredients, and what makes the food enjoyable.
Do not write a news article or copy article wording, headlines, or publisher
expressions. Use only evidence-supported facts; never invent sales numbers,
rankings, companies, or claims.

Strict rules:
- description_ja: at most 2 short Japanese sentences, ideally 35-55 characters.
- trend_reason_ja: at most 3 short Japanese sentences explaining current Korean
  interest; avoid repeated wording.
- Keep sentences short and mobile-friendly. No markdown or article prose.
- Create ingredients_ja and steps_ja only when cooking is verified by evidence;
  otherwise set both fields to null.
- Never invent cooking times or difficulty; use null when unverified.
- source_urls must contain only URLs present in supplied evidence.
- title_ja must be natural for Japanese users. Include the Korean name or
  abbreviation in parentheses only when it helps recognition.
- description_ja explains what the food is through taste, texture and defining
  features in 1-2 short sentences (ideally 35-55 Japanese characters).
- trend_reason_ja uses verifiable current-interest evidence in 2-3 sentences
  (ideally 80-140 Japanese characters) and must not repeat description_ja.
- This app currently does not use recipe fields for trend content: always set
  ingredients_ja, steps_ja, cooking_time_minutes and difficulty to null.

CANDIDATE={candidate.model_dump_json()}
EVIDENCE={json.dumps([row.model_dump(mode='json') for row in evidence], ensure_ascii=False)}"""
    raw, usage = await _generate_json(prompt, TrendDraft.model_json_schema())
    draft = TrendDraft.model_validate(raw)
    allowed_urls = {row.url for row in evidence}
    if not set(draft.source_urls).issubset(allowed_urls):
        raise ValueError("Gemini returned source URLs outside supplied evidence")
    left = "".join(draft.description_ja.split())
    right = "".join(draft.trend_reason_ja.split())
    if left and right and SequenceMatcher(None, left, right).ratio() >= 0.72:
        raise ValueError("description_ja and trend_reason_ja are too repetitive")
    # Trend detail currently does not consume recipe fields. Enforce null on
    # the server even if the model tried to fill them.
    draft = draft.model_copy(update={
        "ingredients_ja": None,
        "steps_ja": None,
        "cooking_time_minutes": None,
        "difficulty": None,
    })
    return draft, usage
