"""Public contracts for the Reservations bounded context."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, timedelta
from enum import Enum
from typing import Any

from Rooms.contracts import RoomInfo


class ReservationStatus(str, Enum):
    CONFIRMED = "Confirmed"
    CANCELLED = "Cancelled"


class BookingConflictError(Exception):
    """Raised when persistence rejects an overlapping confirmed reservation."""


class IdempotencyPayloadMismatchError(Exception):
    """Raised when an Idempotency-Key is reused with a different request payload."""


class DuplicateIdempotencyKeyError(Exception):
    """Raised when an Idempotency-Key already exists in persistence."""

    def __init__(self, record: "IdempotencyRecord") -> None:
        super().__init__(f"Duplicate idempotency key: {record.key}")
        self.record = record


@dataclass(frozen=True)
class IdempotencyRecord:
    key: str
    request_hash: str
    status_code: int
    response_body: dict[str, Any]


def _next_day_iso(iso_date: str) -> str:
    return (date.fromisoformat(iso_date) + timedelta(days=1)).isoformat()


@dataclass
class Reservation:
    reservation_id: str
    room_id: str
    night: str
    guest_name: str
    status: ReservationStatus = ReservationStatus.CONFIRMED
    payment_tx_id: str | None = None
    check_in: str = ""
    check_out: str = ""

    def __post_init__(self) -> None:
        if not self.check_in and self.night:
            self.check_in = self.night
        if not self.night and self.check_in:
            self.night = self.check_in
        if not self.check_out and self.check_in:
            self.check_out = _next_day_iso(self.check_in)


@dataclass(frozen=True)
class BookingResult:
    status: str
    reservation: Reservation | None = None
    message: str = ""
    replayed: bool = False
    response_body: dict[str, Any] | None = None
    status_code: int | None = None


class IIdempotencyKeyStore(ABC):
    """Store for HTTP/booking Idempotency-Key records."""

    @abstractmethod
    def get(self, key: str) -> IdempotencyRecord | None:
        raise NotImplementedError

    @abstractmethod
    def save(self, record: IdempotencyRecord) -> None:
        raise NotImplementedError


class IBookingUnitOfWork(ABC):
    """Atomic persistence boundary claiming an idempotency key and saving a reservation together."""

    @abstractmethod
    def commit_booking(
        self,
        reservation: Reservation,
        idempotency_key: str | None = None,
        request_hash: str | None = None,
        response_body: dict[str, Any] | None = None,
        status_code: int = 201,
    ) -> IdempotencyRecord | None:
        """Persist reservation and optional idempotency record in one transaction.

        Returns an existing IdempotencyRecord if a duplicate key with matching hash
        was concurrently committed; raises IdempotencyPayloadMismatchError on hash mismatch
        and BookingConflictError on overlapping booking conflict.
        """
        raise NotImplementedError


class IReservationStore(ABC):
    """Persistence contract owned by Reservations."""

    @abstractmethod
    def has_active_booking(
        self, room_id: str, check_in: str, check_out: str | None = None
    ) -> bool:
        raise NotImplementedError

    @abstractmethod
    def booked_room_ids(self, check_in: str, check_out: str) -> set[str]:
        raise NotImplementedError

    @abstractmethod
    def next_id(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def save(self, reservation: Reservation) -> None:
        raise NotImplementedError

    @abstractmethod
    def get(self, reservation_id: str) -> Reservation | None:
        raise NotImplementedError


class IBookingService(ABC):
    """Public booking application service contract."""

    @abstractmethod
    def search_available(self, night: str) -> list[RoomInfo]:
        raise NotImplementedError

    @abstractmethod
    def search_available_range(
        self,
        check_in: str,
        check_out: str,
        limit: int = 20,
        after: str | None = None,
    ) -> tuple[list[RoomInfo], str | None]:
        raise NotImplementedError

    @abstractmethod
    def book(
        self,
        room_id: str,
        night: str,
        guest_name: str,
        guest_count: int = 1,
    ) -> BookingResult:
        raise NotImplementedError

    @abstractmethod
    def book_range(
        self,
        room_id: str,
        check_in: str,
        check_out: str,
        guest_name: str,
        guest_count: int = 1,
        idempotency_key: str | None = None,
        request_hash: str | None = None,
    ) -> BookingResult:
        raise NotImplementedError

    @abstractmethod
    def view_booking(self, reservation_id: str) -> Reservation | None:
        raise NotImplementedError

    @abstractmethod
    def cancel(self, reservation_id: str) -> BookingResult:
        raise NotImplementedError
