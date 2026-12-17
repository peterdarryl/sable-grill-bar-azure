"""Bar weekly stock sheets, legacy layout -> silver tables.

Layout: one sheet per month, weeks side by side. Every week has a stock table
(opening, purchased, total, closing, sold), sometimes a separate wine table, a list
of broken bottles, sometimes a purchase ledger squeezed between the stock columns,
and a typed financial summary. Column order and headings change from month to month,
so columns are found by their headings, never by position.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import pandas as pd

from ..calendar import week_start
from ..issues import Issue
from ..vocab import bar_product, expense_item, supplier
from ..workbook import Sheet, workbook_year

SECTION = "BAR"
PRICE = {"U.PRICE", "UNIT PRICE", "U. PRICE"}
TOTALS = {"TOTAL", "TOTALS", "GRAND TOTAL", "G TOTAL"}
GRAND_TOTALS = {"GRAND TOTAL", "G TOTAL"}
SUMMARY = {
    "REVENUE": "revenue",
    "C.O.G.S": "cogs",
    "GROSS PROFIT": "gross_profit",
    "EXPENSES": "expenses",
    "NET PROFIT": "net_profit",
}
EXPENSE_HEADS = (
    "EXPENSES",
    "EXPENDITURE",
    "WEEKLY EXPENSE",
    "WEEKLY EXPENDITURE",
    "EXPENSES FOR WEEK",
)
STOCK_COLUMNS = [
    "week_start",
    "month",
    "week_no",
    "label",
    "product",
    "category",
    "unit_price",
    "opening_qty",
    "purchased_qty",
    "total_qty",
    "closing_qty",
    "sold_qty",
    "sold_amount",
    "closing_amount",
    "purchases_derived",
    "price_filled",
    "sheet",
    "cell",
]


@dataclass
class Week:
    sheet: Sheet
    no: int  # position inside the month
    header: int
    col: int
    end: int  # last column that belongs to the week
    cols: dict[str, int]
    start: date | None = None
    date_source: str = "purchase date"


def _map_columns(sheet: Sheet, row: int, col: int, end: int) -> dict[str, int]:
    """Read one heading row into {field: column}."""
    cols: dict[str, int] = {}
    last = ""
    for c in range(col, end + 1):
        h = sheet.text(row, c)
        if h is None:
            if c > col + 1:
                break
            continue
        key = None
        if c == col:
            key = "item"
        elif h in PRICE:
            key = "price"
        elif h in ("QUANTITY B/F", "B/F"):
            key = "opening"
        elif h in ("QTY PURCHASED", "QUANTITY PURCHASED"):
            key = "purchased"
        elif h in ("TOTAL QUANTITY", "TOTAL QTY"):
            key = "total"
        elif h in ("CLOSING STOCK", "C/F"):
            key = "closing"
        elif h in ("QUANTITY SOLD", "QTY SOLD", "SOLD"):
            key = "sold"
        elif h == "AMOUNT SOLD":
            key = "sold_amount"
        elif h.startswith("ITEMS"):
            key = "ledger_item"
        elif h == "AMOUNT":
            key = {
                "closing": "closing_amount",
                "sold": "sold_amount",
                "opening": "opening_amount",
                "ledger_item": "ledger_amount",
                "purchased": "purchased_amount",
            }.get(last)
        if key and key not in cols:
            cols[key] = c
            last = key
    # "QTY PURCHASED | AMOUNT" sometimes hides a ledger: dates and supplier names, not values.
    c = cols.get("purchased_amount")
    if c and any(isinstance(sheet.val(r, c), (str, datetime)) for r in range(row + 1, row + 20)):
        cols["ledger_item"] = cols.pop("purchased_amount")
    return cols


def _find_weeks(sheet: Sheet) -> list[Week]:
    heads = []
    for row in range(1, min(10, sheet.n_rows) + 1):
        heads = [
            c
            for c in range(1, sheet.n_cols + 1)
            if sheet.text(row, c) == "ITEM" and sheet.text(row, c + 1) in PRICE
        ]
        if heads:
            break
    weeks = []
    for i, c in enumerate(heads):
        end = heads[i + 1] - 1 if i + 1 < len(heads) else sheet.n_cols
        weeks.append(Week(sheet, i + 1, row, c, end, _map_columns(sheet, row, c, end)))
    return weeks


def _date_weeks(weeks: list[Week], year: int, issues: list[Issue]) -> None:
    """Date each week from its purchase dates; chain the others from their neighbours."""
    for w in weeks:
        c = w.cols.get("ledger_item")
        found = []
        if c:
            found = [
                v.date()
                for r in range(w.header + 1, w.sheet.n_rows + 1)
                if isinstance(v := w.sheet.val(r, c), datetime) and v.year == year
            ]
        if found:
            w.start = week_start(min(found))
    if not any(w.start for w in weeks):
        # No dates at all: the n-th week whose Tuesday falls in the month.
        for w in weeks:
            first = date(year, w.sheet.month, 1)
            first += timedelta(days=(1 - first.weekday()) % 7)
            w.start = week_start(first + timedelta(weeks=w.no - 1))
            w.date_source = "sheet order"
        return
    for i in range(len(weeks) - 1, -1, -1):  # backwards from the first dated week
        if weeks[i].start is None and i + 1 < len(weeks) and weeks[i + 1].start:
            weeks[i].start = weeks[i + 1].start - timedelta(weeks=1)
            weeks[i].date_source = "counted back from next week"
    for prev, cur in zip(weeks, weeks[1:], strict=False):
        if cur.start is None:
            cur.start = prev.start + timedelta(weeks=1)
            cur.date_source = "counted from previous week"
        if cur.start <= prev.start:
            fixed = prev.start + timedelta(weeks=1)
            issues.append(
                Issue(
                    "DATE_CORRECTED",
                    SECTION,
                    fixed,
                    "week",
                    None,
                    None,
                    f"purchase dates put the week at {cur.start}, after {prev.start}",
                    cur.sheet.title,
                    cur.sheet.ref(cur.header, cur.col),
                )
            )
            cur.start = fixed


class _WeekParser:
    def __init__(self, week: Week, issues: list[Issue]):
        self.w, self.s, self.issues = week, week.sheet, issues
        self.stock: list[dict] = []
        self.breakage: list[dict] = []
        self.expenses: list[dict] = []
        self.purchases: list[dict] = []
        self.summary: dict[str, float | None] = dict.fromkeys(SUMMARY.values())
        self.stated: dict[str, float] = {}
        self._has_grand: set[str] = set()

    def issue(self, rule, row, col, item, expected, actual, detail):
        self.issues.append(
            Issue(
                rule,
                SECTION,
                self.w.start,
                item,
                expected,
                actual,
                detail,
                self.s.title,
                self.s.ref(row, col),
            )
        )

    def base(self, row: int, col: int) -> dict:
        return {
            "week_start": self.w.start,
            "month": self.s.month,
            "week_no": self.w.no,
            "sheet": self.s.title,
            "cell": self.s.ref(row, col),
        }

    def run(self) -> None:
        self._stock_table()
        self._side_tables()
        self._ledger()

    # -- stock and wine
    def _stock_table(self) -> None:
        w, s = self.w, self.s
        cols = w.cols
        for row in range(w.header + 1, s.n_rows + 1):
            label = s.text(row, w.col)
            if label is None:
                if "sold_amount" in cols and s.num(row, cols["sold_amount"]) is not None:
                    self._stated_total(row, cols, grand=True)  # total row with its label missing
                continue
            if label.startswith("BROKEN") or "FINANCIAL SUMMARY" in label or label.startswith("EXPEND"):
                break
            if label in TOTALS:
                self._stated_total(row, cols, grand=label in GRAND_TOTALS)
                if label in GRAND_TOTALS:
                    break
                continue
            if label == "WINE INVENTORY":
                continue
            if label == "ITEMS" or label.startswith("WINE INVENTRY"):
                wine = _map_columns(s, row, w.col, w.end)
                if {"closing"} <= wine.keys():
                    cols = wine
                continue
            qty = {
                k: s.num(row, cols[k]) if k in cols else None
                for k in ("opening", "purchased", "total", "closing", "sold")
            }
            price = s.num(row, cols["price"]) if "price" in cols else None
            if all(v is None for v in qty.values()):
                self._stated_total(row, cols, grand=True)  # typed beside the last wine
                continue
            name, cat, known = bar_product(label)
            if not known:
                self.issue("UNKNOWN_LABEL", row, w.col, label, None, None, "kept as written")
            sold_amount, closing_amount = (
                s.num(row, cols[k]) if k in cols else None for k in ("sold_amount", "closing_amount")
            )
            self.stock.append(
                {
                    **self.base(row, w.col),
                    "label": label,
                    "product": name,
                    "category": cat,
                    "unit_price": price,
                    "opening_qty": qty["opening"],
                    "purchased_qty": qty["purchased"],
                    "total_qty": qty["total"],
                    "closing_qty": qty["closing"],
                    "sold_qty": qty["sold"],
                    "sold_amount": sold_amount,
                    "closing_amount": closing_amount,
                }
            )

    def _stated_total(self, row: int, cols: dict[str, int], grand: bool = False) -> None:
        """A grand total replaces the section totals; otherwise sections are added up."""
        for key in ("sold_amount", "closing_amount", "ledger_amount", "ledger_item"):
            if key not in cols or (v := self.s.num(row, cols[key])) is None:
                continue
            key = "ledger_amount" if key == "ledger_item" else key
            if grand:
                self.stated[key] = v
                self._has_grand.add(key)
            elif key not in self._has_grand:
                self.stated[key] = self.stated.get(key, 0.0) + v

    # -- breakage, expenses, summary: label on the left, numbers on the right
    def _side_tables(self) -> None:
        s, w = self.s, self.w
        for col in range(w.col, w.end + 1):
            mode = None
            for row in range(w.header + 1, s.n_rows + 1):
                label = s.text(row, col)
                right = s.num(row, col + 1)
                if label is None:
                    if mode == "expenses" and right is not None:
                        mode = None
                    continue
                if label.startswith("BROKEN BOTTLE") and right is None:
                    mode = "breakage"
                elif label.endswith("FINANCIAL SUMMARY"):
                    mode = "summary"
                elif label in EXPENSE_HEADS and right is None:
                    mode = "expenses"
                elif mode == "summary" and label in SUMMARY:
                    if right is not None:
                        self.summary[SUMMARY[label]] = (
                            abs(right) if label in ("C.O.G.S", "EXPENSES") else right
                        )
                elif label in GRAND_TOTALS and col == w.col:
                    mode = "breakage"  # one month lists breakages here without a heading
                elif label in TOTALS:
                    mode = mode if mode == "summary" else None
                elif mode == "breakage":
                    self._broken(row, col, label)
                elif mode == "expenses" and right is not None:
                    item, cat, cls, known = expense_item(label)
                    if label == "SMALL GUINNESS" or bar_product(label)[2] and not known:
                        item, cat, cls, known = "BROKEN BOTTLES", "Breakage", "operating", True
                    if not known:
                        self.issue("UNKNOWN_LABEL", row, col, label, None, right, "kept as other expense")
                    self.expenses.append(
                        {
                            **self.base(row, col + 1),
                            "label": label,
                            "item": item,
                            "category": cat,
                            "expense_class": cls,
                            "amount": right,
                        }
                    )

    def _broken(self, row: int, col: int, label: str) -> None:
        """The order of quantity / price / amount changes every month: tell them apart by size."""
        if label in ("ITEMS", "QTY"):
            return
        nums = [
            v for c in range(col + 1, min(col + 9, self.w.end + 1)) if (v := self.s.num(row, c)) is not None
        ]
        if not nums:
            return
        qty = min(nums) if len(nums) > 1 else 1.0
        self.breakage.append(
            {
                **self.base(row, col),
                "label": label,
                "product": bar_product(label)[0],
                "quantity": qty,
                "amount": max(nums),
            }
        )

    # -- purchases at cost
    def _ledger(self) -> None:
        cols = self.w.cols
        if "ledger_item" not in cols:
            return
        s, ci = self.s, cols["ledger_item"]
        ca = cols.get("ledger_amount")
        day = None
        pending: dict | None = None
        running = 0.0
        wine = False
        for row in range(self.w.header + 1, s.n_rows + 1):
            main = s.text(row, self.w.col)
            if main and (main.startswith(("BROKEN", "WINE INVENTRY")) or main in GRAND_TOTALS):
                break
            if main in TOTALS or (main or "").startswith(("ITEMS", "WINE")):
                wine = True
                continue
            v = s.val(row, ci)
            amount = s.num(row, ca) if ca else None
            if isinstance(v, datetime):
                day = v.date()
                if amount is None:
                    continue
                v = None
            label = s.text(row, ci) if v is not None else None
            if label is None:
                if not amount:
                    continue
                if abs(amount - running) < 1:  # an unlabelled total closes the ledger
                    break
                if pending is not None:  # "290755 +4020" then its sum on the next line
                    pending["amount"], pending = amount, None
                    running += amount
                    continue
                label = main if wine and main else "(BLANK)"
            if amount is None:
                m = re.search(r"\((\d+)\)", label)
                amount = float(m.group(1)) if m else None
            rec = {
                **self.base(row, ca or ci),
                "date": day,
                "label": label,
                "supplier": supplier(label),
                "amount": amount,
            }
            if amount is None:
                typed = s.text(row, ca) if ca else None
                if typed and "+" in typed:
                    pending = rec
                else:
                    self.issue("PURCHASE_NO_AMOUNT", row, ci, label, None, None, "delivery with no value")
            else:
                running += amount
            self.purchases.append(rec)


def _frame(rows: list[dict], columns: list[str]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    for c in columns:
        if c not in df:
            df[c] = None
    df = df[columns].copy()
    for c in ("week_start", "date"):
        if c in df:
            df[c] = pd.to_datetime(df[c])
    for c in ("amount", "quantity"):
        if c in df:
            df[c] = pd.to_numeric(df[c]).astype(float)
    return df


def complete_stock(stock: pd.DataFrame, issues: list[Issue]) -> pd.DataFrame:
    """Needs every week loaded so far, because gaps are filled from the week before.

    Fill what the sheets leave out: opening, purchases, sold, prices."""
    stock = stock.sort_values(["week_start", "product"], kind="stable").reset_index(drop=True)
    num = [
        "unit_price",
        "opening_qty",
        "purchased_qty",
        "total_qty",
        "closing_qty",
        "sold_qty",
        "sold_amount",
        "closing_amount",
    ]
    stock[num] = stock[num].apply(pd.to_numeric, errors="coerce")
    stock["price_filled"] = stock["unit_price"].isna()
    stock["unit_price"] = stock.groupby("product")["unit_price"].transform(lambda p: p.ffill().bfill())
    for r in stock[stock["price_filled"]].itertuples():
        issues.append(
            Issue(
                "PRICE_MISSING",
                SECTION,
                r.week_start,
                r.product,
                None,
                r.unit_price,
                "last known price used",
                r.sheet,
                r.cell,
            )
        )
    # One sheet writes the closing count in the "total" column: sold + total = opening.
    moved = (
        stock["closing_qty"].isna()
        & stock["purchased_qty"].isna()
        & (stock["total_qty"] + stock["sold_qty"] == stock["opening_qty"])
    )
    stock.loc[moved, "closing_qty"] = stock.loc[moved, "total_qty"]
    stock.loc[moved, "total_qty"] = stock.loc[moved, "opening_qty"]
    prev_close = stock.groupby("product")["closing_qty"].shift()
    derived = stock["opening_qty"].isna() & stock["purchased_qty"].isna() & prev_close.notna()
    stock["purchases_derived"] = derived
    stock.loc[derived, "opening_qty"] = prev_close[derived]
    stock["opening_qty"] = stock["opening_qty"].fillna(stock["total_qty"] - stock["purchased_qty"].fillna(0))
    stock["purchased_qty"] = stock["purchased_qty"].fillna(
        (stock["total_qty"] - stock["opening_qty"]).fillna(0)
    )
    stock["total_qty"] = stock["total_qty"].fillna(stock["opening_qty"] + stock["purchased_qty"])
    # A product listed for the first time with every quantity blank: nothing on the shelf.
    stock[["opening_qty", "total_qty"]] = stock[["opening_qty", "total_qty"]].fillna(0.0)
    # Blank closing beside a typed "sold" means an empty shelf.
    stock["closing_qty"] = stock["closing_qty"].fillna(stock["total_qty"] - stock["sold_qty"].fillna(0))
    stock["sold_qty"] = stock["sold_qty"].fillna(stock["total_qty"] - stock["closing_qty"])
    return stock


def parse(sheets: list[Sheet], name: str = "") -> tuple[dict[str, pd.DataFrame], list[Issue]]:
    year = workbook_year(sheets, name)
    issues: list[Issue] = []
    weeks = [w for s in sheets if s.month for w in _find_weeks(s)]
    _date_weeks(weeks, year, issues)
    parts = []
    for w in weeks:
        p = _WeekParser(w, issues)
        p.run()
        parts.append(p)
    common = ["week_start", "month", "week_no", "label"]
    out = {
        "bar_stock": _frame([r for p in parts for r in p.stock], STOCK_COLUMNS),
        "bar_breakage": _frame(
            [r for p in parts for r in p.breakage],
            [*common, "product", "quantity", "amount", "sheet", "cell"],
        ),
        "bar_expenses": _frame(
            [r for p in parts for r in p.expenses],
            [*common, "item", "category", "expense_class", "amount", "sheet", "cell"],
        ),
        "bar_purchases": _frame(
            [r for p in parts for r in p.purchases], [*common, "date", "supplier", "amount", "sheet", "cell"]
        ),
        "bar_weeks": _frame(
            [
                {
                    "week_start": p.w.start,
                    "month": p.s.month,
                    "week_no": p.w.no,
                    "date_source": p.w.date_source,
                    **{f"typed_{k}": v for k, v in p.summary.items()},
                    "typed_total_sold": p.stated.get("sold_amount"),
                    "typed_total_closing": p.stated.get("closing_amount"),
                    "typed_total_purchases": p.stated.get("ledger_amount"),
                    "sheet": p.s.title,
                }
                for p in parts
            ],
            [
                "week_start",
                "month",
                "week_no",
                "date_source",
                "typed_revenue",
                "typed_cogs",
                "typed_gross_profit",
                "typed_expenses",
                "typed_net_profit",
                "typed_total_sold",
                "typed_total_closing",
                "typed_total_purchases",
                "sheet",
            ],
        ),
    }
    return out, issues
