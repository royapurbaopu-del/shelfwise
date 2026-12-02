"""Generate 90 days of realistic sample data for a London grocery shop.

Creates data/shop.db (SQLite) with tables:
  products, sales, stock_batches, promotions, waste

Run:  python -m shop.generate_data
"""
import random
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np

from shop import db

DB_PATH = db.DB_PATH
DAYS = 90
SEED = 42

# name, category, unit_cost £, unit_price £, shelf_life_days, avg_daily_units, delivery_every_days
CATALOG = [
    # Rice, flour, lentils (long life)
    ("Basmati Rice 5kg", "Rice & Flour", 8.50, 12.99, 540, 6, 7),
    ("Basmati Rice 10kg", "Rice & Flour", 15.00, 22.99, 540, 3, 7),
    ("Chinigura Rice 1kg", "Rice & Flour", 2.80, 4.49, 365, 4, 7),
    ("Chapati Atta 10kg", "Rice & Flour", 6.20, 9.99, 270, 3, 7),
    ("Gram Flour 1kg", "Rice & Flour", 1.60, 2.79, 270, 3, 14),
    ("Red Lentils 2kg", "Rice & Flour", 2.90, 4.99, 365, 4, 14),
    ("Moong Dal 1kg", "Rice & Flour", 1.90, 3.29, 365, 2, 14),
    ("Chickpeas 1kg", "Rice & Flour", 1.70, 2.99, 365, 2, 14),
    # Spices
    ("Turmeric Powder 400g", "Spices", 1.40, 2.49, 365, 3, 14),
    ("Chilli Powder 400g", "Spices", 1.50, 2.69, 365, 3, 14),
    ("Cumin Seeds 400g", "Spices", 1.80, 3.19, 365, 2, 14),
    ("Garam Masala 100g", "Spices", 0.90, 1.69, 365, 3, 14),
    ("Coriander Powder 400g", "Spices", 1.30, 2.39, 365, 2, 14),
    ("Panch Phoron 100g", "Spices", 0.80, 1.49, 365, 1, 14),
    # Oil, tins, dry goods
    ("Sunflower Oil 5L", "Grocery", 7.20, 10.99, 365, 4, 7),
    ("Mustard Oil 1L", "Grocery", 2.40, 3.99, 365, 3, 7),
    ("Ghee 500g", "Grocery", 4.50, 7.49, 270, 2, 14),
    ("Chopped Tomatoes 400g", "Grocery", 0.35, 0.79, 540, 8, 7),
    ("Coconut Milk 400ml", "Grocery", 0.70, 1.29, 540, 4, 14),
    ("Tea Bags 240", "Grocery", 2.90, 4.99, 540, 3, 14),
    ("Sugar 2kg", "Grocery", 1.40, 2.29, 730, 4, 7),
    ("Instant Noodles 5pk", "Grocery", 1.10, 2.19, 270, 6, 7),
    ("Biscuits Family Pack", "Grocery", 0.90, 1.79, 180, 7, 7),
    ("Crisps Multipack", "Grocery", 1.20, 2.25, 120, 6, 7),
    # Drinks
    ("Cola 2L", "Drinks", 1.10, 2.19, 270, 8, 7),
    ("Mango Lassi 1L", "Drinks", 1.20, 2.29, 21, 3, 4),
    ("Water 6x500ml", "Drinks", 1.00, 1.99, 365, 6, 7),
    ("Orange Juice 1L", "Drinks", 0.90, 1.79, 14, 4, 4),
    ("Energy Drink 250ml", "Drinks", 0.55, 1.29, 365, 10, 7),
    # Dairy & chilled
    ("Whole Milk 2pt", "Dairy & Chilled", 0.85, 1.45, 8, 18, 2),
    ("Semi Skimmed Milk 4pt", "Dairy & Chilled", 1.20, 1.95, 8, 12, 2),
    ("Natural Yoghurt 1kg", "Dairy & Chilled", 1.20, 2.19, 14, 5, 3),
    ("Paneer 400g", "Dairy & Chilled", 2.10, 3.79, 21, 4, 4),
    ("Butter 250g", "Dairy & Chilled", 1.50, 2.49, 45, 5, 4),
    ("Cheddar 400g", "Dairy & Chilled", 2.20, 3.69, 40, 4, 4),
    ("Eggs 12 Free Range", "Dairy & Chilled", 2.10, 3.49, 21, 8, 3),
    ("Chicken Breast 1kg", "Meat & Fish", 4.80, 7.99, 5, 6, 2),
    ("Halal Lamb Mince 500g", "Meat & Fish", 3.60, 5.99, 4, 4, 2),
    ("Frozen Rohu Fish 1kg", "Meat & Fish", 4.20, 6.99, 270, 3, 7),
    ("Frozen Prawns 500g", "Meat & Fish", 3.80, 5.99, 270, 3, 7),
    # Bakery
    ("White Bread 800g", "Bakery", 0.70, 1.39, 5, 12, 1),
    ("Naan 4pk", "Bakery", 0.80, 1.59, 7, 6, 2),
    ("Paratha Frozen 20pk", "Bakery", 2.40, 4.29, 270, 3, 7),
    # Fruit & veg
    ("Onions 3kg", "Fruit & Veg", 1.60, 2.99, 30, 7, 3),
    ("Potatoes 2.5kg", "Fruit & Veg", 1.30, 2.49, 21, 6, 3),
    ("Tomatoes 1kg", "Fruit & Veg", 1.10, 1.99, 7, 6, 2),
    ("Green Chillies 200g", "Fruit & Veg", 0.45, 0.99, 7, 7, 2),
    ("Fresh Coriander Bunch", "Fruit & Veg", 0.30, 0.79, 4, 9, 1),
    ("Ginger 500g", "Fruit & Veg", 0.90, 1.79, 21, 4, 3),
    ("Garlic 500g", "Fruit & Veg", 1.10, 1.99, 30, 4, 3),
    ("Bananas 1kg", "Fruit & Veg", 0.60, 1.19, 6, 8, 2),
    ("Mangoes Box 6", "Fruit & Veg", 4.00, 7.99, 7, 2, 3),
    ("Aubergine 500g", "Fruit & Veg", 0.80, 1.59, 7, 3, 2),
    ("Okra 500g", "Fruit & Veg", 1.10, 2.29, 5, 3, 2),
    # Household
    ("Washing Up Liquid", "Household", 0.70, 1.49, 1095, 3, 14),
    ("Toilet Roll 9pk", "Household", 2.60, 4.49, 1095, 4, 7),
    ("Laundry Powder 2kg", "Household", 3.20, 5.49, 1095, 2, 14),
]

PROMOS = [
    # product name, start offset (days ago), length days, discount %
    ("Basmati Rice 5kg", 60, 7, 15),
    ("Cola 2L", 45, 14, 20),
    ("Mango Lassi 1L", 30, 7, 25),
    ("Paneer 400g", 20, 7, 10),
    ("Crisps Multipack", 12, 7, 30),
    ("Chicken Breast 1kg", 3, 7, 15),  # running now
]

# Promo uplift in demand per discount point (e.g. 20% off -> ~+50% demand)
UPLIFT_PER_PCT = 0.025
WEEKDAY_FACTOR = [0.9, 0.85, 0.9, 0.95, 1.15, 1.35, 1.1]  # Mon..Sun


def build(db_path: Path = DB_PATH, days: int = DAYS, seed: int = SEED) -> Path:
    rng = np.random.default_rng(seed)
    random.seed(seed)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    con = db.connect(db_path)
    cur = con.cursor()

    suppliers = {
        "Fruit & Veg": "Local Wholesale Market",
        "Meat & Fish": "Halal Meat Direct",
        "Bakery": "Bakery Supplier",
        "Dairy & Chilled": "Booker",
    }
    for i, (name, cat, cost, price, life, _, every) in enumerate(CATALOG, start=1):
        cur.execute(
            """INSERT INTO products (product_id, name, category, unit_cost, unit_price,
               shelf_life_days, delivery_every_days, supplier, external_id)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (i, name, cat, cost, price, life, every, suppliers.get(cat, "Cash & Carry"), f"sample-{i}"),
        )

    name_to_id = {c[0]: i for i, c in enumerate(CATALOG, start=1)}
    today = date.today()
    start = today - timedelta(days=days)

    promo_rows = []
    for pid, (pname, ago, length, pct) in enumerate(PROMOS, start=1):
        s = today - timedelta(days=ago)
        e = s + timedelta(days=length - 1)
        promo_rows.append((pid, name_to_id[pname], s, e, pct))
        cur.execute(
            "INSERT INTO promotions (promo_id, product_id, start_date, end_date, discount_pct) VALUES (?,?,?,?,?)",
            (pid, name_to_id[pname], s.isoformat(), e.isoformat(), pct),
        )

    def active_promo(product_id, d):
        for pid, prod, s, e, pct in promo_rows:
            if prod == product_id and s <= d <= e:
                return pid, pct
        return None, 0

    batches = {pid: [] for pid in name_to_id.values()}  # list of [batch_id, expiry, qty_left]
    batch_id = 0
    receipt_id = 0
    sale_rows, waste_rows = [], []

    for offset in range(days + 1):
        d = start + timedelta(days=offset)
        wf = WEEKDAY_FACTOR[d.weekday()]

        for pid, (name, cat, cost, price, life, avg, every) in enumerate(CATALOG, start=1):
            # Deliveries: order enough for the cycle plus a buffer (sometimes over-ordered)
            if offset % every == pid % every or offset == 0:
                on_hand = sum(b[2] for b in batches[pid])
                target = int(avg * (every + 2) * rng.uniform(1.0, 1.35))
                qty = max(0, target - on_hand)
                if qty > 0:
                    batch_id += 1
                    expiry = d + timedelta(days=int(life * rng.uniform(0.85, 1.0)))
                    batches[pid].append([batch_id, expiry, qty, d, qty])

            # Remove expired stock -> waste
            for b in batches[pid]:
                if b[1] < d and b[2] > 0:
                    waste_rows.append((d.isoformat(), pid, b[0], b[2], round(b[2] * cost, 2), "expired"))
                    b[2] = 0

            # Demand
            promo_id, pct = active_promo(pid, d)
            lam = avg * wf * (1 + UPLIFT_PER_PCT * pct)
            demand = int(rng.poisson(lam))
            sell_price = round(price * (1 - pct / 100), 2)
            # FIFO: earliest expiry first
            batches[pid].sort(key=lambda b: b[1])
            for _ in range(demand):
                avail = next((b for b in batches[pid] if b[2] > 0), None)
                if avail is None:
                    break  # stock-out
                avail[2] -= 1
                receipt_id += 1
                hour = int(rng.choice(range(7, 23), p=_hour_weights()))
                ts = datetime(d.year, d.month, d.day, hour, int(rng.integers(0, 60)))
                pay = "card" if rng.random() < 0.72 else "cash"
                sale_rows.append((ts.isoformat(sep=" "), receipt_id, pid, 1, sell_price, pay, promo_id))

    cur.executemany(
        "INSERT INTO sales (ts, receipt_id, product_id, qty, unit_price, payment_method, promo_id) VALUES (?,?,?,?,?,?,?)",
        sale_rows,
    )
    cur.executemany(
        "INSERT INTO waste (date, product_id, batch_id, qty, cost_value, reason) VALUES (?,?,?,?,?,?)",
        waste_rows,
    )
    for pid, blist in batches.items():
        cost = CATALOG[pid - 1][2]
        for bid, expiry, left, received, qty_received in blist:
            cur.execute(
                "INSERT INTO stock_batches (batch_id, product_id, received_date, expiry_date, qty_received, qty_remaining, unit_cost) VALUES (?,?,?,?,?,?,?)",
                (bid, pid, received.isoformat(), expiry.isoformat(), qty_received, left, cost),
            )
    cur.execute(
        """INSERT INTO stock_levels (product_id, qty, updated_at)
           SELECT product_id, SUM(qty_remaining), ? FROM stock_batches
           WHERE expiry_date >= ? GROUP BY product_id""",
        (datetime.now().isoformat(timespec="seconds"), today.isoformat()),
    )
    con.commit()
    con.close()
    return db_path


_HW = None


def _hour_weights():
    global _HW
    if _HW is None:
        w = np.array([2, 4, 5, 5, 6, 7, 6, 6, 8, 10, 11, 10, 8, 6, 4, 2], dtype=float)  # 07..22
        _HW = w / w.sum()
    return _HW


if __name__ == "__main__":
    path = build()
    con = sqlite3.connect(path)
    for t in ["products", "sales", "stock_batches", "promotions", "waste"]:
        print(f"{t:15s} {con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]:>7} rows")
    con.close()
    print(f"\nSample database created at {path}")
