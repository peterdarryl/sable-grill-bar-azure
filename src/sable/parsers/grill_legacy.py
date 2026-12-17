"""Grill daily cash book, legacy layout -> silver long table.

Layout: one sheet per month. Days are stacked vertically inside 4-column blocks
(date, description, quantity, amount) and the blocks sit side by side. Each day is:

    SALES lines .. TOTAL .. B/F .. EXPENDITURE -x .. SAVINGS -x .. C/F
    EXPENDITURE (heading) .. itemised lines .. TOTAL

The parser walks each block top to bottom as a small state machine and writes one
row per meaningful cell, with the sheet and cell it came from.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import pandas as pd

from ..issues import Issue
from ..vocab import expense_item, grill_product, is_person
from ..workbook import Sheet, workbook_year

SECTION = "GRILL"

HANDOVER_THRESHOLD = 50_000

HEADINGS = {"DATE", "SALES", "DESCRIPTION", "QUANTITY", "QTY", "AMOUNT"}
EXPENSE_WORDS = {"EXPENDITURE", "EXPENDITURR", "EXPENSES", "EXP", "EXPENSE"}
TOTAL_WORDS = {"TOTAL", "TOTALS", "TOATL", "TOTA", "SUM", "TOT SUM", "GRAND TOTAL"}
OPENING = {"B/F", "PREVIOUS B/F"}
CLOSING = {"C/F"}
SAVING = {"SAVING", "SAVINGS"}
SECOND_GRILL = {"SECOND GRILL", "2ND GRILL", "2ND"}

LINE_COLUMNS = [
    "date",
    "month",
    "line_type",
    "station",
    "label",
    "item",
    "category",
    "expense_class",
    "quantity",
    "quantity_unit",
    "quantity_text",
    "amount",
    "is_formula",
    "sheet",
    "cell",
]


@dataclass
class Day:
    raw_date: object
    row: int
    col: int
    date: date | None = None
    rows: list[int] = field(default_factory=list)


def parse_quantity(value: object) -> tuple[float | None, str | None, str | None]:
    """('1 CART ( 25 )') -> (1.0, 'CARTON', '1 CART ( 25 )'). Numbers have no unit."""
    if value is None:
        return None, None, None
    if isinstance(value, (int, float)):
        return float(value), None, None
    text = re.sub(r"\s+", " ", str(value)).strip()
    m = re.match(r"(\d+(?:\.\d+)?)\s*([A-Z]*)", text.upper())
    if not m:
        return None, None, text
    qty, unit = float(m.group(1)), m.group(2)
    if unit.startswith("K"):
        unit = "KG"
    elif unit.startswith("C") and not unit.startswith("CON"):
        unit = "CARTON"
    elif unit.startswith(("B", "CON")):
        unit = "BAG" if unit.startswith("BAG") else "BOTTLE"
    elif unit.startswith(("P", "SACHET")):
        unit = "PACK"
    else:
        unit = None
    return qty, unit, text


def _as_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", value.strip().upper().replace("O", "0"))
        if m:
            d, mth, y = map(int, m.groups())
            try:
                return date(y, mth, d)
            except ValueError:
                return None
    return None


def _find_days(sheet: Sheet) -> list[Day]:
    """Every date cell that has a description to its right, block by block."""
    days = []
    for col in range(1, sheet.n_cols + 1):
        for row in range(1, sheet.n_rows + 1):
            v = sheet.val(row, col)
            if _as_date(v) is not None and sheet.text(row, col + 1):
                days.append(Day(v, row, col))
    return days


def _assign_rows(sheet: Sheet, days: list[Day]) -> None:
    """A day owns the rows from its date to just above the next day's headings."""
    for i, day in enumerate(days):
        nxt = days[i + 1] if i + 1 < len(days) and days[i + 1].col == day.col else None
        end = sheet.n_rows
        if nxt:
            end = nxt.row - 1
            while end > day.row and (
                sheet.text(end, day.col + 1) in {"SALES", "DESCRIPTION"}
                or sheet.text(end, day.col + 1) is None
                and sheet.num(end, day.col + 3) is None
            ):
                end -= 1
        day.rows = list(range(day.row, end + 1))


def _fix_dates(days: list[Day], month: int, year: int, sheet: Sheet, issues: list[Issue]) -> None:
    """Typos in dates: wrong year, wrong month, day repeated."""
    seen: set[date] = set()
    previous: date | None = None
    for day in days:
        typed = _as_date(day.raw_date)
        assert typed is not None
        fixed = typed
        why = []
        if isinstance(day.raw_date, str):
            why.append("date stored as text")
        if fixed.year != year or fixed.month != month:
            why.append("year or month outside the sheet")
            fixed = date(year, month, min(typed.day, 28) if typed.day > 28 else typed.day)
        if fixed in seen and previous is not None:
            why.append("date used twice")
            fixed = previous + timedelta(days=1)
            while fixed.weekday() == 0 or fixed in seen:
                fixed += timedelta(days=1)
        if why:
            issues.append(
                Issue(
                    "DATE_CORRECTED",
                    SECTION,
                    fixed,
                    "date",
                    None,
                    None,
                    f"{'; '.join(why)}: {str(day.raw_date)[:10]} read as {fixed}",
                    sheet.title,
                    sheet.ref(day.row, day.col),
                )
            )
        day.date = fixed
        seen.add(fixed)
        previous = fixed


class _DayParser:
    """State machine for one day."""

    def __init__(self, sheet: Sheet, day: Day, issues: list[Issue]):
        self.s, self.day, self.issues = sheet, day, issues
        self.out: list[dict] = []
        self.state = "sales"
        self.station = "MAIN"
        self.running = 0.0  # every amount since the start, as the book adds it up
        self.sales = 0.0
        self.station_sales = 0.0
        self.listed = 0.0
        self.no_amount: list[int] = []
        self.closed = False

    # -- helpers
    def emit(
        self,
        row: int,
        line_type: str,
        label: str,
        amount: float | None,
        item: str = "",
        category: str = "",
        expense_class: str = "",
        with_qty: bool = False,
    ) -> None:
        c = self.day.col
        qty, unit, text = parse_quantity(self.s.val(row, c + 2)) if with_qty else (None,) * 3
        if qty is not None and qty < 0:
            self.issue("NEGATIVE_VALUE", row, label, None, qty, "quantity below zero, sign removed")
            qty = abs(qty)
        self.out.append(
            {
                "date": self.day.date,
                "month": self.s.month,
                "line_type": line_type,
                "station": self.station if line_type == "sale" else "",
                "label": label,
                "item": item,
                "category": category,
                "expense_class": expense_class,
                "quantity": qty,
                "quantity_unit": unit,
                "quantity_text": text,
                "amount": amount,
                "is_formula": self.s.is_formula(row, c + 3),
                "sheet": self.s.title,
                "cell": self.s.ref(row, c + 3),
            }
        )

    def issue(self, rule: str, row: int, item: str, expected, actual, detail: str) -> None:
        self.issues.append(
            Issue(
                rule,
                SECTION,
                self.day.date,
                item,
                expected,
                actual,
                detail,
                self.s.title,
                self.s.ref(row, self.day.col + 3),
            )
        )

    def check_total(self, row: int, what: str, expected: float, actual: float) -> None:
        if abs(expected - actual) >= 1:
            self.issue(
                "TOTAL_MISMATCH",
                row,
                what,
                expected,
                actual,
                f"{what}: lines add up to {expected:,.0f}, total says {actual:,.0f}",
            )

    # -- states
    def run(self) -> list[dict]:
        c = self.day.col
        for row in self.day.rows:
            label = self.s.text(row, c + 1)
            amount = self.s.num(row, c + 3)
            if label is None and amount is None:
                continue
            if label in HEADINGS and amount is None:
                continue
            if label in SECOND_GRILL and amount is None:
                self.station, self.station_sales, self.state = "SECOND", 0.0, "sales"
                continue
            if label in EXPENSE_WORDS and amount is None:
                self.state = "expenses"
                continue
            getattr(self, f"_{self.state}")(row, label, amount)
        return self.out

    def _cash_line(self, row: int, label: str | None, amount: float | None) -> bool:
        """Lines that mean the same thing wherever they appear. True when handled."""
        if label in OPENING:
            if amount is not None:
                self.emit(row, "opening_cash", label, amount)
                self.running += amount
                if self.state == "sales":
                    self.state = "cash"
            return True
        if label in CLOSING:
            if amount is not None and not self.closed:
                # A C/F written as a negative still means cash carried forward.
                real_deficit = amount < 0 and self.running < 0
                self.emit(row, "closing_cash", label, amount if real_deficit else abs(amount))
                self.closed = True
            return True
        if label in SAVING:
            if amount is not None:
                self.emit(row, "savings", label, abs(amount))
                self.running -= abs(amount)
            return True
        return False

    def _subtotal(self, row: int, label: str | None, amount: float) -> bool:
        """A TOTAL, or an unlabelled number equal to something already added up."""
        known = (self.sales, self.station_sales, self.running)
        if label is None:
            return any(k and abs(amount - k) < 1 for k in known)
        if label not in TOTAL_WORDS:
            return False
        if not any(abs(amount - k) < 1 for k in known):
            if self.no_amount and amount > self.running:
                # Products listed without amounts: the total is the only evidence of the sale.
                gap = amount - self.running
                self.emit(row, "sale", "UNITEMISED SALES", gap, "UNITEMISED", "Unitemised")
                self.sales += gap
                self.station_sales += gap
                self.running += gap
                self.no_amount = []
            else:
                nearest = min(known, key=lambda k: abs(amount - k))
                self.check_total(row, "sales total", nearest, amount)
        return True

    def _sales(self, row: int, label: str | None, amount: float | None) -> None:
        if self._cash_line(row, label, amount):
            return
        if label in EXPENSE_WORDS:
            self.state = "cash"
            self._cash(row, label, amount)
            return
        if amount is None:
            if label and label not in TOTAL_WORDS:
                self.no_amount.append(row)
                self.issue("MISSING_AMOUNT", row, label, None, None, f"{label} sold, no amount written")
            return
        if self._subtotal(row, label, amount):
            return
        if amount < 0:
            self._cash(row, label, amount)
            return
        if label in SECOND_GRILL:
            self.station = "SECOND"
            self.emit(row, "sale", label, amount, "UNITEMISED", "Unitemised")
            self.station = "MAIN"
        else:
            product = grill_product(label) if label else None
            if product is None:
                if label and (label.startswith("DEBT") or is_person(label) or "HOUSE" in label):
                    self._cash(row, label, amount)
                    return
                rule = "UNKNOWN_LABEL" if label else "UNLABELLED_AMOUNT"
                self.issue(rule, row, label or "(blank)", None, amount, "kept as other sales")
                product = ("OTHER", "Other")
            self.emit(row, "sale", label or "(blank)", amount, *product, with_qty=True)
        self.sales += amount
        self.station_sales += amount
        self.running += amount

    def _cash(self, row: int, label: str | None, amount: float | None) -> None:
        if amount is None or self._cash_line(row, label, amount):
            return
        if self._subtotal(row, label, amount):
            return
        if label in SECOND_GRILL:
            self.station = "SECOND"
            self.emit(row, "sale", label, amount, "UNITEMISED", "Unitemised")
            self.station = "MAIN"
            self.sales += amount
            self.running += amount
        elif label in EXPENSE_WORDS or (label is None and amount < 0 and not self._has("expenses_deducted")):
            self.emit(row, "expenses_deducted", label or "(blank)", abs(amount))
            self.running -= abs(amount)
        elif amount < 0:
            item, cat, cls, known = (
                expense_item(label) if label else ("UNLABELLED", "Other", "operating", True)
            )
            if label is None:
                self.issue("UNLABELLED_AMOUNT", row, "(blank)", None, amount, "cash out with no description")
            elif label == "CUSTOMER LEFT":
                item, cat, cls = "UNPAID CUSTOMER", "Other", "operating"
            elif not known:
                self.issue("UNKNOWN_LABEL", row, label, None, amount, "kept as other expense")
            self.emit(row, "cash_out", label or "(blank)", abs(amount), item, cat, cls)
            self.running += amount
        elif label and not self.closed and abs(amount - self.running) < 1:
            self.emit(row, "closing_cash", label, amount)  # balance handed to a named person
            self.closed = True
        elif label and not (label.startswith("DEBT") or is_person(label) or "HOUSE" in label):
            # A purchase written without its minus sign: it still left the cash box.
            item, cat, cls, _known = expense_item(label)
            self.emit(row, "cash_out", label, amount, item, cat, cls)
            self.running -= amount
        else:
            if label is None:
                self.issue("UNLABELLED_AMOUNT", row, "(blank)", None, amount, "cash in with no description")
            self.emit(row, "cash_in", label or "(blank)", amount, "DEBT OR TRANSFER IN", "Other")
            self.running += amount

    def _expenses(self, row: int, label: str | None, amount: float | None) -> None:
        if self._cash_line(row, label, amount):
            return
        if amount is None:
            if label and label not in TOTAL_WORDS:
                self.issue("MISSING_AMOUNT", row, label, None, None, f"{label} bought, no amount written")
            return
        if label in TOTAL_WORDS or (label is None and abs(amount - self.listed) < 1):
            self.check_total(row, "expenses total", self.listed, amount)
            self.state = "after"
            return
        if label is None:
            self.issue("UNLABELLED_AMOUNT", row, "(blank)", None, amount, "expense with no description")
            item, cat, cls = "UNLABELLED", "Other", "operating"
        else:
            item, cat, cls, known = expense_item(label)
            if not known:
                self.issue("UNKNOWN_LABEL", row, label, None, amount, "kept as other expense")
        self.emit(row, "expense", label or "(blank)", amount, item, cat, cls, with_qty=True)
        self.listed += amount

    def _after(self, row: int, label: str | None, amount: float | None) -> None:
        """Below the expenses total: reconciliation notes. Kept, never counted."""
        if amount is None or self._cash_line(row, label, amount):
            return
        if label in EXPENSE_WORDS:
            return
        self.emit(row, "memo", label or "(blank)", amount)

    def _has(self, line_type: str) -> bool:
        return any(r["line_type"] == line_type for r in self.out)


def parse(sheets: list[Sheet], name: str = "") -> tuple[pd.DataFrame, list[Issue]]:
    """All days of all month sheets -> (silver_grill_lines, parse issues)."""
    year = workbook_year(sheets, name)
    issues: list[Issue] = []
    rows: list[dict] = []
    for sheet in sheets:
        if sheet.month is None:  # e.g. EMPLOYEE'S DATA
            continue
        days = _find_days(sheet)
        _assign_rows(sheet, days)
        _fix_dates(days, sheet.month, year, sheet, issues)
        for day in days:
            rows.extend(_DayParser(sheet, day, issues).run())
    df = pd.DataFrame(rows, columns=LINE_COLUMNS)
    df["date"] = pd.to_datetime(df["date"])
    # Nobody earns this much in a day here: it is cash being moved, not a cost.
    moved = (df["expense_class"] == "people") & (df["amount"] >= HANDOVER_THRESHOLD)
    df.loc[moved, ["item", "category", "expense_class"]] = ["CASH HANDOVER", "Transfer", "transfer"]
    return df, issues
