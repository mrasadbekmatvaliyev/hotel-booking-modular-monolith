-- Hotel Booking PostgreSQL Schema & Seed (P07–P12)

CREATE EXTENSION IF NOT EXISTS btree_gist;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'replicator') THEN
        CREATE ROLE replicator WITH REPLICATION LOGIN PASSWORD 'replicator';
    END IF;
END
$$;

SELECT pg_create_physical_replication_slot('replica_slot', true, false)
WHERE NOT EXISTS (
    SELECT 1 FROM pg_replication_slots WHERE slot_name = 'replica_slot'
);

CREATE SEQUENCE IF NOT EXISTS reservation_id_seq START 1;

CREATE TABLE IF NOT EXISTS rooms (
    room_id TEXT PRIMARY KEY,
    room_type TEXT NOT NULL,
    max_guests INTEGER NOT NULL DEFAULT 1,
    nightly_rate INTEGER NOT NULL DEFAULT 100
);

CREATE TABLE IF NOT EXISTS reservations (
    reservation_id TEXT PRIMARY KEY,
    room_id TEXT NOT NULL REFERENCES rooms(room_id),
    check_in DATE NOT NULL,
    check_out DATE NOT NULL,
    guest_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('Confirmed', 'Cancelled')),
    payment_tx_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (check_out > check_in),
    CONSTRAINT no_overlapping_confirmed_bookings
        EXCLUDE USING gist (
            room_id WITH =,
            daterange(check_in, check_out, '[)') WITH &&
        )
        WHERE (status = 'Confirmed')
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    key TEXT PRIMARY KEY,
    request_hash TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_body JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_reservations_room_dates
    ON reservations (room_id, check_in, check_out)
    WHERE status = 'Confirmed';

INSERT INTO rooms (room_id, room_type, max_guests, nightly_rate)
VALUES
    ('R7', 'Standard', 1, 100),
    ('R8', 'Deluxe', 1, 150)
ON CONFLICT (room_id) DO NOTHING;
