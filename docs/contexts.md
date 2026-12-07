# Hotel Booking — Bounded Contexts & Context Map

## 1. Domain Terms Grouped into 4 Bounded Contexts

All terms from `R1–R6` and the implementation are partitioned into four bounded contexts:

| Bounded Context | Core Responsibility | Domain Terms & Code Concepts |
| --- | --- | --- |
| **Rooms** | Owns physical room catalog, room classification, and guest capacity metadata. | `Room`, `RoomType` (`Standard`, `Deluxe`), `room_id` (`R7`, `R8`, `R101`), `max_guests` (`1`), `RoomInfo` (public DTO), `IRoomCatalog`. |
| **Reservations** | Owns booking lifecycle, single-room/single-night/single-guest invariant (`R1`), slot exclusivity (`R2`, `R3`), and view/cancel transitions (`R4`). | `Reservation`, `ReservationStatus` (`Confirmed`, `Cancelled`), `reservation_id` (`RES-001`), `night`, `guest_name`, `guest_count`, `BookingResult`, `Unavailable`, `InvalidRequest`, `NotFound`, `AlreadyCancelled`, `IReservationStore`, `BookingService`. |
| **Payments** | Owns payment authorization / settlement rules for a reservation request (simulated in v1/P06). | `PaymentRequest`, `PaymentResult`, `PaymentStatus` (`Authorized`, `Declined`), `amount`, `currency`, `IPaymentGateway`. |
| **Notifications** | Owns outbound confirmation formatting and channel delivery (`R5`, `R6`). | `Confirmation` (outbound message DTO), `NotificationChannel` (`Email`, `SMS`, `Fake`), `INotificationSender`, `EmailNotificationSender`, `SmsNotificationSender`, `FakeNotificationSender`. |

---

## 2. Same Term, Different Meaning Across Two Contexts

### Term: **`Confirmation`**

| Context | Meaning of `Confirmation` | Representation |
| --- | --- | --- |
| **Reservations** | An **authoritative booking state invariant** (`ReservationStatus.CONFIRMED`) meaning the `(room_id, night)` slot is locked exclusively for one guest and cannot be double-booked. | `Reservation.status == ReservationStatus.CONFIRMED` & `BookingResult(status="Confirmed")`. |
| **Notifications** | An **outbound message payload** (`Confirmation` DTO) formatted for delivery over Email or SMS after a booking succeeds; it holds no authority over room availability. | `Confirmation(reservation_id, room_id, night, guest_name)` owned inside `Notifications`. |

Separating these meanings prevents `Reservations` from knowing email/SMS formatting details and prevents `Notifications` from mutating reservation state.

---

## 3. Assignment of 8 Rule Cards Across Contexts

| Rule Card | Linked Req | Owning Context | Rule Summary |
| --- | --- | --- | --- |
| **RC-1: Room Catalog & Capacity** | `R2` | **Rooms** | Only cataloged rooms (`R7` Standard, `R8` Deluxe, `R101` Standard) with `max_guests == 1` exist and can be queried. |
| **RC-2: Single-Night / Single-Guest Input** | `R1` | **Reservations** | Every booking request must supply 1 room ID, 1 night, non-empty guest name, and `guest_count == 1`. |
| **RC-3: Slot Conflict Rejection (`Unavailable`)** | `R3` | **Reservations** | At most one `Confirmed` reservation per `(room_id, night)`; concurrent/duplicate attempts return `Unavailable`. |
| **RC-4: View & Cancel Lifecycle** | `R4` | **Reservations** | View returns current reservation state; `cancel` transitions `Confirmed -> Cancelled` and frees the slot. |
| **RC-5: Payment Authorization Check** | v1 / P06 | **Payments** | Before finalizing a booking, `Payments` authorizes the simulated room charge (`Authorized` vs `Declined`) via `IPaymentGateway`. |
| **RC-6: Payment Failure Guard** | v1 / P06 | **Payments** | A declined payment prevents reservation persistence and dispatches zero confirmations. |
| **RC-7: Dispatch Confirmation on Success** | `R5` | **Notifications** | Every `Confirmed` booking triggers a `Confirmation` payload delivery; rejected requests send nothing. |
| **RC-8: Channel Extensibility** | `R6` | **Notifications** | New channels (`Email`, `SMS`, `Fake`) implement `INotificationSender` without altering `Reservations`. |

---

## 4. Cross-Context Boundaries & Integration Rules

1. **Public Contracts Only:** Each module exposes a small public contract (`contracts.py` / `__init__.py`). Internal repositories, state dictionaries, and formatting helpers are private to each module.
2. **Acyclic Dependency Direction:**
   - `Rooms`, `Payments`, and `Notifications` do **not** import `Reservations` internals or each other's internals.
   - `Reservations` depends only on public **contracts** (`IRoomCatalog`, `IPaymentGateway`, `INotificationSender`, and public DTOs `RoomInfo`, `PaymentRequest`, `Confirmation`).
   - Only the **Composition Root** (`main.py`) imports concrete implementations across all four modules to wire the running application.
3. **Boundary Enforcement:** Automated AST architecture tests verify that no file inside `Rooms/`, `Reservations/`, `Payments/`, or `Notifications/` imports internal submodules of another bounded context.
