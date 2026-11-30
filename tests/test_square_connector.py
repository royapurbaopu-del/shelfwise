"""Tests for the Square connector using fake Square API responses (no network needed).

Run:  python -m pytest -q
"""
from datetime import date, datetime, timedelta, timezone

import pytest

from shop import analytics, db
from shop.batches import add_delivery, recompute_batches
from shop.connectors import square

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


CATALOG = [
    {"type": "CATEGORY", "id": "CAT_DAIRY", "category_data": {"name": "Dairy & Chilled"}},
    {"type": "CATEGORY", "id": "CAT_RICE", "category_data": {"name": "Rice & Flour"}},
    {
        "type": "ITEM", "id": "ITEM_MILK",
        "item_data": {
            "name": "Whole Milk", "reporting_category": {"id": "CAT_DAIRY"},
            "variations": [{
                "type": "ITEM_VARIATION", "id": "VAR_MILK_2PT",
                "item_variation_data": {
                    "name": "2pt", "price_money": {"amount": 145, "currency": "GBP"}, "upc": "5000000000011",
                    "vendor_information": [{"unit_cost_money": {"amount": 85, "currency": "GBP"}}],
                },
            }],
        },
    },
    {
        "type": "ITEM", "id": "ITEM_RICE",
        "item_data": {
            "name": "Basmati Rice", "categories": [{"id": "CAT_RICE", "ordinal": 0}],
            "variations": [
                {"type": "ITEM_VARIATION", "id": "VAR_RICE_5", "item_variation_data": {
                    "name": "5kg", "price_money": {"amount": 1299, "currency": "GBP"}}},
                {"type": "ITEM_VARIATION", "id": "VAR_RICE_10", "item_variation_data": {
                    "name": "10kg", "price_money": {"amount": 2299, "currency": "GBP"}}},
            ],
        },
    },
    {"type": "ITEM", "id": "ITEM_OLD", "is_deleted": True, "item_data": {"name": "Old", "variations": []}},
]


def order(oid, closed, lines, tender="CARD"):
    total = sum(l["total_money"]["amount"] for l in lines)
    return {
        "id": oid, "state": "COMPLETED", "closed_at": iso(closed),
        "line_items": lines,
        "tenders": [{"type": tender, "amount_money": {"amount": total, "currency": "GBP"}}],
    }


def line(uid, var, qty, unit_pence, discount_pence=0):
    return {
        "uid": uid, "catalog_object_id": var, "quantity": str(qty), "name": var,
        "base_price_money": {"amount": unit_pence, "currency": "GBP"},
        "total_money": {"amount": unit_pence * qty - discount_pence, "currency": "GBP"},
    }


ORDERS = [
    order("ORD1", NOW - timedelta(days=1, hours=2), [line("a", "VAR_MILK_2PT", 3, 145), line("b", "VAR_RICE_5", 1, 1299, 200)]),
    order("ORD2", NOW - timedelta(days=1, hours=1), [line("a", "VAR_MILK_2PT", 2, 145)], tender="CASH"),
    order("ORD3", NOW - timedelta(days=3), [line("a", "VAR_MILK_2PT", 4, 145),
                                            {"uid": "c", "name": "Carrier bag", "quantity": "1",
                                             "total_money": {"amount": 10, "currency": "GBP"}}]),
]

COUNTS = [
    {"catalog_object_id": "VAR_MILK_2PT", "state": "IN_STOCK", "location_id": "L1", "quantity": "6"},
    {"catalog_object_id": "VAR_RICE_5", "state": "IN_STOCK", "location_id": "L1", "quantity": "40"},
]


class FakeClient:
    def list_locations(self):
        return [{"id": "L1", "status": "ACTIVE"}]

    def list_catalog(self):
        return CATALOG

    def inventory_counts(self, ids, locs):
        return [c for c in COUNTS if c["catalog_object_id"] in ids]

    def completed_orders(self, locs, since, until):
        return [o for o in ORDERS if since.isoformat() <= o["closed_at"].replace(".000Z", "+00:00")]


@pytest.fixture
def con(tmp_path):
    return db.connect(tmp_path / "test.db")


def test_map_catalog():
    rows = {r["external_id"]: r for r in square.map_catalog(CATALOG)}
    assert set(rows) == {"VAR_MILK_2PT", "VAR_RICE_5", "VAR_RICE_10"}
    milk = rows["VAR_MILK_2PT"]
    assert milk["name"] == "Whole Milk 2pt" and milk["category"] == "Dairy & Chilled"
    assert milk["unit_price"] == 1.45 and milk["unit_cost"] == 0.85 and milk["barcode"] == "5000000000011"
    assert rows["VAR_RICE_5"]["category"] == "Rice & Flour" and rows["VAR_RICE_5"]["cost_estimated"]


def test_map_orders_prices_and_payment():
    rows = square.map_orders(ORDERS)
    rice = next(r for r in rows if r["variation_id"] == "VAR_RICE_5")
    assert rice["unit_price"] == 10.99            # discount applied
    assert rice["payment_method"] == "card"
    assert any(r["payment_method"] == "cash" for r in rows)
    assert len(rows) == 5


def test_full_sync_and_analytics(con):
    res = square.sync(con, client=FakeClient(), days=30)
    assert res["orders"] == 3 and res["new_sales_lines"] == 5 and res["costs_estimated"] == 2
    # re-sync must not duplicate sales
    assert square.sync(con, client=FakeClient(), days=30)["new_sales_lines"] == 0

    assert con.execute("SELECT qty FROM stock_levels l JOIN products p USING(product_id) "
                       "WHERE p.external_id='VAR_MILK_2PT'").fetchone()[0] == 6
    # estimated cost = 70% of price
    assert con.execute("SELECT unit_cost FROM products WHERE external_id='VAR_RICE_5'").fetchone()[0] == 9.09

    totals = analytics.day_totals(con, date.today() - timedelta(days=1))
    assert round(totals["revenue"], 2) == round(5 * 1.45 + 10.99, 2)
    assert round(totals["cash"], 2) == 2.90
    msg = analytics.daily_summary(con)
    assert "Whole Milk 2pt" in msg


def test_delivery_checkin_expiry_and_waste(con):
    square.sync(con, client=FakeClient(), days=30)
    milk = con.execute("SELECT product_id FROM products WHERE external_id='VAR_MILK_2PT'").fetchone()[0]
    today = date.today()
    # old delivery: 12 received 5 days ago, expired yesterday; 9 sold since → 3 wasted
    old = add_delivery(con, milk, 12, today - timedelta(days=1), today - timedelta(days=5))
    # new delivery: expires in 2 days, nothing sold from it yet
    add_delivery(con, milk, 10, today + timedelta(days=2), today)
    res = recompute_batches(con)
    assert res["expired_batches_logged"] == 1
    assert con.execute("SELECT qty FROM waste WHERE batch_id=?", (old,)).fetchone()[0] == 3
    exp = analytics.expiring_soon(con, days=3)
    assert list(exp["qty"]) == [10]
    # running again must not double-count waste
    assert recompute_batches(con)["expired_batches_logged"] == 0


# ---------------------------------------------------------------- refunds and promotions
def refund_order(oid, closed, source, var, qty, unit_pence):
    """A Square return: a separate order whose `returns` point at the original order."""
    return {
        "id": oid, "state": "COMPLETED", "closed_at": iso(closed), "line_items": [],
        "returns": [{"uid": "r", "source_order_id": source, "return_line_items": [{
            "uid": "rl", "catalog_object_id": var, "quantity": str(qty), "name": var,
            "base_price_money": {"amount": unit_pence, "currency": "GBP"},
            "total_money": {"amount": unit_pence * qty, "currency": "GBP"},
        }]}],
    }


def promo_order(oid, closed, var, qty, unit_pence, pct, scope="LINE_ITEM", name="Milk deal"):
    off = round(unit_pence * qty * pct / 100)
    return {
        "id": oid, "state": "COMPLETED", "closed_at": iso(closed),
        "discounts": [{"uid": "d1", "name": name, "type": "FIXED_PERCENTAGE", "percentage": str(pct),
                       "catalog_object_id": f"DISC_{name}", "scope": scope}],
        "line_items": [{**line("a", var, qty, unit_pence, off), "applied_discounts": [{"discount_uid": "d1"}]}],
        "tenders": [{"type": "CARD", "amount_money": {"amount": unit_pence * qty - off}}],
    }


def test_refund_is_negative_and_uses_original_payment(con):
    # ORD2 was paid cash yesterday; 1 milk is returned an hour later
    refund = refund_order("RET1", NOW - timedelta(days=1), "ORD2", "VAR_MILK_2PT", 1, 145)
    client = FakeClient()
    client.completed_orders = lambda *a: ORDERS + [refund]
    square.sync(con, client=client, days=30)

    row = con.execute("SELECT qty, unit_price, payment_method FROM sales WHERE receipt_id='RET1'").fetchone()
    assert row == (-1, 1.45, "cash")
    totals = analytics.day_totals(con, date.today() - timedelta(days=1))
    assert round(totals["revenue"], 2) == round(4 * 1.45 + 10.99, 2)   # 5 milk − 1 returned
    assert round(totals["cash"], 2) == 1.45                            # 2.90 taken − 1.45 given back
    assert totals["refunds"] == 1.45 and totals["refund_items"] == 1
    assert totals["transactions"] == 2                                  # refund isn't a customer visit
    assert "Refunds: £1.45" in analytics.daily_summary(con)


def test_square_discounts_become_promotions(con):
    today = NOW.replace(hour=12)
    orders = [
        # 20% "Milk deal" on 3 days in a row, then again 3 weeks later → two separate promotions
        promo_order("P1", today - timedelta(days=30), "VAR_MILK_2PT", 2, 145, 20),
        promo_order("P2", today - timedelta(days=29), "VAR_MILK_2PT", 2, 145, 20),
        promo_order("P3", today - timedelta(days=28), "VAR_MILK_2PT", 1, 145, 20),
        promo_order("P4", today - timedelta(days=5), "VAR_MILK_2PT", 1, 145, 20),
        # a whole-basket staff discount is not a product promotion
        promo_order("P5", today - timedelta(days=2), "VAR_RICE_5", 1, 1299, 10, scope="ORDER", name="Staff"),
    ]
    client = FakeClient()
    client.completed_orders = lambda *a: orders
    res = square.sync(con, client=client, days=40)
    assert res["promotions"] == 2

    promos = con.execute("SELECT name, start_date, end_date, discount_pct FROM promotions ORDER BY start_date").fetchall()
    first = (today - timedelta(days=30)).astimezone(square.SHOP_TZ).date().isoformat()
    third = (today - timedelta(days=28)).astimezone(square.SHOP_TZ).date().isoformat()
    assert promos[0] == ("Milk deal", first, third, 20.0)
    # each discounted sale is linked to its promotion
    assert con.execute("SELECT COUNT(*) FROM sales WHERE promo_id IS NOT NULL").fetchone()[0] == 4

    # syncing again (or a shorter window) doesn't duplicate or shorten them
    client.completed_orders = lambda *a: orders[2:]
    square.sync(con, client=client, days=40)
    assert con.execute("SELECT COUNT(*) FROM promotions").fetchone()[0] == 2
    assert con.execute("SELECT start_date FROM promotions ORDER BY start_date").fetchone()[0] == first

    perf = analytics.promo_performance(con)
    assert list(perf["promotion"]) == ["Milk deal", "Milk deal"]
