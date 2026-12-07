# Hotel Booking — Capacity & Sizing Calculations (P07)

## Target Workload Assumptions

- **Property size (v1 seeded catalog -> medium-property growth):**
  - Seeded dev rooms: `R7` (Standard), `R8` (Deluxe); sizing assumes growth to **200 rooms** and **50,000 reservations/year** (~140 bookings/day average, 10x peak).
- **Read-to-Write Ratio:** **20 : 1** (guests browse/search availability repeatedly before booking or cancelling).
- **Daily Active Search Volume:** `100,000` searches/day -> average `~1.16 RPS`, peak factor `10x` -> **~12 RPS** (burst target **50 RPS**).
- **High-Availability Target (`> 1` API instance):** Minimum **2 stateless API instances** behind a load balancer (`API-1`, `API-2`) sharing one PostgreSQL primary (later scaled with Redis cache in P08 and read replica in P12).

---

## 1. Requests Per Second (RPS)

| Operation | Daily Volume | Average RPS | Peak Multiplier (10x) | Peak RPS (2 Instances) |
| --- | --- | --- | --- | --- |
| `GET /rooms/available` | 100,000 | 1.16 | 10x | ~12 RPS (~6 RPS/instance) |
| `POST /reservations` | 4,000 | 0.05 | 10x | ~0.5 RPS (flash sale burst: 20 RPS) |
| `DELETE /reservations/{id}` | 1,000 | 0.01 | 10x | ~0.1 RPS |
| **Total** | **105,000** | **1.22 RPS** | **10x** | **~12.6 RPS steady peak / 50 RPS burst** |

With `>1` API instance, **in-process locks (`threading.Lock`) only protect threads inside a single instance**—cross-instance double-bookings must be prevented at the shared PostgreSQL layer (addressed in P09).

---

## 2. Storage Calculations

| Table | Estimated Row Size (incl. tuple header & indexes) | Rows / Year | Annual Storage | 5-Year Storage (+30% WAL/overhead) |
| --- | --- | --- | --- | --- |
| `rooms` | ~256 bytes | 200 | ~51 KB | ~66 KB |
| `reservations` | ~512 bytes | 50,000 | ~25.6 MB | ~166 MB |
| `idempotency_keys` (P11) | ~512 bytes | 50,000 | ~25.6 MB | ~166 MB |
| **Total DB Working Set** | — | — | **~51 MB/yr** | **~332 MB (5 yr)** |

Even with 5 years of reservations and index bloat, the entire active dataset fits comfortably inside shared PostgreSQL RAM (`shared_buffers`), meaning latency is dominated by round-trips, lock contention, and slow external side effects (email).

---

## 3. Network Bandwidth Calculations

| Endpoint | Avg Request Size | Avg Response Size | Peak RPS | Peak Bandwidth |
| --- | --- | --- | --- | --- |
| `GET /rooms/available` | ~300 B | ~1.2 KB (JSON room list) | 12 RPS | `12 * 1.5 KB = ~18 KB/s` (`~144 Kbps`) |
| `POST /reservations` | ~450 B | ~550 B | 2 RPS | `2 * 1.0 KB = ~2 KB/s` (`~16 Kbps`) |
| `DELETE /reservations/{id}` | ~250 B | ~150 B | 0.5 RPS | `~0.2 KB/s` |
| **Burst (50 RPS search)** | — | ~1.2 KB | 50 RPS | **~75 KB/s (~0.6 Mbps)** |

Network bandwidth is negligible (< 1 Mbps even during bursts), so **database round-trips per search** (`N` queries under load) and **synchronous external I/O** (email sending) are the real bottlenecks.
