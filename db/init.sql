-- Hotel Booking PostgreSQL Schema & Seed (P07)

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
    CHECK (check_out > check_in)
);

CREATE INDEX IF NOT EXISTS idx_reservations_room_dates
    ON reservations (room_id, check_in, check_out)
    WHERE status = 'Confirmed';

INSERT INTO rooms (room_id, room_type, max_guests, nightly_rate)
VALUES
    ('R7', 'Standard', 1, 100),
    ('R8', 'Deluxe', 1, 150)
ON CONFLICT (room_id) DO NOTHING;
