"""The clean template: one tidy table per sheet, one row per event.

Same silver tables as the legacy parsers, so everything downstream is identical.
"""

from __future__ import annotations

from datetime import date, datetime

import pandas as pd

from ..calendar import week_start
from ..issues import Issue
from ..vocab import bar_product, expense_item, grill_product, norm, supplier
from ..workbook import Sheet
from .bar_legacy import STOCK_COLUMNS, _frame
from .grill_legacy import HANDOVER_THRESHOLD, LINE_COLUMNS

SHEETS: dict[str, list[str]] = {
    "grill_sales": ["date", "station", "product", "quantity", "amount"],
    "grill_expenses": ["date", "item", "quantity", "unit", "amount"],
    "grill_cash": ["date", "opening_cash", "cash_in", "savings", "closing_cash"],
    "bar_stock": [
        "week_start",
        "product",
        "unit_price",
        "opening_qty",
        "purchased_qty",
        "closing_qty",
        "broken_qty",
    ],
    "bar_purchases": ["date", "supplier", "amount"],
    "bar_expenses": ["date", "item", "amount"],
}


class TemplateError(ValueError):
    """The template was changed in a way the pipeline cannot read."""


def is_template(sheets: list[Sheet]) -> bool:
    return any(s.title.lower() in SHEETS for s in sheets)


def _rows(sheet: Sheet, columns: list[str]):
    head = [str(sheet.val(1, c) or "").strip().lower() for c in range(1, sheet.n_cols + 1)]
    missing = [c for c in columns if c not in head]
    if missing:
        raise TemplateError(f"Sheet '{sheet.title}' is missing the column(s): {', '.join(missing)}")
    pos = {c: head.index(c) + 1 for c in columns}
    for row in range(2, sheet.n_rows + 1):
        rec = {c: sheet.val(row, p) for c, p in pos.items()}
        if all(v is None for v in rec.values()):
            continue
        key = columns[0]
        if not isinstance(rec[key], datetime):
            raise TemplateError(f"Sheet '{sheet.title}', row {row}: '{key}' is not a date")
        rec[key] = rec[key].date()
        for c in columns[1:]:
            if c in ("station", "product", "item", "unit", "supplier"):
                continue
            if rec[c] is not None and not isinstance(rec[c], (int, float)):
                raise TemplateError(f"Sheet '{sheet.title}', row {row}: '{c}' is not a number")
        yield row, pos, rec


def parse(sheets: list[Sheet], name: str = "") -> tuple[dict[str, pd.DataFrame], list[Issue]]:
    issues: list[Issue] = []
    by = {s.title.lower(): s for s in sheets if s.title.lower() in SHEETS}
    lines: list[dict] = []
    stock, broken, bar_exp, purchases = [], [], [], []

    def rows(sheet_name: str):
        if sheet_name in by:
            yield from _rows(by[sheet_name], SHEETS[sheet_name])

    def line(d: date, sheet: str, row: int, col: int, **kw) -> None:
        lines.append(
            {
                **dict.fromkeys(LINE_COLUMNS),
                "date": d,
                "month": d.month,
                "station": "",
                "item": "",
                "category": "",
                "expense_class": "",
                "is_formula": False,
                "sheet": sheet,
                "cell": Sheet.ref(row, col),
                **kw,
            }
        )

    def unknown(section: str, d: date, label: str, amount, sheet: str, row: int) -> None:
        issues.append(
            Issue("UNKNOWN_LABEL", section, d, label, None, amount, "kept as written", sheet, f"B{row}")
        )

    for row, pos, r in rows("grill_sales"):
        label = norm(r["product"] or "(BLANK)")
        prod = grill_product(label)
        if prod is None:
            unknown("GRILL", r["date"], label, r["amount"], "grill_sales", row)
        line(
            r["date"],
            "grill_sales",
            row,
            pos["amount"],
            line_type="sale",
            station=norm(r["station"] or "MAIN"),
            label=label,
            item=(prod or ("OTHER", ""))[0],
            category=(prod or ("", "Other"))[1],
            quantity=r["quantity"],
            amount=r["amount"],
        )
    for row, pos, r in rows("grill_expenses"):
        label = norm(r["item"] or "(BLANK)")
        item, cat, cls, known = expense_item(label)
        if not known:
            unknown("GRILL", r["date"], label, r["amount"], "grill_expenses", row)
        if cls == "people" and (r["amount"] or 0) >= HANDOVER_THRESHOLD:
            item, cat, cls = "CASH HANDOVER", "Transfer", "transfer"
        line(
            r["date"],
            "grill_expenses",
            row,
            pos["amount"],
            line_type="expense",
            label=label,
            item=item,
            category=cat,
            expense_class=cls,
            quantity=r["quantity"],
            quantity_unit=norm(r["unit"]) if r["unit"] else None,
            amount=r["amount"],
        )
    for row, pos, r in rows("grill_cash"):
        for col in ("opening_cash", "cash_in", "savings", "closing_cash"):
            if r[col] is not None:
                line(
                    r["date"],
                    "grill_cash",
                    row,
                    pos[col],
                    line_type=col,
                    label=col.upper(),
                    amount=float(r[col]),
                )

    def wk(d: date, sheet: str, row: int) -> dict:
        w = week_start(d)
        return {
            "week_start": w,
            "month": date.fromordinal(w.toordinal() + 3).month,
            "week_no": None,
            "sheet": sheet,
            "cell": f"A{row}",
        }

    for row, _pos, r in rows("bar_stock"):
        label = norm(r["product"] or "(BLANK)")
        prod, cat, known = bar_product(label)
        if not known:
            unknown("BAR", week_start(r["week_start"]), label, None, "bar_stock", row)
        base = wk(r["week_start"], "bar_stock", row)
        total = (r["opening_qty"] or 0) + (r["purchased_qty"] or 0)
        stock.append(
            {
                **base,
                "label": label,
                "product": prod,
                "category": cat,
                "unit_price": r["unit_price"],
                "opening_qty": r["opening_qty"],
                "purchased_qty": r["purchased_qty"] or 0,
                "total_qty": total,
                "closing_qty": r["closing_qty"] if r["closing_qty"] is not None else total,
            }
        )
        if r["broken_qty"]:
            broken.append(
                {
                    **base,
                    "label": label,
                    "product": prod,
                    "quantity": r["broken_qty"],
                    "amount": r["broken_qty"] * (r["unit_price"] or 0),
                }
            )
    for row, _pos, r in rows("bar_purchases"):
        label = norm(r["supplier"] or "(BLANK)")
        purchases.append(
            {
                **wk(r["date"], "bar_purchases", row),
                "label": label,
                "date": r["date"],
                "supplier": supplier(label),
                "amount": r["amount"],
            }
        )
    for row, _pos, r in rows("bar_expenses"):
        label = norm(r["item"] or "(BLANK)")
        item, cat, cls, known = expense_item(label)
        if not known:
            unknown("BAR", week_start(r["date"]), label, r["amount"], "bar_expenses", row)
        bar_exp.append(
            {
                **wk(r["date"], "bar_expenses", row),
                "label": label,
                "item": item,
                "category": cat,
                "expense_class": cls,
                "amount": r["amount"],
            }
        )

    common = ["week_start", "month", "week_no", "label"]
    weeks = {}
    for s in stock:
        weeks.setdefault(
            s["week_start"],
            {
                "week_start": s["week_start"],
                "month": s["month"],
                "week_no": None,
                "date_source": "template",
                "sheet": "bar_stock",
            },
        )
    typed = [
        "typed_revenue",
        "typed_cogs",
        "typed_gross_profit",
        "typed_expenses",
        "typed_net_profit",
        "typed_total_sold",
        "typed_total_closing",
        "typed_total_purchases",
    ]
    grill = pd.DataFrame(lines, columns=LINE_COLUMNS)
    grill["date"] = pd.to_datetime(grill["date"])
    grill["amount"] = pd.to_numeric(grill["amount"])
    grill["quantity"] = pd.to_numeric(grill["quantity"])
    return {
        "grill_lines": grill,
        "bar_stock": _frame(stock, STOCK_COLUMNS),
        "bar_breakage": _frame(broken, [*common, "product", "quantity", "amount", "sheet", "cell"]),
        "bar_expenses": _frame(
            bar_exp, [*common, "item", "category", "expense_class", "amount", "sheet", "cell"]
        ),
        "bar_purchases": _frame(purchases, [*common, "date", "supplier", "amount", "sheet", "cell"]),
        "bar_weeks": _frame(
            list(weeks.values()), ["week_start", "month", "week_no", "date_source", *typed, "sheet"]
        ),
    }, issues
