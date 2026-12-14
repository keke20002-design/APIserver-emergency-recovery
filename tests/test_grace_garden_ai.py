import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI, HTTPException

from services import grace_garden_ai as g
from utils.cache import cache


class GraceGardenAiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        cache.clear()
        app = FastAPI()
        app.include_router(g.router)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        self.auth = {"Authorization": "Bearer token"}

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_requires_token(self):
        res = await self.client.post("/grace/ai/prayer", json={"content": "x"})
        self.assertEqual(res.status_code, 401)

    async def test_invalid_token_rejected(self):
        with patch.object(g, "_get_certs", new=AsyncMock(return_value={})):
            res = await self.client.post(
                "/grace/ai/prayer", json={"content": "x"}, headers=self.auth
            )
        self.assertEqual(res.status_code, 401)

    async def test_reflection_uses_emotion_prompt(self):
        gen = AsyncMock(return_value="답장")
        with patch.object(g, "_verify_uid", new=AsyncMock(return_value="u1")), \
                patch.object(g, "generate_text", new=gen):
            res = await self.client.post(
                "/grace/ai/reflection",
                json={"content": "묵상", "type": "sermon", "emotion": "repentant"},
                headers=self.auth,
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"text": "답장"})
        system = gen.call_args.args[0]
        self.assertIn("설교", system)
        self.assertIn("회개", system)

    async def test_rejects_unknown_emotion_and_long_content(self):
        with patch.object(g, "_verify_uid", new=AsyncMock(return_value="u1")):
            bad = await self.client.post(
                "/grace/ai/prayer",
                json={"content": "x", "emotion": "angry"}, headers=self.auth)
            long = await self.client.post(
                "/grace/ai/prayer", json={"content": "x" * 4001}, headers=self.auth)
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(long.status_code, 422)

    async def test_daily_limit_and_rollback(self):
        with patch.object(g, "_verify_uid", new=AsyncMock(return_value="u1")), \
                patch.object(g, "_UID_DAILY_LIMIT", 2):
            # 실패한 호출은 횟수를 차감하지 않는다
            with patch.object(g, "generate_text", new=AsyncMock(
                    side_effect=HTTPException(status_code=502, detail="AI_FAILED"))):
                res = await self.client.post(
                    "/grace/ai/prayer", json={"content": "x"}, headers=self.auth)
                self.assertEqual(res.status_code, 502)
            with patch.object(g, "generate_text", new=AsyncMock(return_value="기도")):
                codes = [
                    (await self.client.post(
                        "/grace/ai/prayer", json={"content": "x"}, headers=self.auth
                    )).status_code
                    for _ in range(3)
                ]
        self.assertEqual(codes, [200, 200, 429])

    async def test_scripture_cache_does_not_consume(self):
        gen = AsyncMock(return_value="📖 말씀 풀이\n...")
        with patch.object(g, "_verify_uid", new=AsyncMock(return_value="u1")), \
                patch.object(g, "_UID_DAILY_LIMIT", 1), \
                patch.object(g, "generate_text", new=gen):
            first = await self.client.post(
                "/grace/ai/scripture", json={"reference": "로마서 8:28-31"},
                headers=self.auth)
            second = await self.client.post(
                "/grace/ai/scripture", json={"reference": "로마서  8:28-31"},
                headers=self.auth)
        self.assertEqual(first.json()["cached"], False)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["cached"], True)
        self.assertEqual(gen.await_count, 1)


if __name__ == "__main__":
    unittest.main()
