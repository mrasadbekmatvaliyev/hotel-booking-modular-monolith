"""P10 Bounded Async Processing tests (4 tests)."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import time
import unittest
import psycopg
import redis

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Notifications.contracts import Confirmation
from Notifications.internal import QueuedNotificationSender, SlowSender
from main import DEFAULT_DSN, DEFAULT_REDIS_URL, create_web_app


class BoundedAsyncNotificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dsn = os.environ.get("DATABASE_URL", DEFAULT_DSN)
        cls.redis_url = os.environ.get("REDIS_URL", DEFAULT_REDIS_URL)

    def setUp(self) -> None:
        with psycopg.connect(self.dsn) as conn:
            conn.execute("TRUNCATE TABLE reservations")
            conn.commit()
        redis.Redis.from_url(self.redis_url, decode_responses=True).flushdb()

    def test_20_async_booking_returns_fast_even_with_slow_sender(self) -> None:
        app = create_web_app(
            dsn=self.dsn,
            redis_url=self.redis_url,
            async_notifications=True,
            email_delay_seconds=0.5,
            queue_max_size=16,
        )
        client = app.test_client()
        t0 = time.perf_counter()
        resp = client.post(
            "/reservations",
            json={
                "roomId": "R7",
                "checkIn": "2026-12-05",
                "checkOut": "2026-12-06",
                "guestName": "FastHttpGuest",
            },
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(resp.status_code, 201)
        self.assertLess(elapsed_ms, 300.0)
        app.extensions["notification_sender"].shutdown(timeout=5.0)

    def test_21_bounded_queue_applies_backpressure_and_tracks_rejections(self) -> None:
        sender = QueuedNotificationSender(
            delegate=SlowSender(delay_seconds=0.25),
            max_queue_size=2,
            worker_count=1,
        )
        for i in range(8):
            sender.send_confirmation(Confirmation(f"RES-{i}", "R7", "2026-12-10", f"G-{i}"))

        stats = sender.stats()
        self.assertGreaterEqual(stats.rejected, 4)
        self.assertLessEqual(stats.queued, 2)
        self.assertEqual(stats.accepted + stats.rejected, 8)
        sender.shutdown(timeout=5.0)

    def test_22_stats_endpoint_exposes_notification_counters(self) -> None:
        app = create_web_app(
            dsn=self.dsn,
            redis_url=self.redis_url,
            async_notifications=True,
            email_delay_seconds=0.0,
            queue_max_size=8,
        )
        client = app.test_client()
        resp = client.post(
            "/reservations",
            json={
                "roomId": "R8",
                "checkIn": "2026-12-06",
                "checkOut": "2026-12-07",
                "guestName": "StatsGuest",
            },
        )
        self.assertEqual(resp.status_code, 201)
        app.extensions["notification_sender"].shutdown(timeout=5.0)

        stats = client.get("/stats").get_json()
        self.assertEqual(stats["notificationsAccepted"], 1)
        self.assertEqual(stats["notificationsRejected"], 0)
        self.assertEqual(stats["notificationsCompleted"], 1)
        self.assertEqual(stats["notificationsQueued"], 0)

    def test_23_graceful_shutdown_drains_all_accepted_notifications(self) -> None:
        sender = QueuedNotificationSender(
            delegate=SlowSender(delay_seconds=0.05),
            max_queue_size=10,
            worker_count=1,
        )
        for i in range(5):
            sender.send_confirmation(Confirmation(f"RES-{i}", "R7", "2026-12-08", f"Drain-{i}"))

        sender.shutdown(timeout=5.0)
        stats = sender.stats()
        self.assertEqual(stats.accepted, 5)
        self.assertEqual(stats.completed, 5)
        self.assertEqual(stats.queued, 0)


if __name__ == "__main__":
    unittest.main()
