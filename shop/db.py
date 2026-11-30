"""Database schema shared by every data source (sample data, Square, CSV, ...).

Connectors only have to fill these tables; analytics never needs to know
which till the data came from.
"""
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "shop.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    product_id          INTEGER PRIMARY KEY,
    name                TEXT NOT NULL,
    category            TEXT,
    unit_cost           REAL,             -- what the shop pays (NULL = unknown)
    unit_price          REAL,             -- normal selling price
    shelf_life_days     INTEGER,
    delivery_every_days INTEGER DEFAULT 7,
    supplier            TEXT,
    external_id         TEXT UNIQUE,      -- id in the till system (e.g. Square variation id)
    barcode             TEXT
);
CREATE TABLE IF NOT EXISTS promotions (
    promo_id     INTEGER PRIMARY KEY,
    product_id   INTEGER,
    start_date   TEXT,
    end_date     TEXT,
    discount_pct REAL,
    name         TEXT,                -- e.g. Square discount name ("Meal deal")
    external_id  TEXT UNIQUE          -- set when the promotion was read from the till
);
-- Deliveries with expiry dates (entered at delivery check-in; tills don't track these)
CREATE TABLE IF NOT EXISTS stock_batches (
    batch_id      INTEGER PRIMARY KEY,
    product_id    INTEGER,
    received_date TEXT,
    expiry_date   TEXT,
    qty_received  INTEGER,
    qty_remaining INTEGER,
    unit_cost     REAL
);
-- Current stock on hand as reported by the till
CREATE TABLE IF NOT EXISTS stock_levels (
    product_id INTEGER PRIMARY KEY,
    qty        REAL,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS sales (
    sale_id          INTEGER PRIMARY KEY,
    ts               TEXT,          -- local shop time, 'YYYY-MM-DD HH:MM:SS'
    receipt_id       TEXT,
    product_id       INTEGER,
    qty              REAL,          -- negative = refund / return
    unit_price       REAL,          -- price actually paid per unit (after discounts)
    payment_method   TEXT,          -- card / cash / other
    promo_id         INTEGER,
    external_line_id TEXT UNIQUE,
    promo_key        TEXT,          -- till discount applied to this line (used to build promotions)
    promo_pct        REAL           -- % off the normal price on this line
);
CREATE TABLE IF NOT EXISTS waste (
    waste_id   INTEGER PRIMARY KEY,
    date       TEXT,
    product_id INTEGER,
    batch_id   INTEGER UNIQUE,
    qty        INTEGER,
    cost_value REAL,
    reason     TEXT
);
CREATE TABLE IF NOT EXISTS sync_state (
    source     TEXT PRIMARY KEY,
    last_sync  TEXT
);
"""


# Columns added after the first version. Older shop.db files get them on connect.
NEW_COLUMNS = {
    "promotions": {"name": "TEXT", "external_id": "TEXT"},
    "sales": {"promo_key": "TEXT", "promo_pct": "REAL"},
}


def _upgrade(con: sqlite3.Connection) -> None:
    for table, cols in NEW_COLUMNS.items():
        have = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
        for col, kind in cols.items():
            if col not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
    # SQLite can't add a UNIQUE column, so the uniqueness comes from an index
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS promotions_external_id ON promotions(external_id)")
    con.commit()


def connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA)
    _upgrade(con)
    return con
