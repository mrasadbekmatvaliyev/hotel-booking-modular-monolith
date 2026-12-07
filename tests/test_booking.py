"""Behavioral tests (8 tests) for the modular-monolith hotel booking app."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Notifications.internal import FakeNotificationSender, SmsNotificationSender
from Payments.internal import SimulatedPaymentGateway
from Reservations.contracts import ReservationStatus
from Reservations.internal import BookingService, InMemoryReservationStore
from Rooms.internal import InMemoryRoomCatalog


class BookingServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rooms = InMemoryRoomCatalog()
        self.store = InMemoryReservationStore()
        self.payments = SimulatedPaymentGateway()
        self.fake_notifier = FakeNotificationSender()
        self.service = BookingService(
            room_catalog=self.rooms,
            store=self.store,
            payment_gateway=self.payments,
            notifier=self.fake_notifier,
        )

    def test_01_search_available_returns_seeded_rooms(self) -> None:
        rooms = self.service.search_available("2026-12-10")
        self.assertEqual({r.room_id for r in rooms}, {"R7", "R8", "R101"})

    def test_02_book_valid_room_confirms_and_removes_from_availability(self) -> None:
        res = self.service.book("R101", "2026-12-10", "Ada Lovelace", guest_count=1)
        self.assertEqual(res.status, "Confirmed")
        self.assertIsNotNone(res.reservation)
        assert res.reservation is not None
        self.assertIsNotNone(res.reservation.payment_tx_id)
        available_ids = {r.room_id for r in self.service.search_available("2026-12-10")}
        self.assertEqual(available_ids, {"R7", "R8"})

    def test_03_reject_invalid_guest_count_or_blank_name(self) -> None:
        bad_guests = self.service.book("R7", "2026-12-10", "Ada", guest_count=2)
        bad_name = self.service.book("R7", "2026-12-10", "   ", guest_count=1)
        self.assertEqual(bad_guests.status, "InvalidRequest")
        self.assertEqual(bad_name.status, "InvalidRequest")
        self.assertEqual(len(self.fake_notifier.sent_confirmations), 0)

    def test_04_reject_conflicting_booking_as_unavailable(self) -> None:
        first = self.service.book("R101", "2026-12-10", "Ada", guest_count=1)
        second = self.service.book("R101", "2026-12-10", "Grace", guest_count=1)
        self.assertEqual(first.status, "Confirmed")
        self.assertEqual(second.status, "Unavailable")
        self.assertEqual(len(self.payments.authorized_requests), 1)

    def test_05_view_and_cancel_booking_frees_room(self) -> None:
        booked = self.service.book("R8", "2026-12-10", "Alan", guest_count=1)
        assert booked.reservation is not None
        res_id = booked.reservation.reservation_id

        viewed = self.service.view_booking(res_id)
        self.assertIsNotNone(viewed)
        assert viewed is not None
        self.assertEqual(viewed.status, ReservationStatus.CONFIRMED)

        cancelled = self.service.cancel(res_id)
        self.assertEqual(cancelled.status, "Cancelled")
        self.assertEqual(self.service.cancel(res_id).status, "AlreadyCancelled")

        rebooked = self.service.book("R8", "2026-12-10", "Grace", guest_count=1)
        self.assertEqual(rebooked.status, "Confirmed")

    def test_06_concurrent_race_allows_only_one_booking(self) -> None:
        threads = 8
        barrier = threading.Barrier(threads)

        def attempt(i: int) -> str:
            barrier.wait()
            return self.service.book("R7", "2026-12-15", f"Guest-{i}", guest_count=1).status

        with ThreadPoolExecutor(max_workers=threads) as pool:
            statuses = list(pool.map(attempt, range(threads)))

        self.assertEqual(statuses.count("Confirmed"), 1)
        self.assertEqual(statuses.count("Unavailable"), threads - 1)
        self.assertEqual(len(self.payments.authorized_requests), 1)

    def test_07_fake_sender_records_notifications_confirmation_dto_only_on_success(self) -> None:
        self.service.book("R101", "2026-12-12", "Ada", guest_count=1)
        self.service.book("R101", "2026-12-12", "Bob", guest_count=1)
        self.assertEqual(len(self.fake_notifier.sent_confirmations), 1)
        self.assertEqual(self.fake_notifier.sent_confirmations[0].guest_name, "Ada")
        self.assertEqual(self.fake_notifier.sent_confirmations[0].room_id, "R101")

    def test_08_sms_sender_works_without_modifying_booking_service(self) -> None:
        sms_sender = SmsNotificationSender()
        sms_service = BookingService(
            room_catalog=InMemoryRoomCatalog(),
            store=InMemoryReservationStore(),
            payment_gateway=SimulatedPaymentGateway(),
            notifier=sms_sender,
        )
        res = sms_service.book("R7", "2026-12-14", "Linus", guest_count=1)
        self.assertEqual(res.status, "Confirmed")
        self.assertEqual(len(sms_sender.sent_messages), 1)
        self.assertTrue(sms_sender.sent_messages[0].startswith("[SMS] Confirmed"))


if __name__ == "__main__":
    unittest.main()
