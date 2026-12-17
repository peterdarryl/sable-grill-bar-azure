"""Data-quality issue record and the catalogue of rules."""

from __future__ import annotations

from dataclasses import asdict, dataclass

import pandas as pd

# rule_id: (severity, title, what it means for the business)
RULES: dict[str, tuple[str, str, str]] = {
    # dates and coverage
    "DATE_CORRECTED": (
        "warning",
        "Date typed wrong",
        "Year, month or day was mistyped; the date was inferred from the sheet and its neighbours.",
    ),
    "MISSING_DAY": (
        "warning",
        "Open day without a record",
        "The business opens Tuesday to Sunday; nothing was written for this day.",
    ),
    "CLOSED_DAY_RECORD": ("info", "Record on a closed day", "Activity was written on a Monday."),
    "MISSING_WEEK": (
        "critical",
        "Bar week without a stock sheet",
        "No stock count for the week, so its sales are unknown.",
    ),
    # grill cash book
    "CASH_GAP": (
        "critical",
        "Opening cash differs from previous closing",
        "Cash changed between two working days with no written reason.",
    ),
    "CASH_OPENING_MISSING": (
        "warning",
        "Opening cash not written",
        "B/F is missing, so the day cannot be checked against the one before.",
    ),
    "CASH_CLOSING_MISSING": (
        "warning",
        "Closing cash not written",
        "C/F is missing; the closing balance was calculated.",
    ),
    "CASH_BALANCE": (
        "critical",
        "Closing cash does not add up",
        "Opening + sales - cash out does not give the C/F written.",
    ),
    "NEGATIVE_CASH": (
        "warning",
        "Negative cash balance",
        "A cash box cannot hold less than zero: someone paid from outside the box.",
    ),
    "TOTAL_MISMATCH": (
        "warning",
        "Typed total differs from its lines",
        "The total written does not match the lines above it.",
    ),
    "EXPENSE_MISMATCH": (
        "warning",
        "Expenses deducted differ from expenses listed",
        "The cash line and the itemised list disagree.",
    ),
    "EXPENSE_NOT_LISTED": (
        "warning",
        "Expenses deducted without a list",
        "Cash left the box with no breakdown.",
    ),
    "MISSING_AMOUNT": (
        "warning",
        "Line without an amount",
        "A product or expense was written without money next to it.",
    ),
    "UNLABELLED_AMOUNT": ("info", "Amount without a description", "Money was written with no label."),
    "NEGATIVE_VALUE": ("warning", "Negative quantity", "A quantity below zero is impossible."),
    "FISH_COST_OUTLIER": (
        "warning",
        "Fish purchases out of line with fish sales",
        "The month's fish cost is far from the usual share of sales: purchases are probably missing, so profit is overstated.",
    ),
    "LARGE_HANDOVER": (
        "warning",
        "Large cash handover recorded as an expense",
        "Cash given to a person, not a cost of running the grill.",
    ),
    # bar stock sheets
    "STOCK_GAP": (
        "critical",
        "Opening stock differs from previous closing",
        "Bottles appeared or vanished between two weekly counts.",
    ),
    "NEGATIVE_SOLD": (
        "critical",
        "Negative quantity sold",
        "Closing stock is larger than everything available: a counting or typing error.",
    ),
    "NEGATIVE_PURCHASE": (
        "critical",
        "Negative quantity purchased",
        "Opening stock is larger than the total available.",
    ),
    "STOCK_FORMULA": (
        "critical",
        "Stock line does not add up",
        "Opening + purchased - closing is not the quantity sold written.",
    ),
    "LINE_VALUE": (
        "warning",
        "Line value is not price x quantity",
        "The amount sold was typed and does not match.",
    ),
    "REVENUE_MISMATCH": (
        "critical",
        "Typed revenue differs from stock lines",
        "The weekly summary disagrees with the sheet above it.",
    ),
    "COGS_MISMATCH": (
        "critical",
        "Typed C.O.G.S. does not follow the owner's formula",
        "Opening stock + purchases - closing stock gives another figure.",
    ),
    "COGS_OUTLIER": (
        "warning",
        "Purchase cost out of line",
        "Purchases cost less than 65% or more than 95% of their selling value: a delivery or bonus is probably missing or misplaced.",
    ),
    "PROFIT_ARITHMETIC": (
        "warning",
        "Summary does not add up",
        "Revenue - C.O.G.S. - expenses is not the net profit written.",
    ),
    "BREAKAGE_MISMATCH": (
        "info",
        "Broken bottles total differs from its lines",
        "The breakage list does not add up.",
    ),
    "PRICE_CHANGE": ("info", "Selling price changed", "Price differs from the previous week."),
    "PRICE_MISSING": ("info", "Price not written", "The last known price was used."),
    "PURCHASE_NO_AMOUNT": ("info", "Purchase without an amount", "A delivery was written with no value."),
    "UNKNOWN_LABEL": ("info", "Unknown label", "Not in the vocabulary yet: kept as written."),
}


@dataclass
class Issue:
    rule_id: str
    section: str
    date: object  # datetime.date of the day, or Monday of the week
    item: str
    expected: float | None
    actual: float | None
    detail: str
    sheet: str = ""
    cell: str = ""


ISSUE_COLUMNS = [
    "rule_id",
    "severity",
    "section",
    "date",
    "item",
    "expected",
    "actual",
    "difference",
    "detail",
    "sheet",
    "cell",
]


def issues_frame(issues: list[Issue]) -> pd.DataFrame:
    df = pd.DataFrame([asdict(i) for i in issues], columns=list(Issue.__dataclass_fields__))
    df["severity"] = df["rule_id"].map(lambda r: RULES[r][0]).astype("object")
    df["expected"] = pd.to_numeric(df["expected"], errors="coerce")
    df["actual"] = pd.to_numeric(df["actual"], errors="coerce")
    df["difference"] = df["actual"] - df["expected"]
    df["date"] = pd.to_datetime(df["date"])
    return df[ISSUE_COLUMNS]
