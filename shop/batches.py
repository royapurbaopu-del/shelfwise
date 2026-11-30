"""Delivery check-in and expiry tracking.

Tills record sales but not use-by dates. Staff log each delivery here
(product, quantity, expiry date). We then use sales to work out how much of
each delivery is left (first-expiry-first-out), and log anything that passes
its expiry date unsold as waste.
"""
from datetime import date


def add_delivery(con, product_id: int, qty: int, expiry: date, received: date | None = None,
                 unit_cost: float | None = None) -> int:
    received = received or date.today()
    if unit_cost is None:
        row = con.execute("SELECT unit_cost FROM products WHERE product_id=?", (product_id,)).fetchone()
        unit_cost = row[0] if row else None
    cur = con.execute(
        """INSERT INTO stock_batches (product_id, received_date, expiry_date, qty_received, qty_remaining, unit_cost)
           VALUES (?,?,?,?,?,?)""",
        (product_id, received.isoformat(), expiry.isoformat(), qty, qty, unit_cost),
    )
    con.commit()
    return cur.lastrowid


def recompute_batches(con, today: date | None = None) -> dict:
    """Recalculate what is left of each checked-in delivery and log expired stock as waste.

    For each product, units sold since the earliest open delivery are taken from
    deliveries in expiry order (FEFO), which is how staff should rotate shelves.
    """
    today = today or date.today()
    expired_logged = 0
    products = [r[0] for r in con.execute("SELECT DISTINCT product_id FROM stock_batches")]
    for pid in products:
        batches = con.execute(
            """SELECT batch_id, received_date, expiry_date, qty_received FROM stock_batches
               WHERE product_id=? ORDER BY expiry_date, batch_id""",
            (pid,),
        ).fetchall()
        start = min(b[1] for b in batches)
        daily = con.execute(
            """SELECT date(ts) d, SUM(qty) FROM sales WHERE product_id=? AND date(ts) >= ?
               GROUP BY d ORDER BY d""",
            (pid, start),
        ).fetchall()
        left = {b[0]: b[3] for b in batches}
        # Each day's sales come from deliveries that were on the shelf that day and
        # not yet expired, earliest expiry first.
        for d, qty in daily:
            for batch_id, received, expiry, _ in batches:
                if qty <= 0:
                    break
                if received <= d <= expiry and left[batch_id] > 0:
                    take = min(left[batch_id], qty)
                    left[batch_id] -= take
                    qty -= take
        for batch_id, received, expiry, qty_received in batches:
            remaining = left[batch_id]
            con.execute("UPDATE stock_batches SET qty_remaining=? WHERE batch_id=?", (remaining, batch_id))
            if expiry < today.isoformat() and remaining > 0:
                cost = con.execute("SELECT unit_cost FROM stock_batches WHERE batch_id=?", (batch_id,)).fetchone()[0] or 0
                cur = con.execute(
                    """INSERT OR IGNORE INTO waste (date, product_id, batch_id, qty, cost_value, reason)
                       VALUES (?,?,?,?,?, 'expired')""",
                    (expiry, pid, batch_id, remaining, round(remaining * cost, 2)),
                )
                expired_logged += cur.rowcount
                con.execute("UPDATE stock_batches SET qty_remaining=0 WHERE batch_id=?", (batch_id,))
    con.commit()
    return {"products": len(products), "expired_batches_logged": expired_logged}
