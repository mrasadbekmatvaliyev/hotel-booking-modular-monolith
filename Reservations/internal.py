"""Internal implementations for the Reservations bounded context."""

from __future__ import annotations

import threading

from Notifications.contracts import Confirmation, INotificationSender
from Payments.contracts import IPaymentGateway, PaymentRequest, PaymentStatus
from Reservations.contracts import (
    BookingResult,
    IBookingService,
    IReservationStore,
    Reservation,
    ReservationStatus,
)
from Rooms.contracts import IRoomCatalog, RoomInfo


class InMemoryReservationStore(IReservationStore):
    """Thread-safe when guarded by BookingService lock."""

    def __init__(self) -> None:
        self._reservations: dict[str, Reservation] = {}
        self._seq = 0

    def has_active_booking(self, room_id: str, night: str) -> bool:
        return any(
            r.room_id == room_id and r.night == night and r.status == ReservationStatus.CONFIRMED
            for r in self._reservations.values()
        )

    def next_id(self) -> str:
        self._seq += 1
        return f"RES-{self._seq:03d}"

    def save(self, reservation: Reservation) -> None:
        self._reservations[reservation.reservation_id] = reservation

    def get(self, reservation_id: str) -> Reservation | None:
        return self._reservations.get(reservation_id)


class BookingService(IBookingService):
    """Modular-monolith reservation orchestrator depending only on module contracts."""

    def __init__(
        self,
        room_catalog: IRoomCatalog,
        store: IReservationStore,
        payment_gateway: IPaymentGateway,
        notifier: INotificationSender,
    ) -> None:
        self._room_catalog = room_catalog
        self._store = store
        self._payment_gateway = payment_gateway
        self._notifier = notifier
        self._lock = threading.Lock()

    def search_available(self, night: str) -> list[RoomInfo]:
        if not night or not night.strip():
            return []
        with self._lock:
            return [
                room
                for room in self._room_catalog.list_rooms()
                if not self._store.has_active_booking(room.room_id, night)
            ]

    def book(
        self,
        room_id: str,
        night: str,
        guest_name: str,
        guest_count: int = 1,
    ) -> BookingResult:
        if not room_id or not night or not guest_name.strip() or guest_count != 1:
            return BookingResult(
                status="InvalidRequest",
                message="v1 allows 1 room, 1 night, non-empty guest name, and max 1 guest.",
            )

        clean_guest = guest_name.strip()

        with self._lock:
            room = self._room_catalog.get_room(room_id)
            if room is None:
                return BookingResult(status="RoomNotFound", message=f"Unknown room {room_id}.")

            if self._store.has_active_booking(room_id, night):
                return BookingResult(
                    status="Unavailable",
                    message=f"Room {room_id} is already booked for {night}.",
                )

            reservation_id = self._store.next_id()
            payment = self._payment_gateway.authorize(
                PaymentRequest(
                    reservation_ref=reservation_id,
                    room_id=room_id,
                    night=night,
                    guest_name=clean_guest,
                    amount=room.nightly_rate,
                )
            )
            if payment.status != PaymentStatus.AUTHORIZED:
                return BookingResult(
                    status="PaymentDeclined",
                    message=payment.message or "Payment authorization failed.",
                )

            reservation = Reservation(
                reservation_id=reservation_id,
                room_id=room_id,
                night=night,
                guest_name=clean_guest,
                status=ReservationStatus.CONFIRMED,
                payment_tx_id=payment.transaction_id,
            )
            self._store.save(reservation)
            self._notifier.send_confirmation(
                Confirmation(
                    reservation_id=reservation.reservation_id,
                    room_id=reservation.room_id,
                    night=reservation.night,
                    guest_name=reservation.guest_name,
                )
            )
            return BookingResult(
                status="Confirmed",
                reservation=reservation,
                message=f"Booked {room_id} for {night}.",
            )

    def view_booking(self, reservation_id: str) -> Reservation | None:
        with self._lock:
            return self._store.get(reservation_id)

    def cancel(self, reservation_id: str) -> BookingResult:
        with self._lock:
            reservation = self._store.get(reservation_id)
            if reservation is None:
                return BookingResult(status="NotFound", message=f"Reservation {reservation_id} not found.")
            if reservation.status == ReservationStatus.CANCELLED:
                return BookingResult(
                    status="AlreadyCancelled",
                    reservation=reservation,
                    message=f"Reservation {reservation_id} is already cancelled.",
                )
            reservation.status = ReservationStatus.CANCELLED
            self._store.save(reservation)
            return BookingResult(
                status="Cancelled",
                reservation=reservation,
                message=f"Cancelled reservation {reservation_id}.",
            )
