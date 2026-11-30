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
