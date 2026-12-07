"""P11 Idempotent Safe Retry tests."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest
import psycopg
import redis

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Api.retry import RetryDeadlineExceeded, RetryPolicy, call_with_retry
from Reservations.contracts import Reservation, ReservationStatus
from Reservations.internal import PostgresBookingUnitOfWork, PostgresReservationStore
from main import DEFAULT_DSN, DEFAULT_REDIS_URL, create_web_app


class IdempotentBookingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dsn = os.environ.get("DATABASE_URL", DEFAULT_DSN)
        cls.redis_url = os.environ.get("REDIS_URL", DEFAULT_REDIS_URL)

    def setUp(self) -> None:
        with psycopg.connect(self.dsn) as conn:
            conn.execute("TRUNCATE TABLE reservations, idempotency_keys")
            conn.commit()
        redis.Redis.from_url(self.redis_url, decode_responses=True).flushdb()
        self.app = create_web_app(dsn=self.dsn, redis_url=self.redis_url)
        self.client = self.app.test_client()

    def test_24_dropped_201_retry_with_same_idempotency_key_returns_stored_201(self) -> None:
        payload = {
            "roomId": "R7",
            "checkIn": "2026-12-18",
            "checkOut": "2026-12-19",
            "guestName": "Ada Retry",
            "guestCount": 1,
        }
        headers = {"Idempotency-Key": "idem-drop-001"}
        # First request succeeds (201), simulating client dropping the response.
        first = self.client.post("/reservations", json=payload, headers=headers)
        self.assertEqual(first.status_code, 201)

        # Retry with the same Idempotency-Key must replay 201 with the same reservationId.
        retry = self.client.post("/reservations", json=payload, headers=headers)
        self.assertEqual(retry.status_code, 201)
        self.assertEqual(retry.get_json()["reservationId"], first.get_json()["reservationId"])

        # Direct UnitOfWork duplicate-key check also replays stored record in same DB transaction boundary.
        uow = PostgresBookingUnitOfWork(self.dsn)
        store = PostgresReservationStore(self.dsn)
        dup_res = Reservation(
            reservation_id=store.next_id(),
            room_id="R8",
            night="2026-12-18",
            check_in="2026-12-18",
            check_out="2026-12-19",
            guest_name="Duplicate UoW",
            status=ReservationStatus.CONFIRMED,
        )
        # Reusing the exact same payload hash via API already verified; direct UoW catch verifies UniqueViolation path.
        with psycopg.connect(self.dsn) as conn:
            stored_hash = conn.execute(
                "SELECT request_hash FROM idempotency_keys WHERE key = %s",
                ("idem-drop-001",),
            ).fetchone()[0]
        replayed = uow.commit_booking(
            reservation=dup_res,
            idempotency_key="idem-drop-001",
            request_hash=stored_hash,
            response_body={"reservationId": "should-not-overwrite"},
        )
        self.assertIsNotNone(replayed)
        assert replayed is not None
        self.assertEqual(replayed.response_body["reservationId"], first.get_json()["reservationId"])

    def test_25_same_idempotency_key_with_different_payload_returns_422(self) -> None:
        headers = {"Idempotency-Key": "idem-mismatch-001"}
        first = self.client.post(
            "/reservations",
            json={
                "roomId": "R7",
                "checkIn": "2026-12-19",
                "checkOut": "2026-12-20",
                "guestName": "Ada Lovelace",
                "guestCount": 1,
            },
            headers=headers,
        )
        self.assertEqual(first.status_code, 201)

        mismatch = self.client.post(
            "/reservations",
            json={
                "roomId": "R8",
                "checkIn": "2026-12-19",
                "checkOut": "2026-12-20",
                "guestName": "Ada Lovelace",
                "guestCount": 1,
            },
            headers=headers,
        )
        self.assertEqual(mismatch.status_code, 422)

    def test_26_client_retry_helper_uses_backoff_full_jitter_and_stops_at_deadline(self) -> None:
        now = [0.0]
        sleeps: list[float] = []
        seen_keys: list[str] = []

        def fake_clock() -> float:
            return now[0]

        def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)
            now[0] += seconds

        def always_drop(key: str):
            seen_keys.append(key)
            raise ConnectionError("Dropped 201 response")

        policy = RetryPolicy(base_delay_seconds=0.1, max_delay_seconds=0.4, deadline_seconds=0.55)
        with self.assertRaises(RetryDeadlineExceeded) as ctx:
            call_with_retry(
                always_drop,
                idempotency_key="retry-key-1",
                policy=policy,
                sleep_fn=fake_sleep,
                clock_fn=fake_clock,
                rng=lambda low, high: high,  # deterministic upper bound of full jitter [0, cap]
            )

        self.assertEqual(len(set(seen_keys)), 1)
        self.assertEqual(seen_keys[0], "retry-key-1")
        self.assertGreaterEqual(ctx.exception.attempts, 3)
        self.assertAlmostEqual(now[0], 0.55, places=6)
        # First two sleeps follow exponential caps 0.1, 0.2; third is clamped to remaining deadline 0.25.
        self.assertEqual([round(s, 4) for s in sleeps], [0.1, 0.2, 0.25])


if __name__ == "__main__":
    unittest.main()
