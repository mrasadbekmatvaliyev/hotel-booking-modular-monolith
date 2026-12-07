# ADR-006: Streaming Read Replica with 5-Second Read-Your-Writes Window

## Status
Accepted (P12)

## Context
Scaling read endpoints (`GET /reservations/{id}`) onto an asynchronous PostgreSQL streaming read replica offloads read traffic from the primary. However, asynchronous replication has measurable lag (`1–5 ms` in steady state, `~155–432 ms` under heavy bulk writes, and unbounded lag if replica replay pauses or falls behind). Reading from the replica immediately after `POST /reservations` or `DELETE /reservations/{id}` can return `404 Not Found` or stale `Confirmed` status to the guest who just performed the write.

## Decision
1. **Asynchronous Streaming Replica (`postgres-replica`):**
   - Route `GET /reservations/{id}` to the replica by default (`X-Read-Source: replica`).
   - Do **not** enable `synchronous_standby_names = '*'`, because stopping the single replica blocks all primary writes indefinitely (`IPC / SyncRep`).
2. **Cookie-Based `ReadYourWrites` Router (`Api/read_router.py`):**
   - On every successful write (`POST /reservations` -> `201` and `DELETE /reservations/{id}` -> `204`), set an `HttpOnly`, `SameSite=Lax` cookie (`hotel_ryw`) encoding the write timestamp with `Max-Age=5`.
   - For the next **5 seconds**, `ReadYourWrites.select_reader()` routes that guest's `GET /reservations/{id}` requests to the **primary** DB (`X-Read-Source: primary`), then automatically reverts to the **replica** once the 5-second window expires.

## Read Consistency Classification

| Read Path | Can Tolerate Stale Data? | Routing Strategy |
| --- | --- | --- |
| `GET /rooms/available` (public search) | **Yes** (seconds of staleness OK; backed by 30s Redis TTL + version bump on write, and `POST /reservations` enforces the DB exclusion constraint) | Redis cache + primary/replica catalog; double-booking prevented at write time |
| `GET /reservations/{id}` by the **guest who just booked/cancelled** | **No** (guest expects immediate confirmation/cancellation visibility) | **Primary DB** for 5s via `hotel_ryw` cookie (`ReadYourWrites`) |
| `GET /reservations/{id}` by **other clients / after 5s** | **Yes** (eventual consistency within replica lag is acceptable) | **Read replica** (`postgres-replica`) |
| Availability/conflict check inside `POST /reservations` | **No** (must be linearizable to prevent double-booking) | **Primary DB** only + `btree_gist` exclusion constraint |

## Cost of the 5-Second Primary-Read Window
- **Primary Read Load Shift:** Every write temporarily pins that single client's `GET /reservations/{id}` reads to the primary for 5 seconds. In a typical flow (book -> immediate confirmation page view -> idle), this adds `1–2` primary reads per booking while keeping long-tail polling and third-party reads on the replica.
- **Edge Case / Failure Mode:** If a client clears cookies or switches devices within 5 seconds, or if replication lag genuinely exceeds 5 seconds (e.g., severe WAL backlog), the client can still observe stale replica state after the window expires. Conversely, if the replica container is completely down (`OperationalError`) rather than merely lagging, requests outside the 5s window fail fast until a replica health check/fallback or second replica is introduced.
