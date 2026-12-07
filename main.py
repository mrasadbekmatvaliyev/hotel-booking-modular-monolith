#!/usr/bin/env python3
"""Composition root, CLI demos, and Web API entrypoint for Hotel Booking."""

from __future__ import annotations

import argparse
import atexit
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import threading
import time
from typing import Callable

import redis

from Api.app import create_app
from Api.cache import AvailabilityCache, StatsTracker
from Api.read_router import ReadYourWrites
from Notifications.contracts import INotificationSender, INotificationStatsProvider
from Notifications.internal import (
    EmailNotificationSender,
    QueuedNotificationSender,
    SlowSender,
    SmsNotificationSender,
)
from Payments.internal import SimulatedPaymentGateway
from Reservations.contracts import (
    BookingResult,
    IBookingService,
    IBookingUnitOfWork,
    IIdempotencyKeyStore,
    IReservationStore,
)
from Reservations.internal import (
    BookingService,
    InMemoryBookingUnitOfWork,
    InMemoryIdempotencyKeyStore,
    InMemoryReservationStore,
    PostgresBookingUnitOfWork,
    PostgresIdempotencyKeyStore,
    PostgresReservationStore,
)
from Rooms.contracts import IRoomCatalog
from Rooms.internal import InMemoryRoomCatalog, PostgresRoomCatalog


DEFAULT_DSN = "postgresql://hotel:hotel@localhost:5433/hotel_booking"
DEFAULT_REPLICA_DSN = "postgresql://hotel:hotel@localhost:5434/hotel_booking"
DEFAULT_REDIS_URL = "redis://localhost:6380/0"


def build_booking_service(
    use_sms: bool = False,
    dsn: str | None = None,
    stats: StatsTracker | None = None,
) -> tuple[IBookingService, list[str], SimulatedPaymentGateway]:
    """Wire module internals solely at the composition root."""
    on_query = stats.inc_db_query if stats is not None else None
    rooms: IRoomCatalog = (
        PostgresRoomCatalog(dsn, on_query=on_query) if dsn else InMemoryRoomCatalog()
    )
    store: IReservationStore = (
        PostgresReservationStore(dsn, on_query=on_query) if dsn else InMemoryReservationStore()
    )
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


def create_web_app(
    dsn: str | None = None,
    replica_dsn: str | None = None,
    redis_url: str | None = None,
    invalidate_on_write: bool = True,
    async_notifications: bool = True,
    email_delay_seconds: float | None = None,
    queue_max_size: int | None = None,
    ryw_window_seconds: float = 5.0,
    clock_fn: Callable[[], float] | None = None,
):
    resolved_dsn = dsn if dsn is not None else os.environ.get("DATABASE_URL", DEFAULT_DSN)
    if replica_dsn is not None:
        resolved_replica_dsn = replica_dsn
    elif resolved_dsn:
        resolved_replica_dsn = os.environ.get("REPLICA_DATABASE_URL", DEFAULT_REPLICA_DSN)
    else:
        resolved_replica_dsn = ""
    resolved_redis = (
        redis_url
        if redis_url is not None
        else os.environ.get("REDIS_URL", DEFAULT_REDIS_URL)
    )
    delay = (
        email_delay_seconds
        if email_delay_seconds is not None
        else float(os.environ.get("HOTEL_EMAIL_SECONDS", "0"))
    )
    q_size = (
        queue_max_size
        if queue_max_size is not None
        else int(os.environ.get("HOTEL_NOTIFICATION_QUEUE_SIZE", "64"))
    )

    stats = StatsTracker()
    on_query = stats.inc_db_query
    rooms: IRoomCatalog = (
        PostgresRoomCatalog(resolved_dsn, on_query=on_query)
        if resolved_dsn
        else InMemoryRoomCatalog()
    )
    store: IReservationStore = (
        PostgresReservationStore(resolved_dsn, on_query=on_query)
        if resolved_dsn
        else InMemoryReservationStore()
    )
    if resolved_dsn:
        idempotency_store: IIdempotencyKeyStore = PostgresIdempotencyKeyStore(
            resolved_dsn, on_query=on_query
        )
        unit_of_work: IBookingUnitOfWork = PostgresBookingUnitOfWork(
            resolved_dsn, on_query=on_query
        )
    else:
        idempotency_store = InMemoryIdempotencyKeyStore()
        unit_of_work = InMemoryBookingUnitOfWork(store=store, idempotency_store=idempotency_store)
    payments = SimulatedPaymentGateway()
    base_sender: INotificationSender = (
        SlowSender(delay_seconds=delay, inner=EmailNotificationSender())
        if delay > 0
        else EmailNotificationSender()
    )

    notifier: INotificationSender
    notif_stats: INotificationStatsProvider | None = None
    queued_sender: QueuedNotificationSender | None = None
    if async_notifications:
        queued_sender = QueuedNotificationSender(delegate=base_sender, max_queue_size=q_size)
        notifier = queued_sender
        notif_stats = queued_sender
        atexit.register(queued_sender.shutdown)
    else:
        notifier = base_sender

    service = BookingService(
        room_catalog=rooms,
        store=store,
        payment_gateway=payments,
        notifier=notifier,
        idempotency_store=idempotency_store,
        unit_of_work=unit_of_work,
    )
    if resolved_replica_dsn:
        replica_rooms: IRoomCatalog = PostgresRoomCatalog(resolved_replica_dsn, on_query=on_query)
        replica_store: IReservationStore = PostgresReservationStore(resolved_replica_dsn, on_query=on_query)
        replica_service: IBookingService = BookingService(
            room_catalog=replica_rooms,
            store=replica_store,
            payment_gateway=payments,
            notifier=notifier,
        )
    else:
        replica_service = service
    read_router = ReadYourWrites(
        primary_service=service,
        replica_service=replica_service,
        window_seconds=ryw_window_seconds,
        clock_fn=clock_fn or time.time,
    )
    redis_client = redis.Redis.from_url(resolved_redis, decode_responses=True) if resolved_redis else None
    cache = AvailabilityCache(
        redis_client=redis_client,
        ttl_seconds=30,
        invalidate_on_write=invalidate_on_write,
    )
    app = create_app(
        booking_service=service,
        openapi_path=Path(__file__).resolve().parent / "docs" / "openapi.yaml",
        cache=cache,
        stats=stats,
        notification_stats=notif_stats,
        read_router=read_router,
    )
    app.extensions["notification_sender"] = queued_sender or base_sender
    app.extensions["read_router"] = read_router
    return app


def main() -> int:
    parser = argparse.ArgumentParser(description="Hotel Booking CLI & Web API")
    parser.add_argument("--demo", action="store_true", help="Run interactive walkthrough demo")
    parser.add_argument("--race", action="store_true", help="Run concurrent double-booking race test")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "5080")), help="HTTP port (default 5080)")
    parser.add_argument("--in-memory", action="store_true", help="Run Web API with in-memory store instead of Postgres")
    args = parser.parse_args()

    if args.demo or args.race:
        exit_code = 0
        if args.demo:
            exit_code |= run_demo()
        if args.race:
            exit_code |= run_race()
        return exit_code

    dsn = "" if args.in_memory else os.environ.get("DATABASE_URL", DEFAULT_DSN)
    app = create_web_app(dsn=dsn)
    app.run(host="0.0.0.0", port=args.port, threaded=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
