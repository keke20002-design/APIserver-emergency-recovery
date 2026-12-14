import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI

from services import grace_garden_qt as q
from utils.cache import cache


class GraceGardenQtTests(unittest.TestCase):
    def test_format_reference_same_chapter(self):
        self.assertEqual(q.format_reference("이사야(Isaiah)", "51:9 - 51:16"), "이사야 51:9-16")

    def test_format_reference_cross_chapter(self):
        self.assertEqual(
            q.format_reference("이사야(Isaiah)", "51:17 - 52:12"), "이사야 51:17-52:12")

    def test_format_reference_book_with_number(self):
        self.assertEqual(
            q.format_reference("고린도전서(1 Corinthians)", "13:1 - 13:13"), "고린도전서 13:1-13")


class GraceGardenQtRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        cache.clear()
        app = FastAPI()
        app.include_router(q.router)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test")

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_today_is_cached(self):
        passage = {"date": "2026-12-14", "reference": "이사야 51:9-16",
                   "title": "위로하는 자", "source": "s", "sourceUrl": "u"}
        fetch = AsyncMock(return_value=passage)
        with patch.object(q, "fetch_passage", new=fetch):
            r1 = await self.client.get("/grace/qt/today?date=2026-12-14")
            r2 = await self.client.get("/grace/qt/today?date=2026-12-14")
        self.assertEqual(r1.json(), passage)
        self.assertEqual(r2.json(), passage)
        self.assertEqual(fetch.await_count, 1)

    async def test_source_error_returns_502(self):
        with patch.object(q, "fetch_passage", new=AsyncMock(side_effect=RuntimeError("down"))):
            res = await self.client.get("/grace/qt/today")
        self.assertEqual(res.status_code, 502)

    async def test_missing_passage_returns_404(self):
        with patch.object(q, "fetch_passage", new=AsyncMock(return_value=None)):
            res = await self.client.get("/grace/qt/today?date=2026-12-20")
        self.assertEqual(res.status_code, 404)

    async def test_bad_date_rejected(self):
        res = await self.client.get("/grace/qt/today?date=20261214")
        self.assertEqual(res.status_code, 422)


if __name__ == "__main__":
    unittest.main()
