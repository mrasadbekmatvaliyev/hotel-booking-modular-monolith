"""P08 Cache & Scale tests (2 tests) verifying Redis cache-aside and version invalidation."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest
import psycopg
import redis

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from main import DEFAULT_DSN, DEFAULT_REDIS_URL, create_web_app


class AvailabilityCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dsn = os.environ.get("DATABASE_URL", DEFAULT_DSN)
        cls.redis_url = os.environ.get("REDIS_URL", DEFAULT_REDIS_URL)

    def setUp(self) -> None:
        with psycopg.connect(self.dsn) as conn:
            conn.execute("TRUNCATE TABLE reservations")
            conn.commit()
        r = redis.Redis.from_url(self.redis_url, decode_responses=True)
        r.flushdb()
        self.app = create_web_app(dsn=self.dsn, redis_url=self.redis_url)
        self.client = self.app.test_client()

    def test_16_cache_version_increments_and_invalidates_on_book_and_cancel(self) -> None:
        url = "/rooms/available?checkIn=2026-12-25&checkOut=2026-12-26"
        first = self.client.get(url)
        self.assertEqual(first.status_code, 200)
        self.assertEqual([r["roomId"] for r in first.get_json()["items"]], ["R7", "R8"])
        self.assertEqual(self.client.get("/stats").get_json()["cacheVersion"], 1)

        booked = self.client.post(
            "/reservations",
            json={
                "roomId": "R7",
                "checkIn": "2026-12-25",
                "checkOut": "2026-12-26",
                "guestName": "Ada",
            },
        )
        self.assertEqual(booked.status_code, 201)
        res_id = booked.get_json()["reservationId"]
        self.assertEqual(self.client.get("/stats").get_json()["cacheVersion"], 2)

        after_book = self.client.get(url)
        self.assertEqual([r["roomId"] for r in after_book.get_json()["items"]], ["R8"])

        cancelled = self.client.delete(f"/reservations/{res_id}")
        self.assertEqual(cancelled.status_code, 204)
        self.assertEqual(self.client.get("/stats").get_json()["cacheVersion"], 3)

        after_cancel = self.client.get(url)
        self.assertEqual([r["roomId"] for r in after_cancel.get_json()["items"]], ["R7", "R8"])

    def test_17_repeated_searches_hit_cache_without_extra_db_queries(self) -> None:
        url = "/rooms/available?checkIn=2026-12-26&checkOut=2026-12-27"
        self.assertEqual(self.client.get(url).status_code, 200)
        after_first = self.client.get("/stats").get_json()
        self.assertEqual(after_first["cacheMisses"], 1)
        self.assertEqual(after_first["dbQueries"], 2)

        for _ in range(10):
            self.assertEqual(self.client.get(url).status_code, 200)

        after_hits = self.client.get("/stats").get_json()
        self.assertEqual(after_hits["cacheHits"], 10)
        self.assertEqual(after_hits["dbQueries"], 2)


if __name__ == "__main__":
    unittest.main()
