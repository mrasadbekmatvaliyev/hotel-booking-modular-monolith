"""P09 Concurrency & DB exclusion constraint tests (2 tests)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import threading
import unittest
import psycopg
import redis

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Reservations.contracts import BookingConflictError, Reservation, ReservationStatus
from Reservations.internal import PostgresReservationStore
from main import DEFAULT_DSN, DEFAULT_REDIS_URL, create_web_app


class BookingConcurrencyTests(unittest.TestCase):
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

    def test_18_concurrent_bookings_across_two_instances_return_201_and_409(self) -> None:
        app_a = create_web_app(dsn=self.dsn, redis_url=self.redis_url)
        app_b = create_web_app(dsn=self.dsn, redis_url=self.redis_url)
        barrier = threading.Barrier(2)

        def send(app, guest: str) -> int:
            client = app.test_client()
            barrier.wait()
            resp = client.post(
                "/reservations",
                json={
                    "roomId": "R7",
                    "checkIn": "2026-12-31",
                    "checkOut": "2027-01-01",
                    "guestName": guest,
                    "guestCount": 1,
                },
            )
            return resp.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(lambda args: send(*args), [(app_a, "Guest-A"), (app_b, "Guest-B")]))

        self.assertEqual(sorted(statuses), [201, 409])
        with psycopg.connect(self.dsn) as conn:
            count = conn.execute(
                "SELECT count(*) FROM reservations WHERE room_id = 'R7' AND status = 'Confirmed'"
            ).fetchone()[0]
        self.assertEqual(count, 1)

    def test_19_direct_store_save_bypassing_prechecks_rejected_by_db(self) -> None:
        store = PostgresReservationStore(self.dsn)
        first = Reservation(
            reservation_id=store.next_id(),
            room_id="R8",
            night="2026-12-31",
            check_in="2026-12-31",
            check_out="2027-01-01",
            guest_name="First",
            status=ReservationStatus.CONFIRMED,
        )
        store.save(first)

        second = Reservation(
            reservation_id=store.next_id(),
            room_id="R8",
            night="2026-12-31",
            check_in="2026-12-31",
            check_out="2027-01-01",
            guest_name="Second",
            status=ReservationStatus.CONFIRMED,
        )
        with self.assertRaises(BookingConflictError) as ctx:
            store.save(second)
        self.assertIsInstance(ctx.exception.__cause__, psycopg.errors.ExclusionViolation)


if __name__ == "__main__":
    unittest.main()
