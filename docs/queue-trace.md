# P10 — Async Notification Queue Trace & Measurements

## 1. Benchmark Trace Table

| Mode | Configuration | Observed HTTP Latency / Wall Time | `notificationsAccepted` | `notificationsRejected` | `notificationsCompleted` | `notificationsQueued` (mid -> drained) |
| --- | --- | --- | --- | --- | --- | --- |
| **Sync `SlowSender`** | `HOTEL_EMAIL_SECONDS=1`, `async=False` | **`1,074.3 ms`** for 1 booking (~70 ms DB + 1,000 ms email) | N/A | N/A | 1 (inline) | N/A |
| **Unbounded Queue Burst** | `queue_max_size=0`, `email_delay=0.1s`, 20 concurrent bookings | `915.2 ms` wall (`455.8 ms` max req under pool contention) | `20` | `0` | `8` -> **`20`** | `11` -> **`0`** |
| **Bounded Queue Burst (Backpressure)** | `queue_max_size=4`, `email_delay=0.2s`, 20 concurrent bookings | `1,017.8 ms` wall (`536.0 ms` max req) | `9` | **`11`** | `4` -> **`9`** | `4` (capped) -> **`0`** |

## 2. Key Observations

1. **Synchronous I/O stalls HTTP threads:** With `SlowSender` (`1.0s` delay) inline, a single `POST /reservations` takes `1,074.3 ms` even though the database booking takes only a few milliseconds.
2. **Unbounded queue risks OOM:** An unbounded queue accepts all `20/20` notifications (`notificationsRejected=0`), growing `notificationsQueued` arbitrarily if email delivery stays slower than arrival rate.
3. **Bounded queue enforces backpressure:** Capping queue capacity at `4` bounds `notificationsQueued <= 4`, accepts `9` items (`4` completed during burst + `4` queued + `1` in-flight), and rejects the excess `11` immediately via `put_nowait` without blocking HTTP workers.
4. **Graceful shutdown draining:** `QueuedNotificationSender.shutdown()` stops accepting new confirmations, enqueues worker stop sentinels behind already-queued items, and waits for `notificationsQueued` to drain to `0`.

## 3. Failure Modes Graceful Drain Does **Not** Cover

- **`SIGKILL` (`kill -9`) / Power Loss / Process Crash:** The process terminates immediately without executing `atexit` or `shutdown()`, permanently losing any in-memory queued notifications that were not yet sent.
- **Worker Exception / Unreachable SMTP:** If the downstream email provider throws or permanently fails after booking commit, an in-memory queue has no durable dead-letter storage or cross-process retry log (durable outbox table in PostgreSQL is required for at-least-once delivery across crashes).
