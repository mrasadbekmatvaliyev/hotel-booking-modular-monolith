# ADR-003: Booking Concurrency Control via PostgreSQL Exclusion Constraint

## Status
Accepted (P09)

## Context
Hotel bookings must never double-book the same `(room_id, daterange)` with overlapping `Confirmed` reservations. In a multi-instance deployment (`API-1` + `API-2` behind a load balancer), in-process `threading.Lock` synchronization cannot serialize requests arriving at different API processes, causing `SELECT` + `INSERT` races where both requests return `201 Created`.

## Decision
Enforce the non-overlapping booking invariant directly inside PostgreSQL using `btree_gist` and an exclusion constraint on `reservations`:

```sql
CREATE EXTENSION IF NOT EXISTS btree_gist;

ALTER TABLE reservations
    ADD CONSTRAINT no_overlapping_confirmed_bookings
    EXCLUDE USING gist (
        room_id WITH =,
        daterange(check_in, check_out, '[)') WITH &&
    )
    WHERE (status = 'Confirmed');
```

In `PostgresReservationStore.save()`, `psycopg.errors.ExclusionViolation` is translated to `BookingConflictError`, which `BookingService` turns into `Unavailable` and the HTTP API maps to `409 Conflict`.

## Alternatives Considered and Rejected

| Option | How it works | Why Rejected |
| --- | --- | --- |
| **1. In-process `threading.Lock`** | Synchronize booking check+insert in app memory | Fails completely whenever `> 1` API instance or worker process runs against the shared database (proven in P09 two-instance test). |
| **2. Pessimistic `SELECT ... FOR UPDATE` on a room guard row** | Lock the `rooms` row before checking overlaps | Serializes even non-overlapping date ranges for the same room (e.g., Dec 10 and Dec 25 block each other), increases lock wait latency (`~232 ms` in test), and holds DB connections idle during payment/network calls. |
| **3. Optimistic Concurrency Control (`version` column + retry loop)** | Read `rooms.version`, attempt `UPDATE ... WHERE version = v`, retry on 0 rows updated | Forces application retry complexity, causes wasted payment/check work under hot-date contention (`6` retries across 4 threads in test), and still needs per-room serialization for non-overlapping dates. |

## Consequences
- **Pros:** Exact date-range overlap detection (`[)` half-open intervals allow same-day checkout/checkin), zero blocking for non-overlapping dates, immune to buggy callers bypassing application pre-checks, and works identically across any number of API instances.
- **Cons / Trade-offs:** Ties the invariant to PostgreSQL's `btree_gist` extension, adds GiST index maintenance overhead on writes, and requires compensating/avoiding side effects (notifications only sent after DB commit; payment authorization happens before or must be reversible if `ExclusionViolation` occurs).
