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
    discount_pct REAL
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
    qty              REAL,
    unit_price       REAL,          -- price actually paid per unit (after discounts)
    payment_method   TEXT,          -- card / cash / other
    promo_id         INTEGER,
    external_line_id TEXT UNIQUE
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


def connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA)
    return con
