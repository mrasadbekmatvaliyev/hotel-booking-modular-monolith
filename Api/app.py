"""Flask HTTP endpoints for Hotel Booking API (P07–P08)."""

from __future__ import annotations

from datetime import date
import hashlib
import json
from pathlib import Path
from flask import Flask, Response, jsonify, make_response, request

from Api.cache import AvailabilityCache, StatsTracker
from Api.read_router import ReadYourWrites
from Notifications.contracts import INotificationStatsProvider, NotificationStats
from Reservations.contracts import IBookingService


def _valid_date_pair(check_in: str | None, check_out: str | None) -> bool:
    if not check_in or not check_out:
        return False
    try:
        d_in = date.fromisoformat(check_in)
        d_out = date.fromisoformat(check_out)
    except ValueError:
        return False
    return d_out > d_in


def create_app(
    booking_service: IBookingService,
    openapi_path: Path | None = None,
    cache: AvailabilityCache | None = None,
    stats: StatsTracker | None = None,
    notification_stats: INotificationStatsProvider | None = None,
    read_router: ReadYourWrites | None = None,
) -> Flask:
    """Create the Flask application backed only by module contracts."""
    app = Flask(__name__)
    spec_path = openapi_path or (Path(__file__).resolve().parents[1] / "docs" / "openapi.yaml")
    metrics = stats or StatsTracker()
    availability_cache = cache or AvailabilityCache(redis_client=None)
    ryw_router = read_router or ReadYourWrites(primary_service=booking_service)

    @app.get("/openapi.yaml")
    def get_openapi() -> Response:
        return Response(spec_path.read_text(encoding="utf-8"), mimetype="text/yaml")

    @app.get("/stats")
    def get_stats() -> tuple[Response, int]:
        payload = metrics.snapshot(cache_version=availability_cache.get_version())
        n_stats = notification_stats.stats() if notification_stats is not None else NotificationStats()
        payload.update(
            {
                "notificationsAccepted": n_stats.accepted,
                "notificationsRejected": n_stats.rejected,
                "notificationsCompleted": n_stats.completed,
                "notificationsQueued": n_stats.queued,
            }
        )
        return jsonify(payload), 200

    @app.get("/rooms/available")
    def search_available_rooms() -> tuple[Response, int]:
        check_in = request.args.get("checkIn")
        check_out = request.args.get("checkOut")
        if not _valid_date_pair(check_in, check_out):
            return (
                jsonify({"error": "Invalid checkIn or checkOut dates (expected YYYY-MM-DD, checkOut > checkIn)."}),
                400,
            )

        raw_limit = request.args.get("limit", "20")
        try:
            limit = int(raw_limit)
        except ValueError:
            return jsonify({"error": "limit must be an integer."}), 400
        if limit < 1 or limit > 100:
            return jsonify({"error": "limit must be between 1 and 100."}), 400

        after = request.args.get("after") or None
        assert check_in is not None and check_out is not None

        cached_rooms = availability_cache.get_available(check_in, check_out)
        if cached_rooms is not None:
            metrics.record_search(hit=True)
            all_items = cached_rooms
        else:
            metrics.record_search(hit=False)
            rooms, _ = booking_service.search_available_range(
                check_in=check_in,
                check_out=check_out,
                limit=100,
                after=None,
            )
            all_items = [
                {
                    "roomId": r.room_id,
                    "roomType": r.room_type.value,
                    "maxGuests": r.max_guests,
                    "nightlyRate": r.nightly_rate,
                }
                for r in rooms
            ]
            availability_cache.set_available(check_in, check_out, all_items)

        filtered = [item for item in all_items if not after or item["roomId"] > after]
        page = filtered[:limit]
        next_after = page[-1]["roomId"] if len(filtered) > limit and page else None
        return jsonify({"items": page, "nextAfter": next_after}), 200

    @app.post("/reservations")
    def create_reservation() -> tuple[Response, int]:
        payload = request.get_json(silent=True) or {}
        room_id = payload.get("roomId", "")
        check_in = payload.get("checkIn", "")
        check_out = payload.get("checkOut", "")
        guest_name = payload.get("guestName", "")
        guest_count = payload.get("guestCount", 1)
        idempotency_key = request.headers.get("Idempotency-Key") or None
        request_hash: str | None = None
        if idempotency_key is not None:
            canonical = json.dumps(
                {**payload, "guestCount": guest_count},
                sort_keys=True,
                separators=(",", ":"),
            )
            request_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

        if not _valid_date_pair(check_in, check_out):
            return jsonify({"error": "Invalid checkIn or checkOut dates."}), 400
        if not isinstance(guest_count, int):
            return jsonify({"error": "guestCount must be an integer."}), 400

        result = booking_service.book_range(
            room_id=room_id,
            check_in=check_in,
            check_out=check_out,
            guest_name=guest_name,
            guest_count=guest_count,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )

        if result.replayed and result.response_body is not None:
            resp = make_response(jsonify(result.response_body), result.status_code or 201)
            return ryw_router.mark_write(resp), result.status_code or 201
        if result.status == "Confirmed" and result.reservation is not None:
            availability_cache.invalidate()
            r = result.reservation
            body = result.response_body or {
                "reservationId": r.reservation_id,
                "roomId": r.room_id,
                "checkIn": r.check_in,
                "checkOut": r.check_out,
                "guestName": r.guest_name,
                "status": r.status.value,
                "paymentTxId": r.payment_tx_id,
            }
            resp = make_response(jsonify(body), 201)
            return ryw_router.mark_write(resp), 201
        if result.status == "IdempotencyMismatch":
            return jsonify({"error": result.message}), 422
        if result.status == "Unavailable":
            return jsonify({"error": result.message}), 409
        if result.status == "RoomNotFound":
            return jsonify({"error": result.message}), 404
        return jsonify({"error": result.message}), 400

    @app.get("/reservations/<reservation_id>")
    def get_reservation(reservation_id: str) -> tuple[Response, int]:
        reader, source = ryw_router.select_reader(request.cookies)
        reservation = reader.view_booking(reservation_id)
        if reservation is None:
            resp = make_response(jsonify({"error": f"Reservation {reservation_id} not found."}), 404)
            resp.headers["X-Read-Source"] = source
            return resp, 404
        resp = make_response(
            jsonify(
                {
                    "reservationId": reservation.reservation_id,
                    "roomId": reservation.room_id,
                    "checkIn": reservation.check_in,
                    "checkOut": reservation.check_out,
                    "guestName": reservation.guest_name,
                    "status": reservation.status.value,
                    "paymentTxId": reservation.payment_tx_id,
                }
            ),
            200,
        )
        resp.headers["X-Read-Source"] = source
        return resp, 200

    @app.delete("/reservations/<reservation_id>")
    def cancel_reservation(reservation_id: str) -> tuple[Response, int]:
        result = booking_service.cancel(reservation_id)
        if result.status == "Cancelled":
            availability_cache.invalidate()
            resp = make_response(Response(status=204), 204)
            return ryw_router.mark_write(resp), 204
        return jsonify({"error": result.message}), 404

    return app
