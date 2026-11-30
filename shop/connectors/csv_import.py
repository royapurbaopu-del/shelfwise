"""CSV connector: import products and sales exported from any till.

Most tills (Epos Now, ICRTouch, SumUp, Zettle, ...) can export a spreadsheet.
The owner saves it as CSV and imports it here. Column names are matched
loosely ("Item", "Product name" and "Product" all work), so small
differences between tills don't matter. See data/templates/ for examples.

    python -m shop.connectors.csv_import --products products.csv --sales sales.csv

Re-importing the same file is safe: sales already imported are skipped.
Refunds are recognised by a negative quantity or amount, or a "Type" column
saying Refund/Return, and saved as negative sales so totals are net.
"""
from __future__ import annotations

import argparse
import hashlib
from datetime import datetime

import pandas as pd

from shop import db

# Our column name -> other names tills commonly use (all compared in lowercase)
PRODUCT_COLUMNS = {
    "name": ["name", "product", "product name", "item", "item name", "description"],
    "category": ["category", "department", "group"],
    "unit_cost": ["unit_cost", "cost", "cost price", "unit cost", "buy price"],
    "unit_price": ["unit_price", "price", "sell price", "selling price", "retail price", "rrp"],
    "barcode": ["barcode", "ean", "upc", "sku", "plu"],
    "stock_qty": ["stock_qty", "stock", "quantity in stock", "on hand", "stock level", "qty in stock"],
    "supplier": ["supplier", "vendor"],
    "delivery_every_days": ["delivery_every_days", "delivery every days", "delivery days"],
}
SALES_COLUMNS = {
    "datetime": ["datetime", "date time", "timestamp", "sale date", "transaction date", "date"],
    "time": ["time", "sale time"],
    "receipt_id": ["receipt_id", "receipt", "receipt no", "transaction", "transaction id", "order id"],
    "product": ["product", "name", "item", "item name", "product name", "description"],
    "barcode": ["barcode", "ean", "upc", "sku", "plu"],
    "qty": ["qty", "quantity", "units", "qty sold"],
    "unit_price": ["unit_price", "price", "unit price", "price paid"],
    "total": ["total", "line total", "amount", "net sales", "gross sales"],
    "payment_method": ["payment_method", "payment", "payment type", "tender", "paid by"],
    "line_type": ["type", "line type", "transaction type", "sale type", "sale/refund"],
}
REFUND_WORDS = ("refund", "return")


class CsvImportError(ValueError):
    pass


def _match_columns(df: pd.DataFrame, wanted: dict, required: list[str]) -> pd.DataFrame:
    """Rename the file's columns to our names; complain clearly if a required one is missing."""
    lookup = {str(c).strip().lower(): c for c in df.columns}
    rename = {}
    for ours, options in wanted.items():
        for opt in options:
            if opt in lookup and lookup[opt] not in rename:
                rename[lookup[opt]] = ours
                break
    df = df.rename(columns=rename)[list(rename.values())]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise CsvImportError(
            f"Missing column(s): {', '.join(missing)}. Found: {', '.join(map(str, lookup.values()))}"
        )
    return df


def _money(series: pd.Series) -> pd.Series:
    """'£1,299.50' -> 1299.5; blanks -> NaN."""
    cleaned = series.astype(str).str.replace(r"[£$€,\s]", "", regex=True).replace({"": None, "nan": None})
    return pd.to_numeric(cleaned, errors="coerce")


def _clean_barcode(value) -> str | None:
    if pd.isna(value):
        return None
    text = str(value).strip()
    if text.endswith(".0"):  # spreadsheets turn 5012345678900 into 5012345678900.0
        text = text[:-2]
    return text or None


def _product_key(name: str, barcode: str | None) -> str:
    return f"csv:{barcode}" if barcode else f"csv:{name.strip().lower()}"


# --------------------------------------------------------------------------- products
def import_products(con, source) -> dict:
    """Add/update products (and stock levels if the file has a stock column).

    `source` is a file path or an uploaded file object.
    """
    df = _match_columns(pd.read_csv(source), PRODUCT_COLUMNS, required=["name", "unit_price"])
    df["name"] = df["name"].astype(str).str.strip()
    df["unit_price"] = _money(df["unit_price"])
    df["unit_cost"] = _money(df["unit_cost"]) if "unit_cost" in df else None

    problems, saved, stock_rows = [], 0, []
    now = datetime.now().isoformat(timespec="seconds")
    for i, r in enumerate(df.to_dict("records"), start=2):  # row 1 is the header
        if not r["name"] or r["name"] == "nan" or pd.isna(r["unit_price"]):
            problems.append(f"Row {i}: missing name or price, skipped")
            continue
        barcode = _clean_barcode(r.get("barcode"))
        cost = None if pd.isna(r.get("unit_cost")) else float(r["unit_cost"])
        every = r.get("delivery_every_days")
        con.execute(
            """INSERT INTO products (name, category, unit_cost, unit_price, barcode, supplier,
                                     delivery_every_days, external_id)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(external_id) DO UPDATE SET
                 name=excluded.name, category=excluded.category, unit_price=excluded.unit_price,
                 unit_cost=COALESCE(excluded.unit_cost, products.unit_cost),
                 supplier=COALESCE(excluded.supplier, products.supplier),
                 delivery_every_days=COALESCE(excluded.delivery_every_days, products.delivery_every_days)""",
            (
                r["name"],
                None if pd.isna(r.get("category")) else str(r["category"]),
                cost,
                float(r["unit_price"]),
                barcode,
                None if pd.isna(r.get("supplier")) else str(r["supplier"]),
                None if every is None or pd.isna(every) else int(every),  # NULL = analytics assumes weekly
                _product_key(r["name"], barcode),
            ),
        )
        saved += 1
        stock = r.get("stock_qty")
        if stock is not None and not pd.isna(stock):
            pid = con.execute(
                "SELECT product_id FROM products WHERE external_id=?", (_product_key(r["name"], barcode),)
            ).fetchone()[0]
            stock_rows.append((pid, float(stock), now))

    con.executemany(
        """INSERT INTO stock_levels (product_id, qty, updated_at) VALUES (?,?,?)
           ON CONFLICT(product_id) DO UPDATE SET qty=excluded.qty, updated_at=excluded.updated_at""",
        stock_rows,
    )
    _mark_synced(con)
    con.commit()
    return {"products": saved, "stock_levels": len(stock_rows), "problems": problems}


# --------------------------------------------------------------------------- sales
def _find_product(con, name: str | None, barcode: str | None) -> int:
    """Match a sale to a product by barcode, then by name; create it under 'Other' if unknown."""
    if barcode:
        row = con.execute("SELECT product_id FROM products WHERE barcode=?", (barcode,)).fetchone()
        if row:
            return row[0]
    if name:
        row = con.execute("SELECT product_id FROM products WHERE lower(name)=lower(?)", (name,)).fetchone()
        if row:
            return row[0]
    label = name or f"Barcode {barcode}"
    key = _product_key(label, barcode)
    con.execute("INSERT OR IGNORE INTO products (name, category, external_id, barcode) VALUES (?,?,?,?)",
                (label, "Other", key, barcode))
    return con.execute("SELECT product_id FROM products WHERE external_id=?", (key,)).fetchone()[0]


def import_sales(con, source) -> dict:
    """Add sales lines. Needs a date, a product (name or barcode), a quantity and a price or line total."""
    df = _match_columns(pd.read_csv(source), SALES_COLUMNS, required=["datetime", "qty"])
    if "product" not in df and "barcode" not in df:
        raise CsvImportError("Missing column: product name or barcode")
    if "unit_price" not in df and "total" not in df:
        raise CsvImportError("Missing column: price or line total")

    when = df["datetime"].astype(str)
    if "time" in df:
        when = when + " " + df["time"].astype(str)
    # UK tills write 05/11/2026 meaning 5 November, so day comes first
    df["ts"] = pd.to_datetime(when, dayfirst=True, errors="coerce", format="mixed")
    df["qty"] = pd.to_numeric(df["qty"], errors="coerce")
    price = _money(df["unit_price"]) if "unit_price" in df else pd.Series(float("nan"), index=df.index)
    if "total" in df:  # fill missing unit prices from the line total
        price = price.fillna(_money(df["total"]) / df["qty"])
    # Refunds: tills show them as negative qty, negative amount, or Type = "Refund".
    # We always store them as negative qty × positive price.
    is_refund = (df["qty"] < 0) | (price < 0)
    if "line_type" in df:
        is_refund |= df["line_type"].astype(str).str.lower().str.contains("|".join(REFUND_WORDS))
    df["qty"] = df["qty"].abs().where(~is_refund, -df["qty"].abs())
    df["unit_price"] = price.abs().round(2)

    problems, added, seen = [], 0, {}
    product_cache: dict[tuple, int] = {}
    for i, r in enumerate(df.to_dict("records"), start=2):
        if pd.isna(r["ts"]) or pd.isna(r["qty"]) or pd.isna(r["unit_price"]):
            problems.append(f"Row {i}: unreadable date, quantity or price, skipped")
            continue
        name = None if pd.isna(r.get("product")) else str(r["product"]).strip()
        barcode = _clean_barcode(r.get("barcode"))
        if not name and not barcode:
            problems.append(f"Row {i}: no product name or barcode, skipped")
            continue
        if (name, barcode) not in product_cache:
            product_cache[(name, barcode)] = _find_product(con, name, barcode)
        pid = product_cache[(name, barcode)]

        ts = r["ts"].strftime("%Y-%m-%d %H:%M:%S")
        receipt = None if pd.isna(r.get("receipt_id")) else str(r["receipt_id"])
        payment = str(r.get("payment_method") or "other").strip().lower()
        payment = payment if payment in ("card", "cash") else ("card" if "card" in payment else "other")
        # A fingerprint of the line so re-importing the same file doesn't double-count.
        # Identical lines in one file (e.g. two separate milk sales) get a counter.
        base = f"{ts}|{receipt}|{pid}|{r['qty']}|{r['unit_price']}"
        seen[base] = seen.get(base, 0) + 1
        line_id = "csv:" + hashlib.sha1(f"{base}|{seen[base]}".encode()).hexdigest()[:16]
        cur = con.execute(
            """INSERT OR IGNORE INTO sales (ts, receipt_id, product_id, qty, unit_price, payment_method, external_line_id)
               VALUES (?,?,?,?,?,?,?)""",
            (ts, receipt, pid, float(r["qty"]), float(r["unit_price"]), payment, line_id),
        )
        added += cur.rowcount

    _mark_synced(con)
    con.commit()
    return {"sales_added": added, "rows_read": len(df), "problems": problems}


def _mark_synced(con) -> None:
    con.execute(
        "INSERT INTO sync_state VALUES ('csv', ?) ON CONFLICT(source) DO UPDATE SET last_sync=excluded.last_sync",
        (datetime.now().isoformat(timespec="seconds"),),
    )


# --------------------------------------------------------------------------- command line
def main():
    from shop.batches import recompute_batches

    ap = argparse.ArgumentParser(description="Import products and/or sales from CSV files.")
    ap.add_argument("--products", help="CSV of products (name, price, cost, barcode, stock...)")
    ap.add_argument("--sales", help="CSV of sales lines (date, product, qty, price...)")
    args = ap.parse_args()
    if not args.products and not args.sales:
        ap.error("give --products and/or --sales")

    con = db.connect()
    try:
        for label, path, func in (("Products", args.products, import_products), ("Sales", args.sales, import_sales)):
            if path:
                res = func(con, path)
                problems = res.pop("problems")
                print(f"✅ {label}: " + ", ".join(f"{k} {v}" for k, v in res.items()))
                for p in problems[:10]:
                    print(f"   ⚠️  {p}")
                if len(problems) > 10:
                    print(f"   …and {len(problems) - 10} more")
    except CsvImportError as e:
        raise SystemExit(f"❌ {e}")
    recompute_batches(con)


if __name__ == "__main__":
    main()
