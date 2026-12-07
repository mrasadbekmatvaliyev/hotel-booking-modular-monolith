# Hotel Booking — Quality Attribute Scenarios

## Stakeholders

| Stakeholder | Primary Concern | Quality Priority |
| --- | --- | --- |
| **Guest** | Accurate room availability, fast search/booking responses, reliable booking confirmation | Correctness, Performance, Reliability |
| **Hotel Front-Desk Staff** | Zero double-bookings, instant visibility after cancellation, clear error reasons | Data Integrity, Usability, Consistency |
| **Hotel Owner / Operations** | Ability to add payment steps or new notification channels (SMS, push) without rewriting booking logic | Modifiability, Extensibility |
| **Developer / Maintainer** | Fast deterministic unit/architecture tests with strict module boundaries | Testability, Maintainability |

---

## Six Measurable Quality Scenarios (`S1–S6`)

| ID | Quality Attribute | Source / Stimulus | Environment | Artifact | Response & Measurable Criterion |
| --- | --- | --- | --- | --- | --- |
| **S1** | **Concurrency / Data Integrity** | 10 concurrent threads invoke `book("R101", night, ...)` simultaneously | Normal runtime (`--race` stress test) | `Reservations` booking lock & store | Exactly `1` request returns `Confirmed` and `9` return `Unavailable`; `0` double-bookings persisted in `100%` of runs. |
| **S2** | **Performance (Latency)** | Guest calls `search_available(night)` or `view_booking(id)` | In-memory store with up to 1,000 reservations | `Rooms` / `Reservations` query path | Query completes in `<= 10 ms` per call at p95 without blocking unrelated writes longer than lock hold time. |
| **S3** | **Modifiability (OCP)** | Product adds a new notification channel (`SmsNotificationSender` per `R6`) | Design/code evolution (P04 -> P06) | `Notifications` module & `BookingService` | New channel integrates via `INotificationSender` with `0` lines modified inside `BookingService` and `100%` existing tests still green. |
| **S4** | **Testability** | Developer runs automated test suite in CI without external SMTP/SMS servers | Isolated offline test environment | `FakeNotificationSender` & unit suite | All unit, concurrency, and architecture tests complete deterministically in `< 1 s` with `0` network calls. |
| **S5** | **Consistency on Cancellation** | Guest cancels an active `Confirmed` booking (`R4`) | Normal operation | `Reservations` state & availability lookup | Status transitions atomically to `Cancelled`, and `search_available(night)` immediately includes the freed room on the next call (`0 ms` stale window). |
| **S6** | **Structural Modularity** | Developer changes internal storage or message formatting inside one module | Modular monolith (P06) | `Rooms`, `Reservations`, `Payments`, `Notifications` | `0` cross-module internal imports detected by automated AST architecture tests; only public contracts and composition root (`main.py`) cross boundaries. |
