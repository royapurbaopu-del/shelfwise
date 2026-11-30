"""Tests for the CSV connector (uses the templates in data/templates)."""
import io
from pathlib import Path

import pytest

from shop import db
from shop.connectors.csv_import import CsvImportError, import_products, import_sales

TEMPLATES = Path(__file__).resolve().parent.parent / "data" / "templates"


@pytest.fixture
def con(tmp_path):
    return db.connect(tmp_path / "csv.db")


def test_products_template_imports_with_stock(con):
    res = import_products(con, TEMPLATES / "products_template.csv")
    assert res == {"products": 4, "stock_levels": 4, "problems": []}
    milk = con.execute("SELECT unit_cost, unit_price, barcode, delivery_every_days FROM products WHERE name='Whole Milk 2pt'").fetchone()
    assert milk == (0.85, 1.45, "5000000000011", 2)


def test_sales_template_imports_and_matches_products(con):
    import_products(con, TEMPLATES / "products_template.csv")
    res = import_sales(con, TEMPLATES / "sales_template.csv")
    assert res["sales_added"] == 5 and res["problems"] == []
    # UK date 28/11 read as 28 November; "£2.19" cleaned; "Contactless card" -> card
    row = con.execute(
        "SELECT s.ts, s.unit_price, s.payment_method FROM sales s JOIN products p USING(product_id) WHERE p.name='Cola 2L'"
    ).fetchone()
    assert row == ("2026-11-29 18:05:00", 2.19, "card")
    # no unknown products were created
    assert con.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 4


def test_reimporting_sales_does_not_duplicate(con):
    import_sales(con, TEMPLATES / "sales_template.csv")
    again = import_sales(con, TEMPLATES / "sales_template.csv")
    assert again["sales_added"] == 0
    assert con.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 5


def test_identical_lines_in_one_file_both_count(con):
    csv = "date,item,qty,price\n2026-11-29 10:00,Milk,1,1.45\n2026-11-29 10:00,Milk,1,1.45\n"
    assert import_sales(con, io.StringIO(csv))["sales_added"] == 2


def test_line_total_used_when_no_unit_price(con):
    csv = "Date,Item,Quantity,Line total\n2026-11-29,Bread,2,2.78\n"
    import_sales(con, io.StringIO(csv))
    assert con.execute("SELECT unit_price FROM sales").fetchone()[0] == 1.39


def test_bad_rows_reported_not_crashing(con):
    csv = "date,item,qty,price\nnot-a-date,Milk,1,1.45\n2026-11-29,Milk,1,1.45\n"
    res = import_sales(con, io.StringIO(csv))
    assert res["sales_added"] == 1
    assert res["problems"] == ["Row 2: unreadable date, quantity or price, skipped"]


def test_missing_column_gives_clear_error(con):
    with pytest.raises(CsvImportError, match="unit_price"):
        import_products(con, io.StringIO("name,category\nMilk,Dairy\n"))


def test_refunds_in_all_three_till_styles_are_negative(con):
    # negative qty, negative line total, and a Type column saying "Refund"
    csv = (
        "Date,Item,Quantity,Line total,Type,Payment\n"
        "2026-11-29 10:00,Milk,3,4.35,Sale,Cash\n"
        "2026-11-29 11:00,Milk,-1,-1.45,Refund,Cash\n"
        "2026-11-29 12:00,Milk,1,-1.45,,Cash\n"
        "2026-11-29 13:00,Milk,1,1.45,Return,Cash\n"
    )
    import_sales(con, io.StringIO(csv))
    rows = con.execute("SELECT qty, unit_price FROM sales ORDER BY ts").fetchall()
    assert rows == [(3, 1.45), (-1, 1.45), (-1, 1.45), (-1, 1.45)]
    # net: 3 sold − 3 refunded = £0
    assert round(con.execute("SELECT SUM(qty*unit_price) FROM sales").fetchone()[0], 2) == 0
