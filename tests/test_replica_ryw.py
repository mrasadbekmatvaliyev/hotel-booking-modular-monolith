"""P12 Read Replica & ReadYourWrites router tests (4 tests -> 30 total)."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import time
import unittest
import psycopg
import redis

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from main import DEFAULT_DSN, DEFAULT_REDIS_URL, DEFAULT_REPLICA_DSN, create_web_app


class ReadReplicaAndReadYourWritesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dsn = os.environ.get("DATABASE_URL", DEFAULT_DSN)
        cls.replica_dsn = os.environ.get("REPLICA_DATABASE_URL", DEFAULT_REPLICA_DSN)
        cls.redis_url = os.environ.get("REDIS_URL", DEFAULT_REDIS_URL)

    def _resume_replica_and_sync(self) -> None:
        with psycopg.connect(self.replica_dsn, autocommit=True) as rconn:
            rconn.execute("SELECT pg_wal_replay_resume()")
        with psycopg.connect(self.dsn) as pconn:
            lsn = pconn.execute("SELECT pg_current_wal_lsn()::text").fetchone()[0]
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with psycopg.connect(self.replica_dsn) as rconn:
                caught = rconn.execute(
                    "SELECT pg_last_wal_replay_lsn() >= %s::pg_lsn",
                    (lsn,),
                ).fetchone()[0]
            if caught:
                return
            time.sleep(0.02)

    def setUp(self) -> None:
        self._resume_replica_and_sync()
        with psycopg.connect(self.dsn) as conn:
            conn.execute("TRUNCATE TABLE reservations, idempotency_keys")
            conn.commit()
        self._resume_replica_and_sync()
        redis.Redis.from_url(self.redis_url, decode_responses=True).flushdb()

    def tearDown(self) -> None:
        self._resume_replica_and_sync()

    def _pause_replica(self) -> None:
        with psycopg.connect(self.replica_dsn, autocommit=True) as rconn:
            rconn.execute("SELECT pg_wal_replay_pause()")

    def test_27_paused_replica_causes_stale_404_without_read_your_writes_cookie(self) -> None:
        app = create_web_app(
            dsn=self.dsn,
            replica_dsn=self.replica_dsn,
            redis_url=self.redis_url,
        )
        writer_client = app.test_client()
        cookieless_client = app.test_client()

        self._pause_replica()
        created = writer_client.post(
            "/reservations",
            json={
                "roomId": "R7",
                "checkIn": "2026-12-27",
                "checkOut": "2026-12-28",
                "guestName": "Replica Lag Guest",
                "guestCount": 1,
            },
        )
        self.assertEqual(created.status_code, 201)
        res_id = created.get_json()["reservationId"]

        # Without the ReadYourWrites cookie, GET reads from the paused replica and misses the new booking.
        stale = cookieless_client.get(f"/reservations/{res_id}")
        self.assertEqual(stale.status_code, 404)
        self.assertEqual(stale.headers.get("X-Read-Source"), "replica")

    def test_28_read_your_writes_cookie_routes_to_primary_when_replica_paused(self) -> None:
        app = create_web_app(
            dsn=self.dsn,
            replica_dsn=self.replica_dsn,
            redis_url=self.redis_url,
        )
        guest_client = app.test_client()

        self._pause_replica()
        created = guest_client.post(
            "/reservations",
            json={
                "roomId": "R8",
                "checkIn": "2026-12-27",
                "checkOut": "2026-12-28",
                "guestName": "Primary Cookie Guest",
                "guestCount": 1,
            },
        )
        self.assertEqual(created.status_code, 201)
        self.assertIn("hotel_ryw=", created.headers.get("Set-Cookie", ""))
        res_id = created.get_json()["reservationId"]

        # Same guest session carries hotel_ryw cookie -> routed to primary even though replica is paused.
        read_back = guest_client.get(f"/reservations/{res_id}")
        self.assertEqual(read_back.status_code, 200)
        self.assertEqual(read_back.headers.get("X-Read-Source"), "primary")
        self.assertEqual(read_back.get_json()["status"], "Confirmed")

    def test_29_read_your_writes_window_expires_after_5s_and_cancel_refreshes_cookie(self) -> None:
        now = [1_000.0]
        app = create_web_app(
            dsn=self.dsn,
            replica_dsn=self.replica_dsn,
            redis_url=self.redis_url,
            ryw_window_seconds=5.0,
            clock_fn=lambda: now[0],
        )
        guest_client = app.test_client()

        self._pause_replica()
        created = guest_client.post(
            "/reservations",
            json={
                "roomId": "R7",
                "checkIn": "2026-12-28",
                "checkOut": "2026-12-29",
                "guestName": "Window Expiry Guest",
                "guestCount": 1,
            },
        )
        self.assertEqual(created.status_code, 201)
        res_id = created.get_json()["reservationId"]

        # Within 5s window (t + 4.5s): still routed to primary.
        now[0] = 1_004.5
        within = guest_client.get(f"/reservations/{res_id}")
        self.assertEqual(within.status_code, 200)
        self.assertEqual(within.headers.get("X-Read-Source"), "primary")

        # After 5s window (t + 5.5s): router switches back to replica (paused -> 404).
        now[0] = 1_005.5
        expired = guest_client.get(f"/reservations/{res_id}")
        self.assertEqual(expired.status_code, 404)
        self.assertEqual(expired.headers.get("X-Read-Source"), "replica")

        # DELETE is also a write: refreshes the 5s primary-read window so guest sees Cancelled immediately.
        cancelled = guest_client.delete(f"/reservations/{res_id}")
        self.assertEqual(cancelled.status_code, 204)
        after_cancel = guest_client.get(f"/reservations/{res_id}")
        self.assertEqual(after_cancel.status_code, 200)
        self.assertEqual(after_cancel.headers.get("X-Read-Source"), "primary")
        self.assertEqual(after_cancel.get_json()["status"], "Cancelled")

    def test_30_replica_catches_up_after_resume_and_serves_cookieless_reads(self) -> None:
        app = create_web_app(
            dsn=self.dsn,
            replica_dsn=self.replica_dsn,
            redis_url=self.redis_url,
        )
        writer = app.test_client()
        reader = app.test_client()

        self._pause_replica()
        created = writer.post(
            "/reservations",
            json={
                "roomId": "R8",
                "checkIn": "2026-12-29",
                "checkOut": "2026-12-30",
                "guestName": "Catchup Guest",
                "guestCount": 1,
            },
        )
        self.assertEqual(created.status_code, 201)
        res_id = created.get_json()["reservationId"]
        self.assertEqual(reader.get(f"/reservations/{res_id}").status_code, 404)

        self._resume_replica_and_sync()
        caught_up = reader.get(f"/reservations/{res_id}")
        self.assertEqual(caught_up.status_code, 200)
        self.assertEqual(caught_up.headers.get("X-Read-Source"), "replica")
        self.assertEqual(caught_up.get_json()["guestName"], "Catchup Guest")


if __name__ == "__main__":
    unittest.main()
