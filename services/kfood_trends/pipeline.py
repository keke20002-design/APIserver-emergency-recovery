from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from . import repository
from .ai import generate_draft, select_candidates
from .collector import collect_recent_news
from .config import (
    DRAFT_SCORE_THRESHOLD, EXISTING_LOOKBACK_DAYS, HISTORY_LOOKBACK_DAYS,
    MAX_CANDIDATES, REVIEW_SCORE_THRESHOLD,
)
from .scoring import duplicate_reason, score_candidate

logger = logging.getLogger(__name__)
_process_lock = asyncio.Lock()


async def run_weekly_collection(trigger: str = "scheduler") -> dict:
    if _process_lock.locked() or await repository.has_recent_running_job():
        return {"status": "skipped", "reason": "collection_already_running"}
    async with _process_lock:
        try:
            run_id = await repository.start_run(trigger)
        except repository.CollectionAlreadyRunning:
            return {"status": "skipped", "reason": "collection_already_running"}
        metrics = {"naver_requests": 0, "articles": 0, "candidates": 0,
                   "gemini_requests": 0, "drafts_created": 0, "duplicates": 0,
                   "review_candidates": 0, "low_score_excluded": 0,
                   "draft_failures": 0, "gemini_prompt_tokens": 0,
                   "gemini_output_tokens": 0, "gemini_total_tokens": 0}
        try:
            articles, request_count = await collect_recent_news()
            metrics.update(naver_requests=request_count, articles=len(articles))
            if not articles:
                await repository.finish_run(run_id, "success", metrics)
                return {"status": "success", "run_id": run_id, **metrics}
            existing = await repository.recent_metadata(EXISTING_LOOKBACK_DAYS)
            history = await repository.recent_metadata(HISTORY_LOOKBACK_DAYS)
            candidates, usage = await select_candidates(articles, existing)
            metrics["gemini_requests"] += 1
            _add_usage(metrics, usage)
            metrics["candidates"] = len(candidates)
            scored = []
            for candidate in candidates:
                # Keep the original normalized-title/SHA-256 database guard active,
                # then apply the richer alias/group comparison below.
                if await repository.recently_exists(candidate.food_name, EXISTING_LOOKBACK_DAYS):
                    metrics["duplicates"] += 1
                    logger.info("K-food candidate duplicate name=%s reason=food_key", candidate.food_name)
                    continue
                reason = duplicate_reason(candidate, existing)
                if reason:
                    metrics["duplicates"] += 1
                    logger.info("K-food candidate duplicate name=%s reason=%s", candidate.food_name, reason)
                    continue
                evidence = [articles[index] for index in candidate.evidence_indexes]
                total, breakdown = score_candidate(candidate, evidence, history)
                if breakdown["independent_sources"] == 0:
                    metrics["low_score_excluded"] += 1
                    logger.info("K-food candidate excluded name=%s reason=independent_sources_lt_2",
                                candidate.food_name)
                    continue
                if total < REVIEW_SCORE_THRESHOLD:
                    metrics["low_score_excluded"] += 1
                    logger.info("K-food candidate excluded name=%s score=%d breakdown=%s",
                                candidate.food_name, total, breakdown)
                    continue
                if total < DRAFT_SCORE_THRESHOLD:
                    metrics["review_candidates"] += 1
                    logger.info("K-food review-only candidate name=%s score=%d breakdown=%s",
                                candidate.food_name, total, breakdown)
                    continue
                scored.append((total, breakdown, candidate, evidence))

            scored.sort(key=lambda row: row[0], reverse=True)
            for total, breakdown, candidate, evidence in scored[:MAX_CANDIDATES]:
                try:
                    draft, usage = await generate_draft(candidate, evidence)
                    metrics["gemini_requests"] += 1
                    _add_usage(metrics, usage)
                    payload = draft.model_dump(mode="json")
                    payload.update({
                        "evidence": [row.model_dump(mode="json") for row in evidence],
                        "mention_count": len(evidence),
                        "source_count": len({row.publisher for row in evidence}),
                        "canonical_name": candidate.canonical_name,
                        "aliases": candidate.aliases,
                        "trend_group": candidate.trend_group,
                        "trend_score": total,
                        "score_breakdown": breakdown,
                        "independent_source_count": len({row.independent_key or row.publisher for row in evidence}),
                        "latest_evidence_at": max(row.published_at for row in evidence).isoformat(),
                        "duplicate_result": "unique",
                        "collected_at": datetime.now(timezone.utc).isoformat(),
                    })
                    await repository.insert_draft(payload)
                    metrics["drafts_created"] += 1
                except Exception:
                    metrics["draft_failures"] += 1
                    logger.exception("K-food draft failed candidate=%s", candidate.food_name)
            await repository.finish_run(run_id, "success", metrics)
            logger.info("K-food weekly collection complete run=%s metrics=%s", run_id, metrics)
            return {"status": "success", "run_id": run_id, **metrics}
        except Exception as exc:
            await repository.finish_run(run_id, "failed", metrics, str(exc)[:2000])
            logger.exception("K-food weekly collection failed run=%s", run_id)
            raise


def _add_usage(metrics: dict, usage: dict) -> None:
    metrics["gemini_prompt_tokens"] += usage.get("prompt_tokens", 0)
    metrics["gemini_output_tokens"] += usage.get("output_tokens", 0)
    metrics["gemini_total_tokens"] += usage.get("total_tokens", 0)
