"""The stock sheets: headings move, columns disappear, wine has its own table."""

from datetime import datetime

from conftest import book, grid

from sable.parsers.bar_legacy import complete_stock, parse
from sable.quality import bar_issues, bar_stock_values, bar_weeks
from sable.workbook import open_workbook

HEAD = (
    "ITEM",
    "U.PRICE",
    "QUANTITY B/F",
    "ITEMS PURCHASED",
    "AMOUNT",
    "QTY PURCHASED",
    "TOTAL QUANTITY",
    "CLOSING STOCK",
    "AMOUNT",
    "QUANTITY SOLD",
    "AMOUNT SOLD",
)
NO_LEDGER = ("ITEM", "U.PRICE", "TOTAL QUANTITY", "CLOSING STOCK", "AMOUNT", "QUANTITY SOLD", "AMOUNT SOLD")


def week(rows, summary, head=HEAD, start_col=1):
    n = len(rows) + 2
    cells = grid([head, *rows], start_row=3, start_col=start_col)
    tail = [("FINANCIAL SUMMARY",), *[(k, v) for k, v in summary.items()]]
    return cells | grid(tail, start_row=3 + n, start_col=start_col)


def process(cells, title="SEPTEMBER"):
    t, issues = parse(open_workbook(book(title, cells)), "bar_2026.xlsx")
    stock = bar_stock_values(complete_stock(t["bar_stock"], issues))
    weeks = bar_weeks(stock, t["bar_weeks"], t["bar_purchases"], t["bar_expenses"], t["bar_breakage"])
    issues += bar_issues(stock, weeks, t["bar_breakage"])
    return t, stock, weeks, {i.rule_id: i for i in issues}


W1 = [
    ("MUTZIC", 1000, 10, datetime(2026, 9, 2), None, 20, 30, 5, 5000, 25, 25000),
    ("CASTEL", 1000, 10, "BRASSERIES", 24000, 10, 20, 10, 10000, 10, 10000),
    ("TOTAL", None, None, None, 24000, None, None, None, 15000, None, 35000),
]
S1 = {"REVENUE": 35000, "C.O.G.S": 29000, "GROSS PROFIT": 6000, "EXPENSES": 1000, "NET PROFIT": 5000}


def test_a_normal_week():
    t, stock, weeks, issues = process(week(W1, S1))
    w = weeks.iloc[0]
    assert str(w["week_start"].date()) == "2026-08-31"  # the Monday of 2 September
    assert (w["revenue_calc"], w["purchases_cost"], w["cogs_owner_method"]) == (35000, 24000, 29000)
    # Stock valued at cost: ratio 24 000 / 30 000 = 0.8
    assert w["cogs_restated"] == 24000 + 0.8 * (20000 - 15000)
    assert t["bar_purchases"][["supplier", "amount"]].values.tolist() == [["BRASSERIES", 24000]]
    assert stock["product"].tolist() == ["CASTEL", "MUTZIG"]
    assert issues == {}


def test_missing_columns_are_rebuilt_from_the_week_before():
    second = [("MUTZIG", 1000, 12, 2, 2000, 10, 10000), ("TOTAL", None, None, None, 2000, None, 10000)]
    cells = week(W1[:1], S1) | week(second, {}, head=NO_LEDGER, start_col=14)
    _, stock, _, _ = process(cells)
    r = stock[stock["week_start"] == stock["week_start"].max()].iloc[0]
    assert (r["opening_qty"], r["purchased_qty"], r["sold_qty_calc"]) == (5, 7, 10)
    assert r["purchases_derived"]


def test_stock_gap_between_weeks():
    second = [("MUTZIG", 1000, 8, datetime(2026, 9, 9), None, 0, 8, 2, 2000, 6, 6000)]
    *_, issues = process(week(W1[:1], S1) | week(second, {}, start_col=14))
    assert (issues["STOCK_GAP"].expected, issues["STOCK_GAP"].actual) == (5, 8)


def test_flipped_negative_sale_is_caught():
    """101 available, 129 counted, and a formula turned round so the sale looks positive."""
    rows = [("SMALL GUINNESS", 960, 29, datetime(2026, 9, 2), None, 72, 101, 129, 123840, 28, 26880)]
    _, stock, weeks, issues = process(week(rows, {"REVENUE": 26880}))
    assert {"NEGATIVE_SOLD", "STOCK_FORMULA", "REVENUE_MISMATCH"} <= issues.keys()
    assert stock["sold_amount_calc"].item() == -26880


def test_closing_stock_typed_as_cogs():
    *_, issues = process(week(W1, S1 | {"C.O.G.S": 15000}))
    assert "closing stock value was typed" in issues["COGS_MISMATCH"].detail


def test_missing_week_is_reported():
    later = [(*W1[0][:2], 5, datetime(2026, 9, 16), *W1[0][4:])]
    *_, issues = process(week(W1[:1], S1) | week(later, {}, start_col=14))
    assert str(issues["MISSING_WEEK"].date.date()) == "2026-09-07"


def test_price_change():
    second = [("MUTZIG", 1200, 5, datetime(2026, 9, 9), None, 0, 5, 2, 2400, 3, 3600)]
    *_, issues = process(week(W1[:1], S1) | week(second, {}, start_col=14))
    assert "+20%" in issues["PRICE_CHANGE"].detail
