"""Internal implementations for the Rooms bounded context."""

from __future__ import annotations

import psycopg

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


class PostgresRoomCatalog(IRoomCatalog):
    """PostgreSQL-backed room catalog reading from the `rooms` table."""

    def __init__(self, dsn: str, on_query=None) -> None:
        self._dsn = dsn
        self._on_query = on_query

    def _record_query(self) -> None:
        if self._on_query is not None:
            self._on_query()

    def list_rooms(self) -> list[RoomInfo]:
        self._record_query()
        with psycopg.connect(self._dsn) as conn:
            rows = conn.execute(
                "SELECT room_id, room_type, max_guests, nightly_rate "
                "FROM rooms ORDER BY room_id"
            ).fetchall()
        return [
            RoomInfo(
                room_id=row[0],
                room_type=RoomType(row[1]),
                max_guests=row[2],
                nightly_rate=row[3],
            )
            for row in rows
        ]

    def get_room(self, room_id: str) -> RoomInfo | None:
        self._record_query()
        with psycopg.connect(self._dsn) as conn:
            row = conn.execute(
                "SELECT room_id, room_type, max_guests, nightly_rate "
                "FROM rooms WHERE room_id = %s",
                (room_id,),
            ).fetchone()
        if row is None:
            return None
        return RoomInfo(
            room_id=row[0],
            room_type=RoomType(row[1]),
            max_guests=row[2],
            nightly_rate=row[3],
        )
