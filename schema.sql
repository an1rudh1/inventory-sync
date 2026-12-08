-- Inventory Table

CREATE TABLE IF NOT EXISTS inventory (
    sku TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity >= 0),
    last_updated TEXT NOT NULL
);

-- One row for every row of the CSV, so we can account for all 500.
CREATE TABLE IF NOT EXISTS import_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id        TEXT NOT NULL,
    source_row      INTEGER NOT NULL,
    raw_sku         TEXT,
    raw_name        TEXT,
    raw_quantity    TEXT,
    outcome         TEXT NOT NULL CHECK (outcome IN ('UNCHANGED', 'CORRECTED', 'MERGED', 'REJECTED')),
    reason_code     TEXT,
    reason_detail   TEXT,
    final_sku       TEXT,
    merged_into_sku TEXT
);

-- ORDERS TABLE

CREATE TABLE IF NOT EXISTS orders (
    order_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key TEXT NOT NULL UNIQUE,
    buyer_id        TEXT NOT NULL,
    sku             TEXT NOT NULL,
    quantity        INTEGER NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('CONFIRMED', 'REJECTED_INSUFFICIENT_STOCK', 'SYNC_FAILED')),
    reason          TEXT,
    created_at      TEXT NOT NULL
);