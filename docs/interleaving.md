# P09 — Cross-Instance Interleaving & Lock Contention Measurements

## 1. Chronological SQL Interleaving (Before Exclusion Constraint)

When two concurrent `POST /reservations` requests for `R7` (`2026-12-31`..`2027-01-01`) hit two separate API instances (`API-1` on `:5080`, `API-2` on `:5081`) sharing PostgreSQL without a DB exclusion constraint:

| Time | API-1 (`:5080`, Guest-1) | API-2 (`:5081`, Guest-2) | PostgreSQL State (`reservations` for `R7`) |
| --- | --- | --- | --- |
| `t1` | Acquires local `API-1._lock` | — | `0` rows |
| `t2` | `SELECT 1 FROM reservations WHERE room_id='R7' ...` -> empty | Acquires local `API-2._lock` | `0` rows |
| `t3` | `SELECT nextval('reservation_id_seq')` -> `RES-0002` | `SELECT 1 FROM reservations WHERE room_id='R7' ...` -> empty | `0` rows (neither inserted yet!) |
| `t4` | — | `SELECT nextval('reservation_id_seq')` -> `RES-0001` | `0` rows |
| `t5` | `INSERT INTO reservations ('RES-0002', 'R7', ...); COMMIT;` | `INSERT INTO reservations ('RES-0001', 'R7', ...); COMMIT;` | **2 `Confirmed` rows** (`RES-0001` & `RES-0002`)! |
| `t6` | Returns **`HTTP 201 Created`** | Returns **`HTTP 201 Created`** | **Double-booking persisted** |

### Observed Output (`tools/race --urls http://localhost:5080,http://localhost:5081`)

- Before `btree_gist`:
  - `http://localhost:5080 -> HTTP 201 | {"reservationId":"RES-0002","roomId":"R7","status":"Confirmed",...}`
  - `http://localhost:5081 -> HTTP 201 | {"reservationId":"RES-0001","roomId":"R7","status":"Confirmed",...}`
  - `DB Confirmed rows: 2`

---

## 2. Why In-App Lock (`--race`) Fails Across Instances

- **Single-process `--race` (10 threads):** `threading.Lock()` lives inside one process's memory (`Confirmed: 1, Unavailable: 9`).
- **Two API processes (`5080` and `5081`):** Each OS process has its own independent `threading.Lock()` instance. Neither process sees the other's lock, so both pass the application-level `has_active_booking` check and commit conflicting rows.

---

## 3. Contention Measurements: `SELECT ... FOR UPDATE` vs. Optimistic Versioning

Measured directly against `hotel-booking-postgres`:

| Strategy | Setup | Measured Result | Notes |
| --- | --- | --- | --- |
| **Pessimistic (`SELECT ... FOR UPDATE`)** | Session 1 locks guard row `R7` for `250 ms`; Session 2 executes `SELECT ... FOR UPDATE` on `R7`. | **`FOR_UPDATE_WAIT_MS = 231.6 ms`** | Session 2 blocks holding a DB connection & worker thread idle until Session 1 commits or rolls back. |
| **Optimistic Versioning (`WHERE version = ?`)** | 4 concurrent threads race to increment `version` on guard row `R7` with retry loop. | **`OPTIMISTIC_TOTAL_MS = 184.0 ms`**, **`TOTAL_RETRIES = 6`** (`[1, 2, 0, 3]`) | Avoids lock waiting, but high contention causes wasted transaction rollbacks and retry loops. |

---

## 4. Fix Verification (`btree_gist` Exclusion Constraint)

After adding `no_overlapping_confirmed_bookings` (`EXCLUDE USING gist (room_id WITH =, daterange(check_in, check_out, '[)') WITH &&) WHERE (status = 'Confirmed')`) and mapping `ExclusionViolation` -> `BookingConflictError` -> `HTTP 409 Conflict`:
- Re-running `tools/race --urls http://localhost:5080,http://localhost:5081` yields **one `HTTP 201`** and **one `HTTP 409`**, with **`DB Confirmed rows: 1`**.
- Verified by automated tests `test_18` and `test_19`.
