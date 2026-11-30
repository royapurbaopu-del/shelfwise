# 🛒 ShelfWise

A smart layer on top of a shop's till (EPOS). It reads sales and stock from the till and tells the owner:

- 🚚 **Delivery check-in**: staff log each delivery with its use-by date (tills don't track this)
- ⏰ **Expiry**: what expires soon, the money at risk, and what to do
- 📦 **Reorder**: what will run out before the next delivery, with a suggested quantity
- 🏷️ **Promotions**: whether each offer made more profit or lost money
- 🗑️ **Waste**: expired stock thrown away and its cost
- ↩️ **Refunds**: taken off sales automatically (Square returns, CSV refund lines)
- 📱 **Daily message**: a short morning summary, sent to the owner's phone on Telegram every morning

Works with **sample data**, **Square** (live connector) and **any other till via CSV export** (Epos Now, ICRTouch, SumUp, Zettle…). Every source fills the same database tables.

---

## 1. Setup on Mac (first time, ~15 min)

1. Open **Terminal** (Cmd + Space → "Terminal").
2. Install Homebrew (skip if `brew --version` works):
   ```
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
   ```
3. Install Python and Git: `brew install python git`
4. Go to the project folder and create the environment:
   ```
   cd ~/Desktop/shelfwise
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

## 2. Try it with sample data

```
source .venv/bin/activate
python -m shop.generate_data      # 57 products, 90 days of a London grocery
python -m shop.analytics          # prints the daily summary
streamlit run app.py              # dashboard in your browser (Ctrl + C to stop)
```

## 3. Connect Square (test account, free)

1. Go to **developer.squareup.com** → sign up (choose United Kingdom).
2. **Create an application** (any name, e.g. "ShelfWise").
3. Open the app → **Credentials** → switch to **Sandbox** → copy the **Sandbox access token**.
4. In Terminal (same window each time, or add these lines to `~/.zshrc`):
   ```
   export SQUARE_ACCESS_TOKEN="paste-your-sandbox-token"
   export SQUARE_ENV="sandbox"
   ```
5. Fill the test shop with grocery products, stock and test sales:
   ```
   python -m shop.connectors.square_seed
   ```
6. Copy Square data into ShelfWise and open the dashboard:
   ```
   rm -f data/shop.db                # remove the sample data first
   python -m shop.sync --days 7
   streamlit run app.py
   ```
7. In the dashboard, open **🚚 Delivery check-in** and log a few deliveries with use-by dates.
   The Expiry tab and daily message now use them.

For a real shop later: same steps with the **Production** token and `SQUARE_ENV="production"`.
Never share tokens or put them in the code.

## 4. Import from any till (CSV)

Export products and/or sales from the till as CSV, then either:
- in the dashboard sidebar: **Import from CSV** → choose files → **📥 Import**, or
- in Terminal:
  ```
  python -m shop.connectors.csv_import --products products.csv --sales sales.csv
  ```

Refunds are recognised by a negative quantity or amount, or a `Type` column saying Refund/Return.
Column names are matched loosely (e.g. `Item`, `Product name` → product; `Sell price`, `Price` → price).
UK dates (`28/11/2026`) and `£` signs are handled. Re-importing the same file never double-counts.
See `data/templates/` for example files.

| File | Required columns | Optional |
|---|---|---|
| Products | name, sell price | category, cost price, barcode, stock, supplier, delivery every days |
| Sales | date (+ time), quantity, product name *or* barcode, unit price *or* line total | receipt, payment (card/cash) |

## 5. Daily message on your phone (Telegram, free)

```
python -m shop.notify --setup            # once: create a bot with @BotFather, follow the prompts
python -m shop.notify --dry-run          # preview the message
python -m shop.notify                    # send now (syncs Square first if connected)
python -m shop.notify --schedule 07:30   # send every morning (runs on wake if the Mac was asleep)
python -m shop.notify --unschedule       # stop
```
The bot token and chat id are saved in `.env` (private, not in Git). Log: `data/notify.log`.
Why Telegram and not WhatsApp: WhatsApp's API needs a verified Meta Business account and a paid number.

## 6. Tests

```
python -m pytest -q
```
Tests use fake Square responses and small hand-made data, so they run without internet.

## Project structure

```
shelfwise/
├── app.py                      # Streamlit dashboard (incl. delivery check-in form)
├── requirements.txt
├── data/shop.db                # SQLite database (created by generate_data, sync or CSV import)
├── data/templates/             # example CSV files for import
├── shop/
│   ├── db.py                   # database schema shared by all data sources
│   ├── generate_data.py        # sample data
│   ├── analytics.py            # expiry, reorder, promotions, waste, daily summary
│   ├── batches.py              # delivery check-in, FEFO stock rotation, expired → waste
│   ├── sync.py                 # python -m shop.sync
│   ├── notify.py               # daily message → Telegram (+ daily schedule)
│   └── connectors/
│       ├── csv_import.py       # CSV export from any till → shop.db
│       ├── square.py           # Square API → shop.db
│       └── square_seed.py      # fills a Square sandbox with test data
└── tests/                      # analytics, CSV import, Square connector
```

## How Square data is used

| Square | ShelfWise |
|---|---|
| Catalog items & variations | products (price, category, barcode) |
| Vendor unit cost | product cost (if missing: estimated at 70% of price, flagged) |
| Inventory counts (IN_STOCK) | stock levels → reorder alerts |
| Completed orders | sales (price after discounts, card/cash) |
| Returns | refunds (negative sales, same card/cash as the original) |
| Item discounts & automatic pricing rules | promotions (basket-wide discounts ignored) |
| *(not in Square)* | expiry dates → from Delivery check-in |

## Known limits (next steps)

- Returned items are netted off sales but not added back to stock batches (food returns are usually binned)
- Promotions from CSV tills aren't detected yet (Square only)
- WhatsApp sending (needs a Meta Business account); Telegram works now
- Direct API connectors for Epos Now / ICRTouch (CSV works meanwhile)
