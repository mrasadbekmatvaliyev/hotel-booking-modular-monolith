# Hotel Booking — Cache & Scale Experiment (P08)

## 1. Benchmark Comparison (`tools/measure`, 1,000 Searches)

Target query: `GET /rooms/available?checkIn=2026-12-20&checkOut=2026-12-21&limit=20`

| Configuration | Requests | Total Time (s) | Throughput (RPS) | DB Queries (`dbQueries`) | Cache Hits | Cache Misses |
| --- | --- | --- | --- | --- | --- | --- |
| **No Cache (`REDIS_URL=""`)** | 1,000 | `33.743 s` | `29.6 RPS` | **`2,000`** | `0` | `1,000` |
| **Redis Cache-Aside (`availability:v1:2026-12-20:2026-12-21`, 30s TTL)** | 1,000 | `3.066 s` | `326.1 RPS` | **`2`** | `999` | `1` |

- **Result:** Database query volume dropped by **99.9%** (`2,000 -> 2` DB queries) and throughput increased **11.0x** (`29.6 -> 326.1 RPS`).
- **Redis Ping Check:** `docker exec hotel-booking-redis redis-cli ping` -> `PONG`.

---

## 2. Stale Cache Reproduction (Before Version Invalidation)

With cache-aside enabled and write invalidation disabled (`invalidate_on_write=False`):

1. `GET /rooms/available?checkIn=2026-12-22&checkOut=2026-12-23` -> `['R7', 'R8']` (cache miss, populates `availability:v1:2026-12-22:2026-12-23` for 30s).
2. `POST /reservations` for `R7` -> **`201 Created`**.
3. `GET /rooms/available?checkIn=2026-12-22&checkOut=2026-12-23` -> still returns **`['R7', 'R8']`** (`cacheHits: 1` from stale Redis key).
4. Guest attempts to book `R7` based on stale search results -> `POST /reservations` returns **`409 Conflict`** because PostgreSQL remains the source of truth for availability checks.

### Fix: Versioned Key Invalidation

Every successful `POST /reservations` (`201`) and `DELETE /reservations/{id}` (`204`) atomically increments `availability:version` (`INCR availability:version`) in Redis. Subsequent searches immediately look up `availability:v{version+1}:{checkIn}:{checkOut}`, bypassing stale keys without expensive `KEYS`/`SCAN` wildcard deletes. Verified by `test_16` and `test_17`.

---

## 3. Hot-Key Scenario (`31 Dec–2 Jan`) & Next System Bottleneck

### Hot-Key Scenario (`2026-12-31` to `2027-01-02`)
- During New Year's Eve (`31 Dec–2 Jan`), virtually all search traffic converges on a single cache key: `availability:v{version}:2026-12-31:2027-01-02`.
- Meanwhile, high booking/cancellation churn on those same dates increments `availability:version` frequently, causing **cache stampedes (thundering herd)**: every invalidation forces dozens of concurrent searches to miss simultaneously and hit PostgreSQL at once.
- Furthermore, Redis single-shard CPU / network bandwidth on that single hot key becomes concentrated (even in a Redis Cluster, a single key hashes to a single slot/shard).

### Next System Bottlenecks (Addressing in P09–P12)
1. **Cross-instance write races (P09):** Redis caching protects reads, not concurrent writes across multiple API instances racing for the last room on `31 Dec–2 Jan` (`SELECT` + `INSERT` race).
2. **Synchronous notification I/O (P10):** Slow SMTP/SMS sending inside `POST /reservations` holds HTTP worker threads and DB/request latency hostage (`~1s` per booking).
3. **Database connection & read-replica scaling (P12):** Opening fresh connections without pooling and routing heavy read load through the primary DB limits horizontal read scaling.
