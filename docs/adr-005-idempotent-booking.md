# ADR-005: Transactional Idempotency Keys and Storm-Safe Client Retries

## Status
Accepted (P11)

## Context
Network timeouts or dropped HTTP `201 Created` responses cause clients to retry `POST /reservations`. Without idempotency tracking, the second request sees the already-committed reservation from attempt #1 and fails with `409 Conflict` (`Unavailable`), even though the client's original booking succeeded. Conversely, blind aggressive retries across many clients create retry storms against the database.

## Decision
1. **Transactional Idempotency Store (`idempotency_keys` + `PostgresBookingUnitOfWork`):**
   - Added `idempotency_keys (key TEXT PRIMARY KEY, request_hash TEXT NOT NULL, status_code INTEGER NOT NULL, response_body JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())` in `db/init.sql`.
   - `PostgresBookingUnitOfWork.commit_booking()` claims the `Idempotency-Key` and inserts into `reservations` inside the **same PostgreSQL transaction**.
   - On retry (either via pre-check or `psycopg.errors.UniqueViolation` during concurrent duplicate retries), the stored `request_hash` (SHA-256 of canonical request JSON) is compared:
     - Matching hash -> replays the stored `201` response body without re-charging payment or re-enqueuing confirmation notifications.
     - Mismatched hash -> returns `422 Unprocessable Entity` (`IdempotencyPayloadMismatchError`).
2. **Storm-Safe Client Retry Helper (`Api/retry.py`):**
   - `call_with_retry()` reuses the same `Idempotency-Key` across attempts, applies exponential backoff with **full jitter** (`random(0, min(max_delay, base * 2^attempt))`), and enforces a caller-supplied total `deadline_seconds` (`RetryDeadlineExceeded`).

## Costs & Trade-offs
- **Storage & Index Overhead:** Every idempotent `POST` writes an extra row to `idempotency_keys` with a primary-key B-tree index and stores the serialized `201` JSON payload.
- **Extra Transaction Scope:** Combining key claim and reservation insert keeps state atomic, avoiding orphan keys on `ExclusionViolation`, at the cost of holding the PK lock on `key` for the duration of the commit.
- **Retry Latency vs. Availability:** Full jitter spreads retry spikes smoothly, while a hard total deadline caps tail latency instead of retrying indefinitely.

## Edge Cases Not Covered
- **Key Expiration / TTL Cleanup:** `idempotency_keys` currently has no background pruning job; a production system needs a retention window (e.g., 24h–7d) via `created_at` TTL cleanup.
- **Non-201 Failures & Pre-commit Crashes:** Only committed `201` bookings are recorded in `idempotency_keys`. If payment authorization succeeds and the process crashes before DB commit, the DB rolls back cleanly, though external payment reconciliation/idempotency (passing `Idempotency-Key` to the payment gateway) is left to the payment provider integration.
- **Unkeyed Requests:** Clients that omit the `Idempotency-Key` header remain non-idempotent (`409` on retry) to preserve backward compatibility.
