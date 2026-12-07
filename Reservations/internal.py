"""Internal implementations for the Reservations bounded context."""

from __future__ import annotations

from datetime import date, timedelta
import hashlib
import json
import threading
from typing import Any
import uuid
import psycopg

from Notifications.contracts import Confirmation, INotificationSender
from Payments.contracts import IPaymentGateway, PaymentRequest, PaymentStatus
from Reservations.contracts import (
    BookingConflictError,
    BookingResult,
    DuplicateIdempotencyKeyError,
    IBookingService,
    IBookingUnitOfWork,
    IIdempotencyKeyStore,
    IReservationStore,
    IdempotencyPayloadMismatchError,
    IdempotencyRecord,
    Reservation,
    ReservationStatus,
)
from Rooms.contracts import IRoomCatalog, RoomInfo


def _reservation_response_dict(reservation: Reservation) -> dict[str, Any]:
    return {
        "reservationId": reservation.reservation_id,
        "roomId": reservation.room_id,
        "checkIn": reservation.check_in,
        "checkOut": reservation.check_out,
        "guestName": reservation.guest_name,
        "status": reservation.status.value,
        "paymentTxId": reservation.payment_tx_id,
    }


def _default_request_hash(
    room_id: str, check_in: str, check_out: str, guest_name: str, guest_count: int
) -> str:
    canonical = json.dumps(
        {
            "roomId": room_id,
            "checkIn": check_in,
            "checkOut": check_out,
            "guestName": guest_name,
            "guestCount": guest_count,
        },
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _dates_overlap(a_start: str, a_end: str, b_start: str, b_end: str) -> bool:
    return a_start < b_end and b_start < a_end


def _validate_range(check_in: str, check_out: str) -> tuple[bool, int]:
    try:
        start = date.fromisoformat(check_in)
        end = date.fromisoformat(check_out)
    except ValueError:
        return False, 0
    nights = (end - start).days
    return nights > 0, nights


class InMemoryReservationStore(IReservationStore):
    """Thread-safe when guarded by BookingService lock."""

    def __init__(self) -> None:
        self._reservations: dict[str, Reservation] = {}
        self._seq = 0

    def has_active_booking(
        self, room_id: str, check_in: str, check_out: str | None = None
    ) -> bool:
        end = check_out or (date.fromisoformat(check_in) + timedelta(days=1)).isoformat()
        return any(
            r.room_id == room_id
            and r.status == ReservationStatus.CONFIRMED
            and _dates_overlap(r.check_in, r.check_out, check_in, end)
            for r in self._reservations.values()
        )

    def booked_room_ids(self, check_in: str, check_out: str) -> set[str]:
        return {
            r.room_id
            for r in self._reservations.values()
            if r.status == ReservationStatus.CONFIRMED
            and _dates_overlap(r.check_in, r.check_out, check_in, check_out)
        }

    def next_id(self) -> str:
        self._seq += 1
        return f"RES-{self._seq:03d}"

    def save(self, reservation: Reservation) -> None:
        if reservation.status == ReservationStatus.CONFIRMED:
            conflict = any(
                r.reservation_id != reservation.reservation_id
                and r.room_id == reservation.room_id
                and r.status == ReservationStatus.CONFIRMED
                and _dates_overlap(
                    r.check_in, r.check_out, reservation.check_in, reservation.check_out
                )
                for r in self._reservations.values()
            )
            if conflict:
                raise BookingConflictError(
                    f"Room {reservation.room_id} is already booked for {reservation.check_in}..{reservation.check_out}."
                )
        self._reservations[reservation.reservation_id] = reservation

    def get(self, reservation_id: str) -> Reservation | None:
        return self._reservations.get(reservation_id)


class PostgresReservationStore(IReservationStore):
    """PostgreSQL-backed reservation repository."""

    def __init__(self, dsn: str, on_query=None) -> None:
        self._dsn = dsn
        self._on_query = on_query

    def _record_query(self) -> None:
        if self._on_query is not None:
            self._on_query()

    def has_active_booking(
        self, room_id: str, check_in: str, check_out: str | None = None
    ) -> bool:
        self._record_query()
        end = check_out or (date.fromisoformat(check_in) + timedelta(days=1)).isoformat()
        with psycopg.connect(self._dsn) as conn:
            row = conn.execute(
                """
                SELECT 1
                FROM reservations
                WHERE room_id = %s
                  AND status = 'Confirmed'
                  AND check_in < %s::date
                  AND check_out > %s::date
                LIMIT 1
                """,
                (room_id, end, check_in),
            ).fetchone()
        return row is not None

    def booked_room_ids(self, check_in: str, check_out: str) -> set[str]:
        self._record_query()
        with psycopg.connect(self._dsn) as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT room_id
                FROM reservations
                WHERE status = 'Confirmed'
                  AND check_in < %s::date
                  AND check_out > %s::date
                """,
                (check_out, check_in),
            ).fetchall()
        return {row[0] for row in rows}

    def next_id(self) -> str:
        self._record_query()
        with psycopg.connect(self._dsn) as conn:
            seq = conn.execute("SELECT nextval('reservation_id_seq')").fetchone()[0]
        return f"RES-{seq:04d}"

    def save(self, reservation: Reservation) -> None:
        self._record_query()
        try:
            with psycopg.connect(self._dsn) as conn:
                if reservation.status == ReservationStatus.CANCELLED:
                    conn.execute(
                        """
                        UPDATE reservations
                        SET status = %s, payment_tx_id = %s
                        WHERE reservation_id = %s
                        """,
                        (
                            reservation.status.value,
                            reservation.payment_tx_id,
                            reservation.reservation_id,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO reservations (
                            reservation_id, room_id, check_in, check_out, guest_name, status, payment_tx_id
                        )
                        VALUES (%s, %s, %s::date, %s::date, %s, %s, %s)
                        """,
                        (
                            reservation.reservation_id,
                            reservation.room_id,
                            reservation.check_in,
                            reservation.check_out,
                            reservation.guest_name,
                            reservation.status.value,
                            reservation.payment_tx_id,
                        ),
                    )
                conn.commit()
        except (psycopg.errors.ExclusionViolation, psycopg.errors.DeadlockDetected) as exc:
            raise BookingConflictError(
                f"Room {reservation.room_id} is already booked for {reservation.check_in}..{reservation.check_out}."
            ) from exc

    def get(self, reservation_id: str) -> Reservation | None:
        self._record_query()
        with psycopg.connect(self._dsn) as conn:
            row = conn.execute(
                """
                SELECT reservation_id, room_id, check_in::text, check_out::text,
                       guest_name, status, payment_tx_id
                FROM reservations
                WHERE reservation_id = %s
                """,
                (reservation_id,),
            ).fetchone()
        if row is None:
            return None
        return Reservation(
            reservation_id=row[0],
            room_id=row[1],
            night=row[2],
            check_in=row[2],
            check_out=row[3],
            guest_name=row[4],
            status=ReservationStatus(row[5]),
            payment_tx_id=row[6],
        )


class InMemoryIdempotencyKeyStore(IIdempotencyKeyStore):
    """In-memory store for idempotency keys (used in unit/in-memory mode)."""

    def __init__(self) -> None:
        self._records: dict[str, IdempotencyRecord] = {}

    def get(self, key: str) -> IdempotencyRecord | None:
        return self._records.get(key)

    def save(self, record: IdempotencyRecord) -> None:
        existing = self._records.get(record.key)
        if existing is not None:
            if existing.request_hash != record.request_hash:
                raise IdempotencyPayloadMismatchError(
                    f"Idempotency-Key '{record.key}' reused with a different request payload."
                )
            raise DuplicateIdempotencyKeyError(existing)
        self._records[record.key] = record


class InMemoryBookingUnitOfWork(IBookingUnitOfWork):
    """In-memory unit of work claiming an idempotency key and saving a reservation together."""

    def __init__(
        self,
        store: IReservationStore,
        idempotency_store: IIdempotencyKeyStore,
    ) -> None:
        self._store = store
        self._idempotency_store = idempotency_store

    def commit_booking(
        self,
        reservation: Reservation,
        idempotency_key: str | None = None,
        request_hash: str | None = None,
        response_body: dict[str, Any] | None = None,
        status_code: int = 201,
    ) -> IdempotencyRecord | None:
        if idempotency_key is not None:
            existing = self._idempotency_store.get(idempotency_key)
            if existing is not None:
                if existing.request_hash != (request_hash or ""):
                    raise IdempotencyPayloadMismatchError(
                        f"Idempotency-Key '{idempotency_key}' reused with a different request payload."
                    )
                return existing
        self._store.save(reservation)
        if idempotency_key is not None:
            record = IdempotencyRecord(
                key=idempotency_key,
                request_hash=request_hash or "",
                status_code=status_code,
                response_body=response_body or _reservation_response_dict(reservation),
            )
            try:
                self._idempotency_store.save(record)
            except DuplicateIdempotencyKeyError as exc:
                return exc.record
        return None


class PostgresIdempotencyKeyStore(IIdempotencyKeyStore):
    """PostgreSQL-backed store for idempotency_keys."""

    def __init__(self, dsn: str, on_query=None) -> None:
        self._dsn = dsn
        self._on_query = on_query

    def _record_query(self) -> None:
        if self._on_query is not None:
            self._on_query()

    def get(self, key: str) -> IdempotencyRecord | None:
        self._record_query()
        with psycopg.connect(self._dsn) as conn:
            row = conn.execute(
                """
                SELECT key, request_hash, status_code, response_body
                FROM idempotency_keys
                WHERE key = %s
                """,
                (key,),
            ).fetchone()
        if row is None:
            return None
        body = row[3] if isinstance(row[3], dict) else json.loads(row[3])
        return IdempotencyRecord(
            key=row[0],
            request_hash=row[1],
            status_code=int(row[2]),
            response_body=body,
        )

    def save(self, record: IdempotencyRecord) -> None:
        self._record_query()
        try:
            with psycopg.connect(self._dsn) as conn:
                conn.execute(
                    """
                    INSERT INTO idempotency_keys (key, request_hash, status_code, response_body)
                    VALUES (%s, %s, %s, %s::jsonb)
                    """,
                    (
                        record.key,
                        record.request_hash,
                        record.status_code,
                        json.dumps(record.response_body),
                    ),
                )
                conn.commit()
        except psycopg.errors.UniqueViolation as exc:
            existing = self.get(record.key)
            if existing is not None:
                if existing.request_hash != record.request_hash:
                    raise IdempotencyPayloadMismatchError(
                        f"Idempotency-Key '{record.key}' reused with a different request payload."
                    ) from exc
                raise DuplicateIdempotencyKeyError(existing) from exc
            raise


class PostgresBookingUnitOfWork(IBookingUnitOfWork):
    """Claims idempotency_keys and inserts reservations in a single PostgreSQL transaction."""

    def __init__(self, dsn: str, on_query=None) -> None:
        self._dsn = dsn
        self._on_query = on_query

    def _record_query(self) -> None:
        if self._on_query is not None:
            self._on_query()

    def commit_booking(
        self,
        reservation: Reservation,
        idempotency_key: str | None = None,
        request_hash: str | None = None,
        response_body: dict[str, Any] | None = None,
        status_code: int = 201,
    ) -> IdempotencyRecord | None:
        self._record_query()
        body_payload = response_body or _reservation_response_dict(reservation)
        with psycopg.connect(self._dsn) as conn:
            try:
                if idempotency_key is not None:
                    conn.execute(
                        """
                        INSERT INTO idempotency_keys (key, request_hash, status_code, response_body)
                        VALUES (%s, %s, %s, %s::jsonb)
                        """,
                        (
                            idempotency_key,
                            request_hash or "",
                            status_code,
                            json.dumps(body_payload),
                        ),
                    )
                conn.execute(
                    """
                    INSERT INTO reservations (
                        reservation_id, room_id, check_in, check_out, guest_name, status, payment_tx_id
                    )
                    VALUES (%s, %s, %s::date, %s::date, %s, %s, %s)
                    """,
                    (
                        reservation.reservation_id,
                        reservation.room_id,
                        reservation.check_in,
                        reservation.check_out,
                        reservation.guest_name,
                        reservation.status.value,
                        reservation.payment_tx_id,
                    ),
                )
                conn.commit()
                return None
            except psycopg.errors.UniqueViolation as exc:
                conn.rollback()
                if idempotency_key is None:
                    raise BookingConflictError(str(exc)) from exc
                row = conn.execute(
                    """
                    SELECT key, request_hash, status_code, response_body
                    FROM idempotency_keys
                    WHERE key = %s
                    """,
                    (idempotency_key,),
                ).fetchone()
                if row is None:
                    raise
                stored_hash = row[1]
                if stored_hash != (request_hash or ""):
                    raise IdempotencyPayloadMismatchError(
                        f"Idempotency-Key '{idempotency_key}' reused with a different request payload."
                    ) from exc
                stored_body = row[3] if isinstance(row[3], dict) else json.loads(row[3])
                return IdempotencyRecord(
                    key=row[0],
                    request_hash=stored_hash,
                    status_code=int(row[2]),
                    response_body=stored_body,
                )
            except (psycopg.errors.ExclusionViolation, psycopg.errors.DeadlockDetected) as exc:
                conn.rollback()
                raise BookingConflictError(
                    f"Room {reservation.room_id} is already booked for {reservation.check_in}..{reservation.check_out}."
                ) from exc


class BookingService(IBookingService):
    """Modular-monolith reservation orchestrator depending only on module contracts."""

    def __init__(
        self,
        room_catalog: IRoomCatalog,
        store: IReservationStore,
        payment_gateway: IPaymentGateway,
        notifier: INotificationSender,
        idempotency_store: IIdempotencyKeyStore | None = None,
        unit_of_work: IBookingUnitOfWork | None = None,
    ) -> None:
        self._room_catalog = room_catalog
        self._store = store
        self._payment_gateway = payment_gateway
        self._notifier = notifier
        self._idempotency_store = idempotency_store or InMemoryIdempotencyKeyStore()
        self._unit_of_work = unit_of_work or InMemoryBookingUnitOfWork(
            store=self._store,
            idempotency_store=self._idempotency_store,
        )
        self._lock = threading.Lock()

    def search_available(self, night: str) -> list[RoomInfo]:
        if not night or not night.strip():
            return []
        try:
            check_out = (date.fromisoformat(night) + timedelta(days=1)).isoformat()
        except ValueError:
            return []
        items, _ = self.search_available_range(night, check_out, limit=100, after=None)
        return items

    def search_available_range(
        self,
        check_in: str,
        check_out: str,
        limit: int = 20,
        after: str | None = None,
    ) -> tuple[list[RoomInfo], str | None]:
        valid, _ = _validate_range(check_in, check_out)
        if not valid or limit <= 0:
            return [], None

        with self._lock:
            rooms = sorted(self._room_catalog.list_rooms(), key=lambda r: r.room_id)
            if after:
                rooms = [r for r in rooms if r.room_id > after]
            booked_ids = self._store.booked_room_ids(check_in, check_out)
            available = [room for room in rooms if room.room_id not in booked_ids]
            page = available[:limit]
            next_after = page[-1].room_id if len(available) > limit and page else None
            return page, next_after

    def book(
        self,
        room_id: str,
        night: str,
        guest_name: str,
        guest_count: int = 1,
    ) -> BookingResult:
        try:
            check_out = (date.fromisoformat(night) + timedelta(days=1)).isoformat()
        except ValueError:
            return BookingResult(
                status="InvalidRequest",
                message="Invalid night date; expected YYYY-MM-DD.",
            )
        return self.book_range(room_id, night, check_out, guest_name, guest_count)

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
        valid_dates, nights = _validate_range(check_in, check_out)
        if not room_id or not valid_dates or not guest_name.strip() or guest_count != 1:
            return BookingResult(
                status="InvalidRequest",
                message="Valid roomId, checkIn < checkOut, non-empty guestName, and guestCount == 1 required.",
            )

        clean_guest = guest_name.strip()
        effective_hash = (
            request_hash
            or _default_request_hash(room_id, check_in, check_out, clean_guest, guest_count)
            if idempotency_key is not None
            else None
        )

        with self._lock:
            if idempotency_key is not None:
                existing = self._idempotency_store.get(idempotency_key)
                if existing is not None:
                    if existing.request_hash != (effective_hash or ""):
                        return BookingResult(
                            status="IdempotencyMismatch",
                            message=f"Idempotency-Key '{idempotency_key}' reused with a different request payload.",
                        )
                    return BookingResult(
                        status="Confirmed",
                        replayed=True,
                        response_body=existing.response_body,
                        status_code=existing.status_code,
                        message="Idempotent replay.",
                    )

            room = self._room_catalog.get_room(room_id)
            if room is None:
                return BookingResult(status="RoomNotFound", message=f"Unknown room {room_id}.")

            if self._store.has_active_booking(room_id, check_in, check_out):
                return BookingResult(
                    status="Unavailable",
                    message=f"Room {room_id} is already booked for {check_in}..{check_out}.",
                )

            reservation_id = self._store.next_id()
            payment = self._payment_gateway.authorize(
                PaymentRequest(
                    reservation_ref=reservation_id,
                    room_id=room_id,
                    night=check_in,
                    guest_name=clean_guest,
                    amount=room.nightly_rate * nights,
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
                night=check_in,
                check_in=check_in,
                check_out=check_out,
                guest_name=clean_guest,
                status=ReservationStatus.CONFIRMED,
                payment_tx_id=payment.transaction_id,
            )
            response_body = _reservation_response_dict(reservation)
            try:
                replayed = self._unit_of_work.commit_booking(
                    reservation=reservation,
                    idempotency_key=idempotency_key,
                    request_hash=effective_hash,
                    response_body=response_body,
                    status_code=201,
                )
            except IdempotencyPayloadMismatchError as exc:
                return BookingResult(status="IdempotencyMismatch", message=str(exc))
            except BookingConflictError as exc:
                return BookingResult(status="Unavailable", message=str(exc))

            if replayed is not None:
                return BookingResult(
                    status="Confirmed",
                    replayed=True,
                    response_body=replayed.response_body,
                    status_code=replayed.status_code,
                    message="Idempotent replay.",
                )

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
                response_body=response_body,
                status_code=201,
                message=f"Booked {room_id} for {check_in}..{check_out}.",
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
