"""ShelfWise dashboard.  Run:  streamlit run app.py"""
import os
from datetime import date, timedelta

import pandas as pd
import plotly.express as px
import streamlit as st

import shop.config  # noqa: F401  (loads the private .env file: Square + Telegram settings)
from shop import analytics as a
from shop.batches import add_delivery, recompute_batches

st.set_page_config(page_title="ShelfWise", page_icon="🛒", layout="wide")

if not a.DB_PATH.exists():
    # Fresh install or online demo: start with sample data so the dashboard isn't empty
    from shop.generate_data import build

    with st.spinner("Creating sample shop data…"):
        build()
con = a.connect()

# ---- sidebar: data source + sync
last_sync = con.execute("SELECT last_sync FROM sync_state WHERE source='square'").fetchone()
with st.sidebar:
    st.header("Data source")
    if last_sync:
        st.write(f"🟩 Square · last sync {last_sync[0][:16].replace('T', ' ')} UTC")
    else:
        st.write("🧪 Sample data")
    if os.environ.get("SQUARE_ACCESS_TOKEN"):
        if st.button("🔄 Sync from Square now"):
            from shop.connectors.square import SquareError, sync

            try:
                with st.spinner("Syncing…"):
                    res = sync(con, days=90)
                    recompute_batches(con)
                st.success(f"{res['orders']} orders · {res['products']} products")
                st.rerun()
            except SquareError as e:
                st.error(str(e))
    else:
        st.caption("Set SQUARE_ACCESS_TOKEN to connect Square (see README).")

    # Any other till: upload its CSV export
    st.divider()
    st.subheader("Import from CSV")
    csv_sync = con.execute("SELECT last_sync FROM sync_state WHERE source='csv'").fetchone()
    if csv_sync:
        st.caption(f"Last CSV import {csv_sync[0][:16].replace('T', ' ')}")
    products_file = st.file_uploader("Products CSV", type="csv", key="products_csv")
    sales_file = st.file_uploader("Sales CSV", type="csv", key="sales_csv")
    if (products_file or sales_file) and st.button("📥 Import"):
        from shop.connectors.csv_import import CsvImportError, import_products, import_sales

        try:
            if products_file:
                res = import_products(con, products_file)
                st.success(f"{res['products']} products · {res['stock_levels']} stock levels")
                for p in res["problems"][:5]:
                    st.warning(p)
            if sales_file:
                res = import_sales(con, sales_file)
                st.success(f"{res['sales_added']} new sales lines (of {res['rows_read']} rows)")
                for p in res["problems"][:5]:
                    st.warning(p)
            recompute_batches(con)
        except CsvImportError as e:
            st.error(str(e))
    st.caption("Column examples: data/templates/")

st.title("🛒 ShelfWise")
st.caption(f"{date.today():%A %d %B %Y}")

# ---- KPIs
sales = a.daily_sales(con, days=60)
exp = a.expiring_soon(con, days=3)
ro = a.reorder_alerts(con)
waste30 = a.waste_report(con, days=30)
yday_rev = sales.loc[sales["day"] == pd.Timestamp(date.today() - timedelta(days=1)), "revenue"].sum() if not sales.empty else 0

c1, c2, c3, c4 = st.columns(4)
c1.metric("Sales yesterday", f"£{yday_rev:,.0f}")
c2.metric("Gross profit (30 days)", f"£{sales.tail(30).gross_profit.sum() if not sales.empty else 0:,.0f}")
c3.metric("Value expiring ≤3 days", f"£{exp['value_at_risk'].sum() if not exp.empty else 0:,.2f}")
c4.metric("Waste (30 days)", f"£{waste30['cost_lost'].sum() if not waste30.empty else 0:,.2f}")

tabs = st.tabs(
    ["🚚 Delivery check-in", "⏰ Expiry", "📦 Reorder", "🏷️ Promotions", "📊 Sales", "🗑️ Waste", "📱 Daily message"]
)

with tabs[0]:
    st.write("Log each delivery with its use-by date. This is what powers expiry alerts and waste tracking.")
    products = con.execute("SELECT product_id, name FROM products ORDER BY name").fetchall()
    if not products:
        st.info("No products yet. Sync from your till first.")
    else:
        with st.form("checkin", clear_on_submit=True):
            names = {name: pid for pid, name in products}
            choice = st.selectbox("Product", list(names))
            col1, col2, col3 = st.columns(3)
            qty = col1.number_input("Quantity received", min_value=1, value=12, step=1)
            expiry = col2.date_input("Use-by / best-before", value=date.today() + timedelta(days=7))
            received = col3.date_input("Received", value=date.today())
            if st.form_submit_button("Save delivery"):
                add_delivery(con, names[choice], int(qty), expiry, received)
                recompute_batches(con)
                st.success(f"Saved: {qty} × {choice}, expires {expiry:%d %b}")
        recent = a._q(
            con,
            """SELECT p.name, b.received_date, b.expiry_date, b.qty_received, b.qty_remaining
               FROM stock_batches b JOIN products p USING(product_id)
               ORDER BY b.batch_id DESC LIMIT 15""",
        )
        st.caption("Latest deliveries")
        st.dataframe(recent, width="stretch", hide_index=True)

with tabs[1]:
    days = st.slider("Show stock expiring within (days)", 1, 7, 3)
    df = a.expiring_soon(con, days=days)
    if df.empty:
        st.success("Nothing expiring in this window 👍")
    else:
        st.dataframe(df, width="stretch", hide_index=True)

with tabs[2]:
    if ro.empty:
        st.success("Stock levels OK 👍")
    else:
        st.write("Products that will run out before the next delivery:")
        st.dataframe(ro, width="stretch", hide_index=True)

with tabs[3]:
    st.write("Each promotion compared with the 4 weeks before it.")
    pp = a.promo_performance(con)
    if pp.empty:
        st.info("No promotions recorded yet.")
    else:
        st.dataframe(pp, width="stretch", hide_index=True)

with tabs[4]:
    if sales.empty:
        st.info("No sales yet.")
    else:
        st.plotly_chart(
            px.line(sales, x="day", y=["revenue", "gross_profit"], labels={"value": "£", "day": ""}), width="stretch"
        )
        cat = a.sales_by_category(con)
        st.plotly_chart(
            px.bar(cat, x="revenue", y="category", orientation="h", labels={"revenue": "£ last 30 days", "category": ""}),
            width="stretch",
        )

with tabs[5]:
    st.dataframe(waste30, width="stretch", hide_index=True)

with tabs[6]:
    st.write("This is the message the owner will receive every morning:")
    message = a.daily_summary(con)
    st.code(message, language=None)
    if os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"):
        if st.button("📲 Send to Telegram now"):
            from shop.notify import NotifyError, send_telegram

            try:
                send_telegram(message)
                st.success("Sent ✅")
            except NotifyError as e:
                st.error(str(e))
    else:
        st.caption("To get this on your phone every morning: `python -m shop.notify --setup` (see README).")
