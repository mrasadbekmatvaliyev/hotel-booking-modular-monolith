"""Public contracts for the Reservations bounded context."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, timedelta
from enum import Enum

from Rooms.contracts import RoomInfo


class ReservationStatus(str, Enum):
    CONFIRMED = "Confirmed"
    CANCELLED = "Cancelled"


class BookingConflictError(Exception):
    """Raised when persistence rejects an overlapping confirmed reservation."""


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
    ) -> BookingResult:
        raise NotImplementedError

    @abstractmethod
    def view_booking(self, reservation_id: str) -> Reservation | None:
        raise NotImplementedError

    @abstractmethod
    def cancel(self, reservation_id: str) -> BookingResult:
        raise NotImplementedError
