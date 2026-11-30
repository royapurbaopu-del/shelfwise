"""Tests for shop.analytics and shop.batches using a tiny hand-made shop.

Numbers are small on purpose so each expected value can be checked by hand.
"""
from datetime import date, timedelta

import pytest

from shop import analytics as a
from shop import db
from shop.batches import add_delivery, recompute_batches

TODAY = date(2026, 6, 10)


@pytest.fixture
def con(tmp_path):
    con = db.connect(tmp_path / "test.db")
    con.executemany(
        """INSERT INTO products (product_id, name, category, unit_cost, unit_price, delivery_every_days)
           VALUES (?,?,?,?,?,?)""",
        [(1, "Milk", "Dairy", 1.0, 2.0, 2), (2, "Rice", "Grocery", 5.0, 10.0, 7)],
    )
    # 14 days of sales: 1 milk (card) + 1 rice (cash) per day, separate receipts
    rows = []
    for ago in range(1, 15):
        ts = f"{TODAY - timedelta(days=ago)} 10:00:00"
        rows += [(ts, f"m{ago}", 1, 1, 2.0, "card"), (ts, f"r{ago}", 2, 1, 10.0, "cash")]
    con.executemany(
        "INSERT INTO sales (ts, receipt_id, product_id, qty, unit_price, payment_method) VALUES (?,?,?,?,?,?)", rows
    )
    con.executemany("INSERT INTO stock_levels VALUES (?,?,?)", [(1, 2, "x"), (2, 100, "x")])
    con.execute(
        """INSERT INTO stock_batches (product_id, received_date, expiry_date, qty_received, qty_remaining, unit_cost)
           VALUES (1, ?, ?, 5, 5, 1.0)""",
        (str(TODAY - timedelta(days=3)), str(TODAY)),
    )
    con.execute(
        "INSERT INTO waste (date, product_id, qty, cost_value, reason) VALUES (?, 1, 3, 3.0, 'expired')",
        (str(TODAY - timedelta(days=5)),),
    )
    con.commit()
    return con


def test_day_totals_splits_card_and_cash(con):
    t = a.day_totals(con, TODAY - timedelta(days=1))
    assert t["revenue"] == 12.0
    assert t["card"] == 2.0
    assert t["cash"] == 10.0
    assert t["transactions"] == 2


def test_expiring_soon_flags_last_day(con):
    df = a.expiring_soon(con, days=2, today=TODAY)
    assert list(df["name"]) == ["Milk"]
    row = df.iloc[0]
    assert row.days_left == 0
    assert row.value_at_risk == 5.0
    assert row.suggested_action.startswith("Last day")


def test_reorder_alerts_only_low_cover(con):
    # Milk: 2 on hand, sells 1/day, delivery every 2 days -> needs 3 days cover -> alert
    # Rice: 100 on hand -> fine
    df = a.reorder_alerts(con, today=TODAY)
    assert list(df["name"]) == ["Milk"]
    # order enough for 2+2 days (4 units) minus 2 on hand
    assert df.iloc[0].suggested_order == 2


def test_waste_report_sums_cost(con):
    df = a.waste_report(con, days=30, today=TODAY)
    assert df["cost_lost"].sum() == 3.0


def test_daily_summary_mentions_key_sections(con):
    msg = a.daily_summary(con, today=TODAY)
    assert "Sales: £12.00" in msg
    assert "Milk" in msg
    assert "Order soon" in msg


def test_recompute_batches_fefo_and_waste(tmp_path):
    """Sales come from the earliest-expiring delivery; unsold expired stock becomes waste."""
    con = db.connect(tmp_path / "fefo.db")
    con.execute("INSERT INTO products (product_id, name, unit_cost, unit_price) VALUES (1, 'Yoghurt', 1.0, 2.0)")
    d0 = TODAY - timedelta(days=5)
    early = add_delivery(con, 1, qty=4, expiry=TODAY - timedelta(days=1), received=d0)  # already expired
    late = add_delivery(con, 1, qty=4, expiry=TODAY + timedelta(days=5), received=d0)
    # 3 sold before the early batch expired
    con.execute("INSERT INTO sales (ts, product_id, qty, unit_price) VALUES (?, 1, 3, 2.0)", (f"{d0} 09:00:00",))
    con.commit()

    res = recompute_batches(con, today=TODAY)

    left = dict(con.execute("SELECT batch_id, qty_remaining FROM stock_batches").fetchall())
    assert left[late] == 4  # untouched: sales came from the earlier expiry first
    assert left[early] == 0  # 1 unsold unit moved to waste
    assert res["expired_batches_logged"] == 1
    assert con.execute("SELECT qty, cost_value FROM waste").fetchone() == (1, 1.0)
