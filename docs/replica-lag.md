# P12 Replication Lag and Replica Failure Observations

## Topology
- **Primary:** `hotel-booking-postgres` (`localhost:5433`, `postgres:17-alpine`, `wal_level=replica`, `max_wal_senders=10`, `max_replication_slots=10`, `hot_standby=on`, physical replication slot `replica_slot`)
- **Streaming Read Replica:** `hotel-booking-postgres-replica` (`localhost:5434`, initialized via `pg_basebackup -R -S replica_slot`, `pg_is_in_recovery() = t`)

## 1. Replication Lag Measurements

| Scenario | Write Workload | Observed Byte Lag | Observed Replay / Visibility Lag |
| --- | --- | --- | --- |
| **At rest** | Idle (`pg_stat_replication`) | `0` bytes (`sent_lsn == replay_lsn`) | `1.339 ms` (`replay_lag`) |
| **Sequential commits** | 500 single-row `INSERT` commits in `1.440 s` | `0` bytes at 100-row checkpoints | `0.762 – 2.479 ms` (`replay_lag`); `5.097 ms` read-after-write visibility lag |
| **Heavy bulk write** | Single-transaction `INSERT` of 5,000 rows (`423.45 ms`) | `365,184` bytes (`~356.6 KiB`) immediately post-commit | `155.201 ms` (`replay_lag`); `432.08 ms` until all 5,000 rows visible on replica |

## 2. Stopping the Replica (`docker compose stop postgres-replica`)

### Mode A: Asynchronous Replication (Default, `synchronous_standby_names = ''`)
- **Primary write (`INSERT` + `COMMIT`):** Succeeded immediately in `17.29 ms` (`STOP-ASYNC-1`). Primary does not wait for the stopped replica.
- **Direct replica read:** Failed immediately with `psycopg.OperationalError` (connection refused on port `5434`).
- **Recovery after `docker compose start postgres-replica`:** Primary retained unshipped WAL via `replica_slot`; replica reconnected and caught up automatically (`STOP-ASYNC-1` visible).

### Mode B: Synchronous Replication (`synchronous_standby_names = '*'`)
- **Primary write (`INSERT` + `COMMIT`):** Local WAL write occurred, then the client `COMMIT` **blocked indefinitely** (`blocked at 1,500 ms`).
- **Observed wait state in `pg_stat_activity`:** `wait_event_type = 'IPC'`, `wait_event = 'SyncRep'`, `state = 'active'`.
- **Unblocking & recovery:** Resetting `synchronous_standby_names` + `pg_reload_conf()` and cancelling the `SyncRep` wait (`pg_cancel_backend`) returned a warning to the client while keeping the locally committed WAL (`STOP-SYNC-1`), which replicated as soon as `postgres-replica` restarted.
- **Takeaway:** Synchronous single-standby replication turns a replica outage into a **total write outage** on the primary. Keeping asynchronous replication + `ReadYourWrites` cookie routing preserves write availability while eliminating stale read-your-writes for the booking guest.
