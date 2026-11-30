# 🛒 Shop Assistant

A smart layer on top of a shop's till (EPOS). It reads sales and stock from the till and tells the owner:

- 🚚 **Delivery check-in**: staff log each delivery with its use-by date (tills don't track this)
- ⏰ **Expiry**: what expires soon, the money at risk, and what to do
- 📦 **Reorder**: what will run out before the next delivery, with a suggested quantity
- 🏷️ **Promotions**: whether each offer made more profit or lost money
- 🗑️ **Waste**: expired stock thrown away and its cost
- 📱 **Daily message**: a short morning summary, ready for WhatsApp

Works with **sample data** today and with **Square** (connector included). More tills come later (Epos Now, ICRTouch, CSV upload); they only need to fill the same database tables.

---

## 1. Setup on Mac (first time, ~15 min)

1. Open **Terminal** (Cmd + Space → "Terminal").
2. Install Homebrew (skip if `brew --version` works):
   ```
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
   ```
3. Install Python and Git: `brew install python git`
4. Unzip `shop-assistant.zip` into Documents, then:
   ```
   cd ~/Documents/shop-assistant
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
2. **Create an application** (any name, e.g. "Shop Assistant").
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
6. Copy Square data into the Shop Assistant and open the dashboard:
   ```
   rm -f data/shop.db                # remove the sample data first
   python -m shop.sync --days 7
   streamlit run app.py
   ```
7. In the dashboard, open **🚚 Delivery check-in** and log a few deliveries with use-by dates.
   The Expiry tab and daily message now use them.

For a real shop later: same steps with the **Production** token and `SQUARE_ENV="production"`.
Never share tokens or put them in the code.

## 4. Tests

```
python -m pytest -q
```
The tests use fake Square responses, so they run without internet.

## Project structure

```
shop-assistant/
├── app.py                      # Streamlit dashboard (incl. delivery check-in form)
├── requirements.txt
├── data/shop.db                # SQLite database (created by generate_data or sync)
├── shop/
│   ├── db.py                   # database schema shared by all data sources
│   ├── generate_data.py        # sample data
│   ├── analytics.py            # expiry, reorder, promotions, waste, daily summary
│   ├── batches.py              # delivery check-in, FEFO stock rotation, expired → waste
│   ├── sync.py                 # python -m shop.sync
│   └── connectors/
│       ├── square.py           # Square API → shop.db
│       └── square_seed.py      # fills a Square sandbox with test data
└── tests/test_square_connector.py
```

## How Square data is used

| Square | Shop Assistant |
|---|---|
| Catalog items & variations | products (price, category, barcode) |
| Vendor unit cost | product cost (if missing: estimated at 70% of price, flagged) |
| Inventory counts (IN_STOCK) | stock levels → reorder alerts |
| Completed orders | sales (price after discounts, card/cash) |
| *(not in Square)* | expiry dates → from Delivery check-in |

## Known limits (next steps)

- Refunds/returns are not yet subtracted from sales
- Promotions are not yet read from Square discounts (sample data only)
- Daily message is shown, not yet sent automatically (WhatsApp/Telegram next)
- Next connectors: Epos Now, ICRTouch, CSV upload
