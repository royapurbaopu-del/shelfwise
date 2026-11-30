"""Core shop intelligence: expiry, reorder, promotions, waste, daily summary.

Refunds are stored as sales lines with a negative quantity, so every SUM below
gives net figures (sales minus refunds) without extra work.

All functions read from the SQLite database and return pandas DataFrames,
so the same logic works later when data comes from the real EPOS (Square, etc.).
"""
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from shop import db

DB_PATH = db.DB_PATH


def connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    if not Path(db_path).exists():
        raise FileNotFoundError(
            f"{db_path} not found. Run: python -m shop.generate_data  (sample) "
            "or python -m shop.sync  (Square)"
        )
    return db.connect(db_path)


def _q(con, sql, params=()):
    return pd.read_sql_query(sql, con, params=params)


# ---------------------------------------------------------------- expiry
def expiring_soon(con, days: int = 3, today: date | None = None) -> pd.DataFrame:
    """Stock that expires within `days`, with value at risk and a suggested action."""
    today = today or date.today()
    df = _q(
        con,
        """
        SELECT p.name, p.category, b.batch_id, b.expiry_date, b.qty_remaining AS qty,
               p.unit_cost, p.unit_price
        FROM stock_batches b JOIN products p USING(product_id)
        WHERE b.qty_remaining > 0 AND b.expiry_date >= ? AND b.expiry_date <= ?
        ORDER BY b.expiry_date, p.name
        """,
        (today.isoformat(), (today + timedelta(days=days)).isoformat()),
    )
    if df.empty:
        return df
    df["days_left"] = (pd.to_datetime(df["expiry_date"]) - pd.Timestamp(today)).dt.days
    df["value_at_risk"] = (df["qty"] * df["unit_cost"]).round(2)

    def action(r):
        if r.days_left <= 0:
            return "Last day: reduce 50% now"
        if r.days_left == 1:
            return "Reduce 30% + move to front"
        return "Move to front / bundle offer"

    df["suggested_action"] = df.apply(action, axis=1)
    return df[["name", "category", "expiry_date", "days_left", "qty", "value_at_risk", "suggested_action"]]


# ---------------------------------------------------------------- reorder
def reorder_alerts(con, lookback_days: int = 14, today: date | None = None) -> pd.DataFrame:
    """Products that will run out before the next delivery (plus 1 day safety)."""
    today = today or date.today()
    since = (today - timedelta(days=lookback_days)).isoformat()
    df = _q(
        con,
        """
        SELECT p.product_id, p.name, p.category, p.supplier, p.delivery_every_days,
               COALESCE((SELECT qty FROM stock_levels l WHERE l.product_id = p.product_id),
                        (SELECT SUM(qty_remaining) FROM stock_batches b
                         WHERE b.product_id = p.product_id AND b.qty_remaining > 0
                           AND b.expiry_date >= ?), 0) AS on_hand,
               COALESCE((SELECT SUM(qty) FROM sales s
                         WHERE s.product_id = p.product_id AND date(s.ts) >= ?), 0) AS sold_recent,
               (EXISTS(SELECT 1 FROM stock_levels l WHERE l.product_id = p.product_id)
                OR EXISTS(SELECT 1 FROM stock_batches b WHERE b.product_id = p.product_id)) AS tracked
        FROM products p
        """,
        (today.isoformat(), since),
    )
    df["delivery_every_days"] = df["delivery_every_days"].fillna(7).astype(int)
    df["avg_daily"] = (df["sold_recent"] / lookback_days).round(2)
    df = df[(df["avg_daily"] > 0) & (df["tracked"] == 1)].copy()  # skip items the till doesn't stock-count
    df["days_of_cover"] = (df["on_hand"] / df["avg_daily"]).round(1)
    df["need_before"] = df["delivery_every_days"] + 1
    alerts = df[df["days_of_cover"] < df["need_before"]].copy()
    alerts["suggested_order"] = (
        (alerts["avg_daily"] * (alerts["delivery_every_days"] + 2) - alerts["on_hand"]).clip(lower=0).round().astype(int)
    )
    alerts["runs_out_on"] = [
        (today + timedelta(days=float(x))).strftime("%a %d %b") for x in alerts["days_of_cover"]
    ]
    return alerts.sort_values("days_of_cover")[
        ["name", "supplier", "on_hand", "avg_daily", "days_of_cover", "runs_out_on", "suggested_order"]
    ]


# ---------------------------------------------------------------- promotions
def promo_performance(con, baseline_days: int = 28) -> pd.DataFrame:
    """Did each promotion make more profit per day than the weeks before it?"""
    promos = _q(
        con,
        """SELECT pr.promo_id, p.product_id, p.name, pr.start_date, pr.end_date,
                  pr.discount_pct, p.unit_cost, pr.name AS promo_name
           FROM promotions pr JOIN products p USING(product_id) ORDER BY pr.start_date""",
    )
    rows = []
    for r in promos.itertuples():
        start, end = pd.Timestamp(r.start_date), pd.Timestamp(r.end_date)
        last_day = min(end, pd.Timestamp(date.today()))
        promo_days = (last_day - start).days + 1
        if promo_days <= 0:
            continue
        b_start = start - pd.Timedelta(days=baseline_days)

        def agg(a, b):
            s = _q(
                con,
                """SELECT SUM(qty) units, SUM(qty*unit_price) revenue FROM sales
                   WHERE product_id=? AND date(ts) BETWEEN ? AND ?""",
                (r.product_id, a.date().isoformat(), b.date().isoformat()),
            ).iloc[0]
            units = s.units or 0
            revenue = s.revenue or 0.0
            return units, revenue, revenue - units * (r.unit_cost or 0)

        bu, br, bp = agg(b_start, start - pd.Timedelta(days=1))
        pu, prv, pp = agg(start, last_day)
        base_units_day, base_profit_day = bu / baseline_days, bp / baseline_days
        promo_units_day, promo_profit_day = pu / promo_days, pp / promo_days
        uplift = (promo_units_day / base_units_day - 1) * 100 if base_units_day else None
        profit_change = promo_profit_day - base_profit_day
        rows.append(
            {
                "product": r.name,
                "promotion": r.promo_name or "",
                "dates": f"{r.start_date} → {r.end_date}",
                "discount_%": r.discount_pct,
                "units/day before": round(base_units_day, 1),
                "units/day promo": round(promo_units_day, 1),
                "sales uplift_%": round(uplift, 0) if uplift is not None else None,
                "profit/day before £": round(base_profit_day, 2),
                "profit/day promo £": round(promo_profit_day, 2),
                "verdict": "✅ Made more profit" if profit_change > 0 else "❌ Lost profit — rethink",
                "status": "running" if end.date() >= date.today() else "finished",
            }
        )
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- waste
def waste_report(con, days: int = 30, today: date | None = None) -> pd.DataFrame:
    today = today or date.today()
    return _q(
        con,
        """SELECT p.name, p.category, SUM(w.qty) units_wasted, ROUND(SUM(w.cost_value),2) cost_lost
           FROM waste w JOIN products p USING(product_id)
           WHERE w.date >= ? GROUP BY p.name, p.category ORDER BY cost_lost DESC""",
        ((today - timedelta(days=days)).isoformat(),),
    )


# ---------------------------------------------------------------- sales
def daily_sales(con, days: int = 60) -> pd.DataFrame:
    since = (date.today() - timedelta(days=days)).isoformat()
    df = _q(
        con,
        """SELECT date(s.ts) day, SUM(s.qty*s.unit_price) revenue,
                  SUM(s.qty*(s.unit_price - p.unit_cost)) gross_profit,
                  COUNT(DISTINCT CASE WHEN s.qty > 0 THEN s.receipt_id END) transactions
           FROM sales s JOIN products p USING(product_id)
           WHERE date(s.ts) >= ? GROUP BY day ORDER BY day""",
        (since,),
    )
    df["day"] = pd.to_datetime(df["day"])
    return df


def sales_by_category(con, days: int = 30) -> pd.DataFrame:
    since = (date.today() - timedelta(days=days)).isoformat()
    return _q(
        con,
        """SELECT p.category, ROUND(SUM(s.qty*s.unit_price),2) revenue,
                  ROUND(SUM(s.qty*(s.unit_price-p.unit_cost)),2) gross_profit
           FROM sales s JOIN products p USING(product_id)
           WHERE date(s.ts) >= ? GROUP BY p.category ORDER BY revenue DESC""",
        (since,),
    )


def day_totals(con, d: date) -> dict:
    row = _q(
        con,
        """SELECT COALESCE(SUM(qty*unit_price),0) revenue,
                  COALESCE(SUM(CASE WHEN payment_method='card' THEN qty*unit_price END),0) card,
                  COALESCE(SUM(CASE WHEN payment_method='cash' THEN qty*unit_price END),0) cash,
                  COALESCE(-SUM(CASE WHEN qty < 0 THEN qty*unit_price END),0) refunds,
                  COALESCE(-SUM(CASE WHEN qty < 0 THEN qty END),0) refund_items,
                  COUNT(DISTINCT CASE WHEN qty > 0 THEN receipt_id END) transactions
           FROM sales WHERE date(ts)=?""",
        (d.isoformat(),),
    ).iloc[0]
    top = _q(
        con,
        """SELECT p.name, SUM(s.qty) units FROM sales s JOIN products p USING(product_id)
           WHERE date(s.ts)=? GROUP BY p.name HAVING units > 0 ORDER BY units DESC LIMIT 5""",
        (d.isoformat(),),
    )
    return {**row.to_dict(), "top": top}


# ---------------------------------------------------------------- daily summary
def daily_summary(con, today: date | None = None) -> str:
    """Short WhatsApp-style message for the owner about yesterday + today's risks."""
    today = today or date.today()
    y = today - timedelta(days=1)
    yt = day_totals(con, y)
    week_ago = day_totals(con, y - timedelta(days=7))
    if week_ago["revenue"]:
        change = (yt["revenue"] / week_ago["revenue"] - 1) * 100
        trend = f"{'📈' if change >= 0 else '📉'} {change:+.0f}% vs last {y.strftime('%A')}"
    else:
        trend = ""

    lines = [
        f"🛒 *Shop summary – {y.strftime('%A %d %b')}*",
        "",
        f"💷 Sales: £{yt['revenue']:,.2f} {trend}".rstrip(),
        f"🧾 Transactions: {int(yt['transactions'])}",
    ]
    if yt["refunds"]:
        lines.append(f"↩️ Refunds: £{yt['refunds']:,.2f} ({int(yt['refund_items'])} items, already taken off sales)")
    lines += [
        f"💳 Card £{yt['card']:,.2f} | 💵 Cash £{yt['cash']:,.2f} (cash expected in till)",
        "",
        "🏆 *Top 5 products*",
    ]
    for i, r in enumerate(yt["top"].itertuples(), start=1):
        lines.append(f"{i}. {r.name} – {int(r.units)}")

    exp = expiring_soon(con, days=2, today=today)
    lines += ["", f"⏰ *Expiring in 2 days* (£{exp['value_at_risk'].sum():,.2f} at risk)" if not exp.empty else "", ]
    if exp.empty:
        lines[-1] = "⏰ Nothing expiring in the next 2 days 👍"
    else:
        for r in exp.head(6).itertuples():
            lines.append(f"• {r.name} ×{r.qty} – {r.suggested_action}")
        if len(exp) > 6:
            lines.append(f"  …and {len(exp) - 6} more")

    ro = reorder_alerts(con, today=today)
    lines.append("")
    if ro.empty:
        lines.append("📦 Stock levels OK 👍")
    else:
        lines.append("📦 *Order soon*")
        for r in ro.head(6).itertuples():
            lines.append(f"• {r.name} – runs out {r.runs_out_on} (order ~{r.suggested_order})")

    w = waste_report(con, days=7, today=today)
    if not w.empty:
        lines += ["", f"🗑️ Waste last 7 days: £{w['cost_lost'].sum():,.2f} (biggest: {w.iloc[0]['name']})"]

    return "\n".join(lines)


if __name__ == "__main__":
    con = connect()
    print(daily_summary(con))
