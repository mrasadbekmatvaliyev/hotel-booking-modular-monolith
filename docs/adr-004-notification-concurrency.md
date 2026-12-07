# ADR-004: Bounded In-Process Async Queue for Confirmation Notifications

## Status
Accepted (P10)

## Context
Confirmation email delivery via external SMTP/API providers can take `~1s` or time out. Running `send_confirmation()` synchronously inside `POST /reservations` couples booking latency and thread-pool availability to external email latency (`1,074 ms` per request in `SlowSender` measurement). At the same time, decoupling onto an unbounded in-memory queue risks unbounded memory growth during traffic spikes.

## Decision
Introduce `QueuedNotificationSender` implementing `INotificationSender` and `INotificationStatsProvider` in `Notifications/internal.py`:
- Uses a **bounded** `queue.Queue(maxsize=N)` (default `64`, configurable via `HOTEL_NOTIFICATION_QUEUE_SIZE`) drained by a background worker thread.
- Enqueues with non-blocking `put_nowait(confirmation)`; when full, increments `notificationsRejected` immediately (backpressure) rather than stalling HTTP request threads.
- Exposes `notificationsAccepted`, `notificationsRejected`, `notificationsCompleted`, and `notificationsQueued` on `GET /stats`.
- Registers `shutdown()` on process exit to drain already-accepted items before termination.

## Alternatives Considered

| Option | Pros | Cons / Why Not Chosen for v1/P10 |
| --- | --- | --- |
| **1. Synchronous email inside `POST /reservations`** | Zero lost messages on crash if email fails | Holds HTTP worker threads `>1s` per booking; external outage breaks all room bookings. |
| **2. Unbounded background queue** | Never rejects bursts | Unbounded memory growth under sustained slow SMTP; hides overload until OOM crash. |
| **3. Transactional Outbox + External Broker (RabbitMQ/Kafka)** | Survives `SIGKILL` and pod crashes | Higher operational complexity (extra broker + polling worker); deferred until durability SLO requires at-least-once cross-crash guarantees. |

## Trade-offs & Limitations
- **Best-effort delivery under saturation or crash:** Under extreme bursts exceeding `maxsize`, excess notifications are dropped (`notificationsRejected` metric alerts operators), and a hard crash (`SIGKILL`) loses in-memory queued confirmations. Booking correctness in PostgreSQL is unaffected.
