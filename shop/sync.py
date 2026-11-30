"""Pull the latest data from the till into shop.db.

    python -m shop.sync              # Square, last 90 days
    python -m shop.sync --days 7
"""
import argparse

from shop import db
from shop.batches import recompute_batches
from shop.connectors.square import SquareError, sync


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=90)
    args = ap.parse_args()
    con = db.connect()
    try:
        result = sync(con, days=args.days)
    except SquareError as e:
        raise SystemExit(f"❌ {e}")
    result.update(recompute_batches(con))
    print("✅ Square sync complete")
    for k, v in result.items():
        print(f"   {k:24s} {v}")
    if result["costs_estimated"]:
        print(
            f"\n⚠️  {result['costs_estimated']} products have no cost price in Square, so profit uses an "
            "estimate (70% of price).\n   Add cost prices in Square (Items → item → Vendor/cost) for exact profit."
        )


if __name__ == "__main__":
    main()
