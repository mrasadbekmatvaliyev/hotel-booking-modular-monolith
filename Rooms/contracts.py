"""Public contracts for the Rooms bounded context."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum


class RoomType(str, Enum):
    STANDARD = "Standard"
    DELUXE = "Deluxe"


@dataclass(frozen=True)
class RoomInfo:
    room_id: str
    room_type: RoomType
    max_guests: int = 1
    nightly_rate: int = 100


class IRoomCatalog(ABC):
    """Public query contract exposed by the Rooms module."""

    @abstractmethod
    def list_rooms(self) -> list[RoomInfo]:
        raise NotImplementedError

    @abstractmethod
    def get_room(self, room_id: str) -> RoomInfo | None:
        raise NotImplementedError
