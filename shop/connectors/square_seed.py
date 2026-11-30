"""Fill a Square SANDBOX account with grocery products, stock and a few days of sales.

    python -m shop.connectors.square_seed            # 20 products, ~60 test sales

Only works with SQUARE_ENV=sandbox (it refuses to run on a real shop).
"""
import os
import random
import uuid
from datetime import datetime, timezone

from shop.connectors.square import SquareClient, SquareError

PRODUCTS = [
    # name, variation, category, price £, starting stock
    ("Basmati Rice", "5kg", "Rice & Flour", 12.99, 30),
    ("Chapati Atta", "10kg", "Rice & Flour", 9.99, 20),
    ("Red Lentils", "2kg", "Rice & Flour", 4.99, 25),
    ("Turmeric Powder", "400g", "Spices", 2.49, 30),
    ("Garam Masala", "100g", "Spices", 1.69, 40),
    ("Sunflower Oil", "5L", "Grocery", 10.99, 15),
    ("Mustard Oil", "1L", "Grocery", 3.99, 20),
    ("Chopped Tomatoes", "400g", "Grocery", 0.79, 60),
    ("Tea Bags", "240", "Grocery", 4.99, 20),
    ("Whole Milk", "2pt", "Dairy & Chilled", 1.45, 40),
    ("Natural Yoghurt", "1kg", "Dairy & Chilled", 2.19, 15),
    ("Paneer", "400g", "Dairy & Chilled", 3.79, 12),
    ("Eggs Free Range", "12", "Dairy & Chilled", 3.49, 20),
    ("Chicken Breast", "1kg", "Meat & Fish", 7.99, 10),
    ("White Bread", "800g", "Bakery", 1.39, 25),
    ("Naan", "4pk", "Bakery", 1.59, 20),
    ("Onions", "3kg", "Fruit & Veg", 2.99, 20),
    ("Fresh Coriander", "Bunch", "Fruit & Veg", 0.79, 30),
    ("Cola", "2L", "Drinks", 2.19, 40),
    ("Mango Lassi", "1L", "Drinks", 2.29, 15),
]


def key():
    return str(uuid.uuid4())


def seed(n_sales: int = 60):
    if os.environ.get("SQUARE_ENV", "sandbox").lower() != "sandbox":
        raise SystemExit("Refusing to seed: SQUARE_ENV is not 'sandbox'.")
    c = SquareClient()
    loc = next(l for l in c.list_locations() if l.get("status") == "ACTIVE")
    loc_id, cur = loc["id"], loc.get("currency", "GBP")
    print(f"Location {loc.get('name')} ({loc_id}), currency {cur}")

    # 1. catalog: categories + items with one variation each
    objects = []
    for cat in sorted({p[2] for p in PRODUCTS}):
        objects.append({"type": "CATEGORY", "id": f"#cat-{cat}", "category_data": {"name": cat}})
    for i, (name, var, cat, price, _) in enumerate(PRODUCTS):
        objects.append({
            "type": "ITEM", "id": f"#item-{i}",
            "item_data": {
                "name": name,
                "categories": [{"id": f"#cat-{cat}"}],
                "reporting_category": {"id": f"#cat-{cat}"},
                "variations": [{
                    "type": "ITEM_VARIATION", "id": f"#var-{i}",
                    "item_variation_data": {
                        "name": var, "pricing_type": "FIXED_PRICING",
                        "price_money": {"amount": round(price * 100), "currency": cur},
                        "track_inventory": True,
                    },
                }],
            },
        })
    r = c._call("POST", "/v2/catalog/batch-upsert", {"idempotency_key": key(), "batches": [{"objects": objects}]})
    ids = {m["client_object_id"]: m["object_id"] for m in r.get("id_mappings", [])}
    var_ids = [ids[f"#var-{i}"] for i in range(len(PRODUCTS))]
    print(f"✅ Created {len(PRODUCTS)} products")

    # 2. starting stock
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    changes = [{
        "type": "PHYSICAL_COUNT",
        "physical_count": {"catalog_object_id": v, "state": "IN_STOCK", "location_id": loc_id,
                           "quantity": str(PRODUCTS[i][4]), "occurred_at": now},
    } for i, v in enumerate(var_ids)]
    c._call("POST", "/v2/inventory/changes/batch-create", {"idempotency_key": key(), "changes": changes})
    print("✅ Set starting stock")

    # 3. test sales: create an order, then pay it (cash or test card)
    weights = [6, 3, 4, 3, 3, 4, 3, 8, 3, 18, 5, 4, 8, 6, 12, 6, 7, 9, 8, 3]
    done = 0
    for _ in range(n_sales):
        picks = random.choices(range(len(PRODUCTS)), weights=weights, k=random.randint(1, 4))
        lines = {}
        for p in picks:
            lines[p] = lines.get(p, 0) + 1
        order = c._call("POST", "/v2/orders", {
            "idempotency_key": key(),
            "order": {"location_id": loc_id,
                      "line_items": [{"catalog_object_id": var_ids[p], "quantity": str(q)} for p, q in lines.items()]},
        })["order"]
        total = order["total_money"]
        body = {"idempotency_key": key(), "amount_money": total, "order_id": order["id"], "location_id": loc_id}
        if random.random() < 0.3:
            body.update(source_id="CASH", cash_details={"buyer_supplied_money": total})
        else:
            body.update(source_id="cnon:card-nonce-ok")  # Square sandbox test card
        try:
            c._call("POST", "/v2/payments", body)
            done += 1
        except SquareError as e:
            print("⚠️ payment failed:", e)
            break
    print(f"✅ Created {done} test sales. Now run: python -m shop.sync --days 7")


if __name__ == "__main__":
    seed()
