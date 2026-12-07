"""Public contracts for the Reservations bounded context."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum

from Rooms.contracts import RoomInfo


class ReservationStatus(str, Enum):
    CONFIRMED = "Confirmed"
    CANCELLED = "Cancelled"


@dataclass
class Reservation:
    reservation_id: str
    room_id: str
    night: str
    guest_name: str
    status: ReservationStatus = ReservationStatus.CONFIRMED
    payment_tx_id: str | None = None


@dataclass(frozen=True)
class BookingResult:
    status: str
    reservation: Reservation | None = None
    message: str = ""


class IReservationStore(ABC):
    """Persistence contract owned by Reservations."""

    @abstractmethod
    def has_active_booking(self, room_id: str, night: str) -> bool:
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
    def book(
        self,
        room_id: str,
        night: str,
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
