"""P07 API tests (4 tests) verifying HTTP endpoints against PostgreSQL."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from main import DEFAULT_DSN, create_web_app


class HotelBookingApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dsn = os.environ.get("DATABASE_URL", DEFAULT_DSN)

    def setUp(self) -> None:
        with psycopg.connect(self.dsn) as conn:
            conn.execute("TRUNCATE TABLE reservations")
            conn.commit()
        self.app = create_web_app(dsn=self.dsn)
        self.client = self.app.test_client()

    def test_12_search_available_returns_200_with_pagination(self) -> None:
        resp = self.client.get("/rooms/available?checkIn=2026-12-10&checkOut=2026-12-11&limit=1")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(len(body["items"]), 1)
        self.assertEqual(body["items"][0]["roomId"], "R7")
        self.assertEqual(body["nextAfter"], "R7")

        page2 = self.client.get("/rooms/available?checkIn=2026-12-10&checkOut=2026-12-11&limit=1&after=R7")
        self.assertEqual(page2.status_code, 200)
        body2 = page2.get_json()
        self.assertEqual(len(body2["items"]), 1)
        self.assertEqual(body2["items"][0]["roomId"], "R8")
        self.assertIsNone(body2["nextAfter"])

    def test_13_book_returns_201_then_duplicate_returns_409(self) -> None:
        payload = {
            "roomId": "R7",
            "checkIn": "2026-12-10",
            "checkOut": "2026-12-11",
            "guestName": "Ada Lovelace",
            "guestCount": 1,
        }
        r1 = self.client.post("/reservations", json=payload)
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r1.get_json()["status"], "Confirmed")

        r2 = self.client.post("/reservations", json={**payload, "guestName": "Grace Hopper"})
        self.assertEqual(r2.status_code, 409)

    def test_14_invalid_dates_returns_400(self) -> None:
        search_bad = self.client.get("/rooms/available?checkIn=2026-12-11&checkOut=2026-12-10")
        self.assertEqual(search_bad.status_code, 400)

        book_bad = self.client.post(
            "/reservations",
            json={
                "roomId": "R7",
                "checkIn": "not-a-date",
                "checkOut": "2026-12-11",
                "guestName": "Ada",
            },
        )
        self.assertEqual(book_bad.status_code, 400)

    def test_15_cancel_returns_204_then_repeat_returns_404(self) -> None:
        created = self.client.post(
            "/reservations",
            json={
                "roomId": "R8",
                "checkIn": "2026-12-12",
                "checkOut": "2026-12-13",
                "guestName": "Alan Turing",
            },
        )
        self.assertEqual(created.status_code, 201)
        res_id = created.get_json()["reservationId"]

        del1 = self.client.delete(f"/reservations/{res_id}")
        self.assertEqual(del1.status_code, 204)

        del2 = self.client.delete(f"/reservations/{res_id}")
        self.assertEqual(del2.status_code, 404)


if __name__ == "__main__":
    unittest.main()
