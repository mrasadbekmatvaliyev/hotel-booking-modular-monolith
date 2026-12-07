# Hotel Booking — Requirements & Business Rules

## Domain Overview

The v1 Hotel Booking application manages single-night, single-room, single-guest reservations across an in-memory room catalog (`R7` Standard, `R8` Deluxe, `R101` Standard).

---

## Rules (`R1–R5`)

### R1 — Single-Room, Single-Night, Single-Guest Constraint
- **Rule:** Every booking request must specify exactly 1 valid room ID, 1 night (e.g., `2026-12-10`), a non-empty guest name, and `guest_count == 1` (max 1 guest).
- **Example:** Booking `R101` for `2026-12-10` with `guest_name="Ada"` and `guest_count=1` is valid; `guest_count=2` or `nights=2` is rejected as `InvalidRequest`.
- **Proof line:** `BookingService.book(..., guest_count=2)` returns `status="InvalidRequest"` and writes `0` records to the store.

### R2 — Room Catalog & Availability Search
- **Rule:** Only rooms defined in the catalog (`R7` Standard, `R8` Deluxe, `R101` Standard) can be booked. Searching available rooms for a night returns every catalog room that does not currently have a `Confirmed` reservation for that night.
- **Example:** Before any booking on `2026-12-10`, search returns `[R7 (Standard), R8 (Deluxe), R101 (Standard)]`. After `R101` is booked for `2026-12-10`, search returns `[R7 (Standard), R8 (Deluxe)]`.
- **Proof line:** `search_available_rooms("2026-12-10")` excludes `R101` while `R101` has an active `Confirmed` reservation on `"2026-12-10"`.

### R3 — Conflict Rejection (`Unavailable`) & Concurrency Safety
- **Rule:** At most one `Confirmed` reservation may exist for any `(room_id, night)` pair. Any subsequent or concurrent booking attempt for the same `(room_id, night)` must be rejected with `Unavailable`.
- **Example:** Guest A books `R101` for `2026-12-10` -> `Confirmed`. Guest B tries to book `R101` for `2026-12-10` -> rejected with `Unavailable`. Under a 10-thread `--race` test on `R7` for `2026-12-11`, exactly 1 thread receives `Confirmed` and 9 receive `Unavailable`.
- **Proof line:** `confirmed_count(room_id="R101", night="2026-12-10") <= 1` holds across both sequential and concurrent (`--race`) executions.

### R4 — View & Cancel Booking
- **Rule:** Any stored reservation can be viewed by `reservation_id`. Cancelling a `Confirmed` reservation transitions its status to `Cancelled` and releases `(room_id, night)` so the room becomes available again. Cancelling a non-existent or already-cancelled reservation is rejected (`NotFound` / `AlreadyCancelled`).
- **Example:** View `RES-001` -> `Confirmed`. Cancel `RES-001` -> `Cancelled`. Re-searching `2026-12-10` shows `R101` available again.
- **Proof line:** After `cancel("RES-001")`, `view_booking("RES-001").status == "Cancelled"` and `book("R101", "2026-12-10", ...)` succeeds with `Confirmed`.

### R5 — Booking Confirmation Notification
- **Rule:** Every successful booking (`Confirmed`) dispatches a confirmation message containing `reservation_id`, `room_id`, `night`, and `guest_name`. Rejected (`Unavailable`, `InvalidRequest`) bookings must not trigger confirmation messages.
- **Example:** Booking `R101` for `"Ada"` triggers a confirmation message for `RES-001` / `R101`; a conflicting `Unavailable` attempt triggers nothing.
- **Proof line:** `len(sent_notifications)` increases by `1` on `Confirmed` and by `0` on `Unavailable`.

### R6 — Pluggable Notification Channels (Email & SMS)
- **Rule:** `BookingService` depends only on the `INotificationSender` abstraction so new notification channels (e.g., `SmsNotificationSender` alongside `EmailNotificationSender` and `FakeNotificationSender`) can be plugged in at composition time without modifying `BookingService`.
- **Example:** Injecting `SmsNotificationSender` sends `[SMS] Confirmed RES-001: ...` when booking `R7`, using the exact same `BookingService` class.
- **Proof line:** `BookingService` source contains no reference to `EmailNotificationSender` or `SmsNotificationSender`, and injecting `SmsNotificationSender` produces an SMS confirmation on `Confirmed`.
