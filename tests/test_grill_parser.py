"""The cash book, one irregularity at a time, on tiny hand-made sheets."""

from datetime import datetime

import pytest
from conftest import book, grid

from sable.parsers.grill_legacy import parse, parse_quantity
from sable.workbook import open_workbook

D = datetime
TUESDAY = D(2026, 6, 2)


def day(rows, date=TUESDAY, month="JUNE"):
    body = [("DATE", "SALES", "QUANTITY", "AMOUNT"), (date, *rows[0]), *[(None, *r) for r in rows[1:]]]
    return parse(open_workbook(book(month, grid(body))), "grill_2026.xlsx")


def amounts(df, line_type):
    return df.loc[df["line_type"] == line_type, "amount"].tolist()


def rules(issues):
    return [i.rule_id for i in issues]


NORMAL = [
    ("BLACK T", 3, 9000),
    ("COVINA", 1, 3000),
    ("TOTAL", None, 12000),
    ("B/F", None, 5000),
    ("EXP", None, -4000),
    ("SAVINGS", None, -1000),
    ("C/F", None, 12000),
    ("EXPENDITURE", None, None),
    ("OIL", "1 B", 2400),
    ("CHARCOAL", None, 1600),
    ("TOTAL", None, 4000),
]


def test_a_normal_day():
    df, issues = day(NORMAL)
    assert amounts(df, "sale") == [9000, 3000]
    assert df["item"].tolist()[:2] == ["BLACK TILAPIA", "CORVINA (BAR)"]
    assert amounts(df, "opening_cash") == [5000]
    assert amounts(df, "expenses_deducted") == [4000]
    assert amounts(df, "savings") == [1000]
    assert amounts(df, "closing_cash") == [12000]
    assert amounts(df, "expense") == [2400, 1600]
    assert issues == []


def test_two_days_side_by_side_do_not_mix():
    a = [("DATE", "SALES", "QUANTITY", "AMOUNT"), (D(2026, 6, 2), "BLACK T", 1, 3000)]
    b = [("DATE", "SALES", "QUANTITY", "AMOUNT"), (D(2026, 6, 9), "RED T", 2, 6000)]
    df, _ = parse(open_workbook(book("JUNE", grid(a) | grid(b, start_col=8))), "grill_2026.xlsx")
    assert df.groupby("date")["amount"].sum().tolist() == [3000, 6000]


def test_total_that_does_not_add_up_is_reported():
    _, issues = day([("BLACK T", 3, 9000), ("TOTAL", None, 9500)])
    assert rules(issues) == ["TOTAL_MISMATCH"]
    assert (issues[0].expected, issues[0].actual) == (9000, 9500)


def test_unlabelled_subtotal_is_not_a_sale():
    df, issues = day([("BLACK T", 3, 9000), ("RED T", 1, 3000), (None, None, 12000), ("C/F", None, 12000)])
    assert amounts(df, "sale") == [9000, 3000]
    assert issues == []


def test_products_without_amounts_are_recovered_from_the_total():
    df, issues = day(
        [("ROASTING", None, 3000), ("BLACK T", None, None), ("B/F", None, 10000), ("TOTAL", None, 20000)]
    )
    assert amounts(df, "sale") == [3000, 7000]
    assert df.loc[df["amount"] == 7000, "item"].item() == "UNITEMISED"
    assert "MISSING_AMOUNT" in rules(issues)


def test_second_grill_is_kept_apart():
    df, _ = day(
        [
            ("BLACK T", 1, 3000),
            ("TOTAL", None, 3000),
            ("SECOND GRILL", None, None),
            ("BLACK T", 2, 6000),
            ("TOTAL", None, 6000),
            ("TOT SUM", None, 9000),
        ]
    )
    assert df.set_index("station")["amount"].to_dict() == {"MAIN": 3000, "SECOND": 6000}


def test_cash_lines_are_classified():
    df, _ = day(
        [
            ("BLACK T", 1, 90000),
            ("B/F", None, 0),
            ("ROLAND", None, -3000),
            ("BOSS", None, -9000),
            ("MARCE", None, -60000),
            ("DEBT PAID", None, 2000),
            ("CHARCOAL", None, -5000),
        ]
    )
    out = df[df["line_type"] == "cash_out"].set_index("label")["expense_class"].to_dict()
    assert out == {"ROLAND": "people", "BOSS": "owner", "MARCE": "transfer", "CHARCOAL": "operating"}
    assert amounts(df, "cash_in") == [2000]


@pytest.mark.parametrize("typed", [D(2024, 6, 24), D(2027, 6, 24), D(2026, 7, 24), "24/O6/2026"])
def test_mistyped_dates(typed):
    df, issues = day([("BLACK T", 1, 3000)], date=typed)
    assert df["date"].dt.date.unique().tolist() == [D(2026, 6, 24).date()]
    assert rules(issues) == ["DATE_CORRECTED"]


def test_repeated_date_moves_to_the_next_open_day():
    sunday = D(2026, 9, 27)
    rows = [("DATE", "SALES", "QUANTITY", "AMOUNT"), (sunday, "BLACK T", 1, 3000)]
    df, issues = parse(open_workbook(book("SEPTEMBER", grid(rows) | grid(rows, start_col=8))), "grill_2026")
    assert df["date"].dt.day.tolist() == [27, 29]  # the 28th is a Monday
    assert rules(issues) == ["DATE_CORRECTED"]


def test_unknown_label_is_kept_and_reported():
    df, issues = day([("LOBSTER", 1, 3000)])
    assert df["item"].tolist() == ["OTHER"] and rules(issues) == ["UNKNOWN_LABEL"]


@pytest.mark.parametrize(
    "value, expected",
    [
        (3, (3.0, None)),
        ("1 CART ( 25 )", (1.0, "CARTON")),
        ("2C", (2.0, "CARTON")),
        ("15KG", (15.0, "KG")),
        ("2 CONT", (2.0, "BOTTLE")),
        ("1 BAG", (1.0, "BAG")),
        ("1P", (1.0, "PACK")),
        (None, (None, None)),
    ],
)
def test_quantities(value, expected):
    assert parse_quantity(value)[:2] == expected
