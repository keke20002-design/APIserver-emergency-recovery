from datetime import datetime, timedelta, timezone

import pytest
import httpx
from fastapi import FastAPI
from pydantic import ValidationError

from services.kfood_trends import ai, collector, pipeline, repository
from services.kfood_trends.router import admin_router, public_router
from services.kfood_trends.schemas import EvidenceArticle, TrendCandidate, TrendDraft, TrendUpdate
from services.kfood_trends.admin_page import HTML
from services.kfood_trends.scoring import duplicate_reason, score_candidate


def _candidate(name="새 디저트", **changes):
    values = dict(
        food_name=name, canonical_name=name, aliases=[], trend_group="new-dessert",
        category="dessert", trend_reason_ko="서로 다른 기사에서 소비자 관심이 확인됨",
        evidence_indexes=[0, 1], popularity_evidence_score=20,
        japan_relevance_score=8, suitable_for_japan=True,
    )
    values.update(changes)
    return TrendCandidate(**values)


def _articles(count=2):
    return [EvidenceArticle(
        title=f"화제 디저트 {i}", url=f"https://news{i}.example/a",
        publisher=f"news{i}.example", published_at=datetime.now(timezone.utc),
        summary=f"독립 취재 내용 {i}", independent_key=f"independent-{i}",
    ) for i in range(count)]


@pytest.mark.asyncio
async def test_collector_filters_old_and_deduplicates_similar_titles(monkeypatch):
    recent = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S %z")
    old = "Mon, 01 Jan 2024 00:00:00 +0000"

    async def fake_search(query, display, sort, client=None):
        return [
            {"title": "두바이 초콜릿 디저트 인기", "description": "SNS에서 화제가 된 디저트", "pub_date": recent, "link": "https://news.example/a?tracking=1"},
            {"title": "두바이 초콜릿 디저트 인기!", "description": "비슷한 기사", "pub_date": recent, "link": "https://other.example/b"},
            {"title": "오래된 음식 기사", "description": "오래된 요약", "pub_date": old, "link": "https://news.example/old"},
        ]

    monkeypatch.setattr(collector, "search_news", fake_search)
    monkeypatch.setattr(collector, "search_queries", lambda: ("q1", "q2"))
    articles, calls = await collector.collect_recent_news()
    assert calls == 2
    assert len(articles) == 1
    assert articles[0].url == "https://news.example/a"


def test_draft_allows_missing_recipe_but_rejects_half_recipe():
    base = dict(
        title_ko="두바이 초콜릿", title_ja="ドバイチョコレート", category="디저트",
        description_ja="韓国で話題のデザートです。", trend_reason_ja="複数の記事で紹介されました。",
        source_urls=["https://news.example/a"], cooking_time_minutes=None, difficulty=None,
    )
    assert TrendDraft(**base, ingredients_ja=None, steps_ja=None).steps_ja is None
    with pytest.raises(ValidationError):
        TrendDraft(**base, ingredients_ja=["チョコレート"], steps_ja=None)

    with pytest.raises(ValidationError):
        TrendUpdate(ingredients_ja=["チョコレート"])


def test_admin_reject_does_not_save_draft_first():
    assert "if(a==='publish')await save(x)" in HTML
    assert "if(a==='reject'){const reason=prompt" in HTML
    assert "try{await save(x);await api('/admin/kfood-trends/'+x+'/'+a" not in HTML


@pytest.mark.asyncio
async def test_pipeline_creates_draft_and_skips_recent_duplicate(monkeypatch):
    articles = _articles()
    candidates = [
        _candidate("새 음식"),
        _candidate("기존 음식", canonical_name="기존 음식", trend_group="old-food"),
    ]
    draft = TrendDraft(
        title_ko="새 음식", title_ja="新しい料理", category="간식", description_ja="紹介",
        trend_reason_ja="記事で話題", ingredients_ja=None, steps_ja=None,
        cooking_time_minutes=None, difficulty=None, source_urls=["https://news.example/a"],
    )
    saved = []
    monkeypatch.setattr(pipeline, "collect_recent_news", lambda: _async((articles, 2)))
    monkeypatch.setattr(pipeline, "select_candidates", lambda *_: _async((candidates, _usage())))
    monkeypatch.setattr(pipeline, "generate_draft", lambda *_: _async((draft, _usage())))
    monkeypatch.setattr(repository, "has_recent_running_job", lambda: _async(False))
    monkeypatch.setattr(repository, "start_run", lambda _: _async("run-1"))
    monkeypatch.setattr(repository, "finish_run", lambda *args, **kwargs: _async(None))
    monkeypatch.setattr(repository, "recently_exists", lambda title, days: _async(False))
    monkeypatch.setattr(repository, "recent_metadata", lambda days: _async([{
        "id": "old", "title_ko": "기존 음식", "canonical_name": "기존 음식",
        "aliases": [], "trend_group": "old-food", "status": "published",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }]))
    monkeypatch.setattr(repository, "insert_draft", lambda row: _async(saved.append(row) or row))

    result = await pipeline.run_weekly_collection("manual")
    assert result["drafts_created"] == 1
    assert result["duplicates"] == 1
    assert result["gemini_requests"] == 2
    assert saved[0]["status"] if "status" in saved[0] else True


@pytest.mark.parametrize("status", ["draft", "published", "rejected"])
def test_alias_and_status_duplicates_are_blocked(status):
    now = datetime.now(timezone.utc)
    existing = [{
        "id": "1", "title_ko": "두쫀쿠", "canonical_name": "두바이 쫀득 쿠키",
        "aliases": ["두쫀쿠"], "trend_group": "dubai-chocolate-wave",
        "status": status, "created_at": now.isoformat(),
    }]
    candidate = _candidate("두바이 쫀득 쿠키", aliases=["두쫀쿠"],
                           trend_group="dubai-chocolate-wave")
    assert duplicate_reason(candidate, existing, now).startswith("same_food")


def test_same_group_blocks_recent_variant_but_not_old_distinct_food():
    now = datetime.now(timezone.utc)
    candidate = _candidate("두바이 초콜릿", trend_group="dubai-chocolate-wave")
    recent = [{"id": "1", "title_ko": "두바이 쫀득 쿠키", "canonical_name": "두바이 쫀득 쿠키",
               "aliases": [], "trend_group": "dubai-chocolate-wave", "status": "draft",
               "created_at": (now - timedelta(days=30)).isoformat()}]
    assert duplicate_reason(candidate, recent, now).startswith("same_group")
    recent[0]["created_at"] = (now - timedelta(days=61)).isoformat()
    assert duplicate_reason(candidate, recent, now) is None


def test_server_score_requires_two_independent_sources():
    candidate = _candidate()
    total, breakdown = score_candidate(candidate, _articles(1), [])
    assert breakdown["independent_sources"] == 0
    total, breakdown = score_candidate(candidate, _articles(2), [])
    assert total >= 70
    assert breakdown["independent_sources"] == 15


@pytest.mark.asyncio
async def test_candidate_selection_rejects_one_source_and_limits_five(monkeypatch):
    articles = _articles()
    one_source = _candidate().model_dump()
    one_source["evidence_indexes"] = [0]

    async def fake_one(*_):
        return [one_source], _usage()

    monkeypatch.setattr(ai, "_generate_json", fake_one)
    selected, _ = await ai.select_candidates(articles, [])
    assert selected == []

    many = []
    for i in range(6):
        row = _candidate(f"신규 디저트 {i}", trend_group=f"group-{i}").model_dump()
        many.append(row)

    async def fake_many(*_):
        return many, _usage()

    monkeypatch.setattr(ai, "_generate_json", fake_many)
    selected, _ = await ai.select_candidates(articles, [])
    assert len(selected) == 5


@pytest.mark.asyncio
async def test_draft_rejects_repeated_copy_and_nulls_unused_recipe_fields(monkeypatch):
    evidence = _articles()
    base = {
        "title_ko": "새 디저트", "title_ja": "新デザート", "category": "dessert",
        "description_ja": "もちもち食感の甘い韓国デザートです。",
        "trend_reason_ja": "複数の韓国メディアで消費者の関心が紹介されています。",
        "ingredients_ja": ["材料"], "steps_ja": ["作る"],
        "cooking_time_minutes": 10, "difficulty": "easy",
        "source_urls": [evidence[0].url],
    }

    async def fake_ok(*_):
        return base, _usage()

    monkeypatch.setattr(ai, "_generate_json", fake_ok)
    draft, _ = await ai.generate_draft(_candidate(), evidence)
    assert draft.ingredients_ja is None and draft.steps_ja is None
    assert draft.cooking_time_minutes is None and draft.difficulty is None

    repeated = {**base, "trend_reason_ja": base["description_ja"]}

    async def fake_repeated(*_):
        return repeated, _usage()

    monkeypatch.setattr(ai, "_generate_json", fake_repeated)
    with pytest.raises(ValueError, match="too repetitive"):
        await ai.generate_draft(_candidate(), evidence)


@pytest.mark.asyncio
async def test_collector_excludes_press_reprints_promotions_and_missing_dates(monkeypatch):
    recent = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S %z")

    async def fake_search(query, display, sort, client=None):
        if query == "q1":
            return [
                {"title": "새 디저트 전국 화제", "description": "소비자 사이에서 새 디저트가 빠르게 확산되고 있다", "pub_date": recent, "link": "https://one.example/a"},
                {"title": "신제품 할인 이벤트", "description": "쿠폰 증정 프로모션", "pub_date": recent, "link": "https://promo.example/a"},
            ]
        return [
            {"title": "새 디저트 전국서 화제", "description": "소비자 사이에서 새 디저트가 빠르게 확산되고 있다", "pub_date": recent, "link": "https://two.example/b"},
            {"title": "날짜 없는 기사", "description": "내용은 있지만 날짜가 없다", "pub_date": "", "link": "https://three.example/c"},
        ]

    monkeypatch.setattr(collector, "search_news", fake_search)
    monkeypatch.setattr(collector, "search_queries", lambda: ("q1", "q2"))
    articles, calls = await collector.collect_recent_news()
    assert calls == 2
    assert len(articles) == 1


@pytest.mark.asyncio
async def test_pipeline_skips_when_job_is_running(monkeypatch):
    monkeypatch.setattr(repository, "has_recent_running_job", lambda: _async(True))
    result = await pipeline.run_weekly_collection()
    assert result == {"status": "skipped", "reason": "collection_already_running"}


@pytest.mark.asyncio
async def test_public_routes_delegate_to_published_only_queries(monkeypatch):
    captured = {}
    async def fake_list(start, limit=50):
        captured["start"] = start
        return [{"id": "published"}]
    monkeypatch.setattr(repository, "public_list", fake_list)
    app = FastAPI()
    app.include_router(public_router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/kfood-trends?period=monthly")
    assert response.status_code == 200
    assert response.json()["data"] == [{"id": "published"}]
    assert captured["start"] is not None


@pytest.mark.asyncio
async def test_admin_api_requires_configured_credentials(monkeypatch):
    monkeypatch.setenv("BLOG_ADMIN_ID", "admin")
    monkeypatch.setenv("BLOG_ADMIN_PW", "secret")
    monkeypatch.setattr(repository, "admin_list", lambda status: _async([]))
    app = FastAPI()
    app.include_router(admin_router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        denied = await client.get("/admin/kfood-trends/items")
        allowed = await client.get("/admin/kfood-trends/items?admin_id=admin&admin_pw=secret")
    assert denied.status_code == 401
    assert allowed.status_code == 200


def _usage():
    return {"prompt_tokens": 10, "output_tokens": 5, "total_tokens": 15}


async def _async(value):
    return value
