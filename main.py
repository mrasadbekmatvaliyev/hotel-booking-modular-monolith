#!/usr/bin/env python3
"""Composition root & CLI entrypoint for Hotel Booking modular monolith (P06)."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import threading

from Notifications.internal import EmailNotificationSender, SmsNotificationSender
from Payments.internal import SimulatedPaymentGateway
from Reservations.contracts import BookingResult, IBookingService
from Reservations.internal import BookingService, InMemoryReservationStore
from Rooms.internal import InMemoryRoomCatalog


def build_booking_service(use_sms: bool = False) -> tuple[IBookingService, list[str], SimulatedPaymentGateway]:
    """Wire module internals solely at the composition root."""
    rooms = InMemoryRoomCatalog()
    store = InMemoryReservationStore()
    payments = SimulatedPaymentGateway()
    notifier = SmsNotificationSender() if use_sms else EmailNotificationSender()
    service = BookingService(
        room_catalog=rooms,
        store=store,
        payment_gateway=payments,
        notifier=notifier,
    )
    return service, notifier.sent_messages, payments


def run_demo() -> int:
    service, email_messages, payments = build_booking_service(use_sms=False)
    night = "2026-12-10"

    print("=== Hotel Booking Modular Monolith Demo (Email Channel) ===")
    available = service.search_available(night)
    print("Available rooms:", [f"{r.room_id} ({r.room_type.value})" for r in available])

    res1 = service.book("R101", night, "Ada Lovelace", guest_count=1)
    print(
        "Book R101 (Ada):",
        res1.status,
        res1.reservation.reservation_id if res1.reservation else "",
        f"tx={res1.reservation.payment_tx_id}" if res1.reservation else "",
    )

    conflict = service.book("R101", night, "Grace Hopper", guest_count=1)
    print("Conflict R101 (Grace):", conflict.status, "-", conflict.message)

    viewed = service.view_booking(res1.reservation.reservation_id) if res1.reservation else None
    print("View booking:", viewed)

    cancelled = service.cancel(res1.reservation.reservation_id) if res1.reservation else None
    print("Cancel booking:", cancelled.status if cancelled else None)

    after_cancel = service.search_available(night)
    print("Available after cancel:", [f"{r.room_id} ({r.room_type.value})" for r in after_cancel])
    print("Authorized payments:", len(payments.authorized_requests))
    print("Sent email notifications:", email_messages)

    # Demonstrate R6: SMS channel wired at composition root without touching Reservations
    sms_service, sms_messages, _ = build_booking_service(use_sms=True)
    sms_res = sms_service.book("R7", night, "Linus Torvalds", guest_count=1)
    print("SMS channel booking:", sms_res.status, sms_messages)
    return 0


def run_race(threads: int = 10) -> int:
    service, email_messages, payments = build_booking_service(use_sms=False)
    night = "2026-12-11"
    barrier = threading.Barrier(threads)

    def attempt(idx: int) -> BookingResult:
        barrier.wait()
        return service.book("R101", night, f"Guest-{idx}", guest_count=1)

    with ThreadPoolExecutor(max_workers=threads) as pool:
        results = list(pool.map(attempt, range(threads)))

    confirmed = [r for r in results if r.status == "Confirmed"]
    unavailable = [r for r in results if r.status == "Unavailable"]
    print(f"=== Race Test ({threads} concurrent threads on R101 / {night}) ===")
    print(f"Confirmed: {len(confirmed)}, Unavailable: {len(unavailable)}")
    assert len(confirmed) == 1
    assert len(unavailable) == threads - 1
    assert len(payments.authorized_requests) == 1
    assert len(email_messages) == 1
    print("Race invariant PASSED: 1 Confirmed, 9 Unavailable, 1 Payment, 1 Notification.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Hotel Booking CLI")
    parser.add_argument("--demo", action="store_true", help="Run interactive walkthrough demo")
    parser.add_argument("--race", action="store_true", help="Run concurrent double-booking race test")
    args = parser.parse_args()

    if not args.demo and not args.race:
        parser.print_help()
        return 0

    exit_code = 0
    if args.demo:
        exit_code |= run_demo()
    if args.race:
        exit_code |= run_race()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
