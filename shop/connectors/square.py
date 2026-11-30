"""Square connector: copies products, stock levels and sales from Square into shop.db.

Setup (once):
    export SQUARE_ACCESS_TOKEN="EAAA..."      # from developer.squareup.com → your app → Credentials
    export SQUARE_ENV="sandbox"               # or "production" for a real shop
    export SQUARE_LOCATION_ID="L..."          # optional; default = all locations

Run:
    python -m shop.sync --days 90

Refunds/returns are saved as negative sales lines. Item discounts and automatic
pricing rules (e.g. "Meal deal") become promotions, so the Promotions tab can
judge them.

Square does not record expiry dates or (reliably) cost prices:
  * expiry dates come from our Delivery check-in screen
  * cost prices come from Square vendor information when set; otherwise we estimate
    cost as 70% of the selling price and say so.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import shop.config  # noqa: F401  (loads the private .env file)

BASE_URLS = {
    "sandbox": "https://connect.squareupsandbox.com",
    "production": "https://connect.squareup.com",
}
SQUARE_VERSION = os.environ.get("SQUARE_VERSION", "2026-08-19")
SHOP_TZ = ZoneInfo(os.environ.get("SHOP_TIMEZONE", "Europe/London"))
ESTIMATED_COST_RATIO = 0.70


class SquareError(RuntimeError):
    pass


# --------------------------------------------------------------------------- HTTP client
class SquareClient:
    def __init__(self, token: str | None = None, env: str | None = None):
        self.token = token or os.environ.get("SQUARE_ACCESS_TOKEN")
        if not self.token:
            raise SquareError("SQUARE_ACCESS_TOKEN is not set. See README → Connect Square.")
        env = (env or os.environ.get("SQUARE_ENV", "sandbox")).lower()
        if env not in BASE_URLS:
            raise SquareError("SQUARE_ENV must be 'sandbox' or 'production'")
        self.base = BASE_URLS[env]

    def _call(self, method: str, path: str, body: dict | None = None, params: dict | None = None) -> dict:
        url = self.base + path
        if params:
            url += "?" + "&".join(f"{k}={v}" for k, v in params.items() if v is not None)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Square-Version", SQUARE_VERSION)
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30, context=shop.config.ssl_context()) as resp:
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")
            raise SquareError(f"Square API {e.code} on {path}: {detail}") from None

    # -- endpoints (all paginated with cursor)
    def list_locations(self) -> list[dict]:
        return self._call("GET", "/v2/locations").get("locations", [])

    def list_catalog(self) -> list[dict]:
        objects, cursor = [], None
        while True:
            r = self._call("GET", "/v2/catalog/list", params={"types": "ITEM,CATEGORY", "cursor": cursor})
            objects += r.get("objects", [])
            cursor = r.get("cursor")
            if not cursor:
                return objects

    def inventory_counts(self, variation_ids: list[str], location_ids: list[str] | None) -> list[dict]:
        counts = []
        for i in range(0, len(variation_ids), 500):
            cursor = None
            while True:
                body = {"catalog_object_ids": variation_ids[i : i + 500], "states": ["IN_STOCK"]}
                if location_ids:
                    body["location_ids"] = location_ids
                if cursor:
                    body["cursor"] = cursor
                r = self._call("POST", "/v2/inventory/counts/batch-retrieve", body)
                counts += r.get("counts", [])
                cursor = r.get("cursor")
                if not cursor:
                    break
        return counts

    def completed_orders(self, location_ids: list[str], since: datetime, until: datetime) -> list[dict]:
        orders, cursor = [], None
        while True:
            body = {
                "location_ids": location_ids[:10],
                "limit": 500,
                "query": {
                    "filter": {
                        "state_filter": {"states": ["COMPLETED"]},
                        "date_time_filter": {
                            "closed_at": {"start_at": _rfc3339(since), "end_at": _rfc3339(until)}
                        },
                    },
                    "sort": {"sort_field": "CLOSED_AT", "sort_order": "ASC"},
                },
            }
            if cursor:
                body["cursor"] = cursor
            r = self._call("POST", "/v2/orders/search", body)
            orders += r.get("orders", [])
            cursor = r.get("cursor")
            if not cursor:
                return orders


# --------------------------------------------------------------------------- mapping (pure functions, unit-tested)
def _rfc3339(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _money(m: dict | None) -> float | None:
    return None if not m or m.get("amount") is None else m["amount"] / 100


def map_catalog(objects: list[dict]) -> list[dict]:
    """Square ITEM objects → one product row per variation (a variation is what gets scanned)."""
    categories = {o["id"]: o.get("category_data", {}).get("name") for o in objects if o.get("type") == "CATEGORY"}
    rows = []
    for o in objects:
        if o.get("type") != "ITEM" or o.get("is_deleted"):
            continue
        item = o.get("item_data", {})
        cat_id = (item.get("reporting_category") or {}).get("id") or next(
            (c.get("id") for c in item.get("categories", [])), None
        ) or item.get("category_id")
        for v in item.get("variations", []):
            vd = v.get("item_variation_data", {})
            price = _money(vd.get("price_money"))
            vendor = (vd.get("vendor_information") or [{}])[0]
            cost = _money(vendor.get("unit_cost_money")) or _money(vd.get("default_unit_cost"))
            var_name = vd.get("name")
            name = item.get("name", "?")
            if var_name and var_name.lower() not in ("regular", "", name.lower()):
                name = f"{name} {var_name}"
            rows.append(
                {
                    "external_id": v["id"],
                    "name": name,
                    "category": categories.get(cat_id) or "Uncategorised",
                    "unit_price": price,
                    "unit_cost": cost,
                    "cost_estimated": cost is None and price is not None,
                    "barcode": vd.get("upc") or vd.get("sku"),
                }
            )
    return rows


def _payment_method(order: dict) -> str:
    tenders = order.get("tenders") or []
    if not tenders:
        return "other"
    main = max(tenders, key=lambda t: (t.get("amount_money") or {}).get("amount", 0))
    return {"CARD": "card", "CASH": "cash"}.get(main.get("type"), "other")


def _line_discount(order_discounts: dict, li: dict) -> tuple[str | None, str | None]:
    """Which product promotion (if any) was applied to this line: (key, name).

    Basket-wide discounts (e.g. a staff 10% on the whole order) are not product
    promotions, so only item discounts and automatic pricing rules count.
    """
    for applied in li.get("applied_discounts") or []:
        d = order_discounts.get(applied.get("discount_uid"), {})
        if d.get("scope") == "ORDER" and not d.get("pricing_rule_id"):
            continue
        key = d.get("pricing_rule_id") or d.get("catalog_object_id") or d.get("name")
        if key:
            return key, d.get("name") or "Square discount"
    return None, None


def map_orders(orders: list[dict]) -> list[dict]:
    """Square COMPLETED orders → one sales row per line item, in shop-local time.

    Returns (refunds) become rows with a negative quantity, so every total
    in ShelfWise automatically nets them off.
    """
    rows = []
    for o in orders:
        closed = o.get("closed_at") or o.get("created_at")
        ts = datetime.fromisoformat(closed.replace("Z", "+00:00")).astimezone(SHOP_TZ)
        stamp = ts.strftime("%Y-%m-%d %H:%M:%S")
        pay = _payment_method(o)
        discounts = {d.get("uid"): d for d in o.get("discounts") or []}
        for li in o.get("line_items", []):
            qty = float(li.get("quantity", "1"))
            if qty == 0:
                continue
            total = _money(li.get("total_money"))
            base = _money(li.get("base_price_money"))
            if total is None:
                total = (base or 0) * qty
            promo_key, promo_name = _line_discount(discounts, li)
            promo_pct = None
            if promo_key and base:
                promo_pct = round((1 - total / (base * qty)) * 100, 1)
            rows.append(
                {
                    "external_line_id": li.get("uid") and f"{o['id']}:{li['uid']}",
                    "receipt_id": o["id"],
                    "variation_id": li.get("catalog_object_id"),
                    "name": li.get("name", "Custom amount"),
                    "ts": stamp,
                    "qty": qty,
                    "unit_price": round(total / qty, 4),
                    "payment_method": pay,
                    "promo_key": promo_key,
                    "promo_name": promo_name,
                    "promo_pct": promo_pct,
                }
            )
        for ret in o.get("returns") or []:
            for li in ret.get("return_line_items") or []:
                qty = float(li.get("quantity", "1"))
                if qty == 0:
                    continue
                total = _money(li.get("total_money"))
                if total is None:
                    total = (_money(li.get("base_price_money")) or 0) * qty
                rows.append(
                    {
                        "external_line_id": li.get("uid") and f"{o['id']}:return:{li['uid']}",
                        "receipt_id": o["id"],
                        "variation_id": li.get("catalog_object_id"),
                        "name": li.get("name", "Custom amount"),
                        "ts": stamp,
                        "qty": -qty,
                        "unit_price": round(total / qty, 4),
                        # money goes back the way it was paid; looked up from the original sale
                        "payment_method": pay if o.get("tenders") else None,
                        "refund_of": ret.get("source_order_id"),
                        "promo_key": None,
                        "promo_name": None,
                        "promo_pct": None,
                    }
                )
    return rows


# --------------------------------------------------------------------------- write to shop.db
def upsert_products(con, rows: list[dict]) -> dict[str, int]:
    for r in rows:
        cost = r["unit_cost"]
        if cost is None and r["unit_price"] is not None:
            cost = round(r["unit_price"] * ESTIMATED_COST_RATIO, 2)
        con.execute(
            """INSERT INTO products (name, category, unit_cost, unit_price, external_id, barcode)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(external_id) DO UPDATE SET
                 name=excluded.name, category=excluded.category, unit_price=excluded.unit_price,
                 unit_cost=excluded.unit_cost, barcode=excluded.barcode""",
            (r["name"], r["category"], cost, r["unit_price"], r["external_id"], r["barcode"]),
        )
    return dict(con.execute("SELECT external_id, product_id FROM products WHERE external_id IS NOT NULL"))


def write_stock_levels(con, counts: list[dict], id_map: dict[str, int]) -> int:
    totals: dict[int, float] = {}
    for c in counts:
        pid = id_map.get(c.get("catalog_object_id"))
        if pid is not None and c.get("state") == "IN_STOCK":
            totals[pid] = totals.get(pid, 0) + float(c.get("quantity", 0))
    now = datetime.now(SHOP_TZ).isoformat(timespec="seconds")
    con.executemany(
        """INSERT INTO stock_levels (product_id, qty, updated_at) VALUES (?,?,?)
           ON CONFLICT(product_id) DO UPDATE SET qty=excluded.qty, updated_at=excluded.updated_at""",
        [(pid, q, now) for pid, q in totals.items()],
    )
    return len(totals)


def write_sales(con, rows: list[dict], id_map: dict[str, int]) -> int:
    before = con.execute("SELECT COUNT(*) FROM sales").fetchone()[0]
    promo_names: dict[str, str] = {}
    for r in rows:
        pid = id_map.get(r["variation_id"])
        if pid is None:  # custom amount / deleted item → keep it under a placeholder product
            con.execute(
                "INSERT OR IGNORE INTO products (name, category, external_id) VALUES (?,?,?)",
                (r["name"], "Other", f"custom:{r['name']}"),
            )
            pid = con.execute("SELECT product_id FROM products WHERE external_id=?", (f"custom:{r['name']}",)).fetchone()[0]
        pay = r["payment_method"]
        if pay is None:  # refund: same method as the original sale (cash back from the till, or card)
            row = con.execute("SELECT payment_method FROM sales WHERE receipt_id=? LIMIT 1",
                              (r.get("refund_of"),)).fetchone()
            pay = row[0] if row else "other"
        con.execute(
            """INSERT OR IGNORE INTO sales (ts, receipt_id, product_id, qty, unit_price, payment_method,
                                            external_line_id, promo_key, promo_pct)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (r["ts"], r["receipt_id"], pid, r["qty"], r["unit_price"], pay, r["external_line_id"],
             r.get("promo_key"), r.get("promo_pct")),
        )
        if r.get("promo_key"):
            promo_names[r["promo_key"]] = r["promo_name"]
    rebuild_promotions(con, promo_names)
    return con.execute("SELECT COUNT(*) FROM sales").fetchone()[0] - before


PROMO_GAP_DAYS = 7  # a discount unused for more than a week = the next promotion is a separate one


def rebuild_promotions(con, names: dict[str, str] | None = None) -> int:
    """Turn discounted sales lines into promotion periods (one per product, discount and run of dates).

    Built from the whole sales table, so re-syncing or syncing a shorter window
    never cuts a promotion short.
    """
    names = names or {}
    rows = con.execute(
        """SELECT s.product_id, s.promo_key, date(s.ts) d, AVG(s.promo_pct), p.external_id
           FROM sales s JOIN products p USING(product_id)
           WHERE s.promo_key IS NOT NULL AND s.qty > 0
           GROUP BY s.product_id, s.promo_key, d ORDER BY s.product_id, s.promo_key, d"""
    ).fetchall()
    periods: list[dict] = []
    for pid, key, d, pct, ext in rows:
        day = datetime.fromisoformat(d).date()
        last = periods[-1] if periods else None
        if last and last["pid"] == pid and last["key"] == key and (day - last["end"]).days <= PROMO_GAP_DAYS:
            last["end"] = day
            last["pcts"].append(pct or 0)
        else:
            periods.append({"pid": pid, "key": key, "ext": ext, "start": day, "end": day, "pcts": [pct or 0]})

    for per in periods:
        ext_id = f"square:{per['key']}:{per['ext']}:{per['start']}"
        old_name = con.execute("SELECT name FROM promotions WHERE external_id=?", (ext_id,)).fetchone()
        con.execute(
            """INSERT INTO promotions (product_id, start_date, end_date, discount_pct, name, external_id)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(external_id) DO UPDATE SET end_date=excluded.end_date,
                 discount_pct=excluded.discount_pct, name=excluded.name""",
            (per["pid"], per["start"].isoformat(), per["end"].isoformat(),
             round(sum(per["pcts"]) / len(per["pcts"]), 1),
             names.get(per["key"]) or (old_name[0] if old_name else "Square discount"), ext_id),
        )
        promo_id = con.execute("SELECT promo_id FROM promotions WHERE external_id=?", (ext_id,)).fetchone()[0]
        con.execute(
            """UPDATE sales SET promo_id=? WHERE product_id=? AND promo_key=?
               AND date(ts) BETWEEN ? AND ?""",
            (promo_id, per["pid"], per["key"], per["start"].isoformat(), per["end"].isoformat()),
        )
    return len(periods)


def sync(con, client: SquareClient | None = None, days: int = 90) -> dict:
    """Full sync: catalog → stock levels → orders of the last `days` days."""
    client = client or SquareClient()
    loc = os.environ.get("SQUARE_LOCATION_ID")
    location_ids = [loc] if loc else [l["id"] for l in client.list_locations() if l.get("status") == "ACTIVE"]
    if not location_ids:
        raise SquareError("No active Square location found.")

    products = map_catalog(client.list_catalog())
    id_map = upsert_products(con, products)
    n_stock = write_stock_levels(con, client.inventory_counts(list(id_map.keys()), location_ids), id_map)

    until = datetime.now(timezone.utc)
    orders = client.completed_orders(location_ids, until - timedelta(days=days), until)
    n_sales = write_sales(con, map_orders(orders), id_map)

    con.execute(
        "INSERT INTO sync_state VALUES ('square', ?) ON CONFLICT(source) DO UPDATE SET last_sync=excluded.last_sync",
        (until.isoformat(timespec="seconds"),),
    )
    con.commit()
    return {
        "locations": len(location_ids),
        "products": len(products),
        "costs_estimated": sum(p["cost_estimated"] for p in products),
        "stock_levels": n_stock,
        "orders": len(orders),
        "new_sales_lines": n_sales,
        "promotions": con.execute("SELECT COUNT(*) FROM promotions WHERE external_id LIKE 'square:%'").fetchone()[0],
    }
