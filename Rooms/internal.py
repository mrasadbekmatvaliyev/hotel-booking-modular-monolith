"""Internal implementations for the Rooms bounded context."""

from __future__ import annotations

from Rooms.contracts import IRoomCatalog, RoomInfo, RoomType


class InMemoryRoomCatalog(IRoomCatalog):
    """Seeded in-memory room catalog (R7 Standard, R8 Deluxe, R101 Standard)."""

    def __init__(self) -> None:
        self._rooms: dict[str, RoomInfo] = {
            "R7": RoomInfo("R7", RoomType.STANDARD, max_guests=1, nightly_rate=100),
            "R8": RoomInfo("R8", RoomType.DELUXE, max_guests=1, nightly_rate=150),
            "R101": RoomInfo("R101", RoomType.STANDARD, max_guests=1, nightly_rate=110),
        }

    def list_rooms(self) -> list[RoomInfo]:
        return list(self._rooms.values())

    def get_room(self, room_id: str) -> RoomInfo | None:
        return self._rooms.get(room_id)
