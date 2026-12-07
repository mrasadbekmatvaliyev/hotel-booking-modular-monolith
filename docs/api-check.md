# Hotel Booking — API & PostgreSQL Persistence Check (P07)

## Environment

- **Web API:** `http://localhost:5080` (`python3 main.py --port 5080`)
- **Database:** PostgreSQL 17 (`hotel-booking-postgres` via `docker-compose.yml`, port `5433`, DB `hotel_booking`)
- **Seeded rooms:** `R7` (`Standard`, 1 guest, $100), `R8` (`Deluxe`, 1 guest, $150)

## 7-Request Verification Sequence (Including Process Restart)

| # | Request | Status | Observed Behavior |
| --- | --- | --- | --- |
| 1 | `GET /openapi.yaml` | `200` | Returned OpenAPI 3.0.3 YAML specification |
| 2 | `GET /rooms/available?checkIn=2026-12-10&checkOut=2026-12-11&limit=10` | `200` | Returned both seeded rooms `R7` and `R8` |
| 3 | `POST /reservations` (`R7`, `2026-12-10`..`2026-12-11`, `Ada Lovelace`) | `201` | Created `RES-6697F281` (`Confirmed`, `tx=PAY-0001`) |
| 4 | `POST /reservations` (duplicate `R7`, `2026-12-10`..`2026-12-11`, `Grace Hopper`) | `409` | Rejected conflicting booking (`Room R7 is already booked`) |
| 5 | `GET /rooms/available?checkIn=2026-12-11&checkOut=2026-12-10` | `400` | Rejected inverted date range (`checkOut > checkIn`) |
| — | **Restarted API process** (`kill` + restart `main.py --port 5080`) | — | In-memory process state cleared; DB state retained |
| 6 | `GET /rooms/available?checkIn=2026-12-10&checkOut=2026-12-11` | `200` | Returned only `R8` — proving `RES-6697F281` persisted in PostgreSQL |
| 7 | `DELETE /reservations/RES-6697F281` | `204` | Cancelled reservation; DB row updated to `status = 'Cancelled'` |

## Automated Tests

- `python3 -m unittest discover -s hotel-booking/tests -v`: **15/15 green** (`test_01`–`test_15`).
- `python3 hotel-booking/main.py --demo --race`: both CLI modes pass.
