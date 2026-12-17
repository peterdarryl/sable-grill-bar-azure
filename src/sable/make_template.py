"""Build the empty clean template, or a filled example from data already in silver."""

from __future__ import annotations

import io

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from .parsers.template import SHEETS
from .vocab import BAR_PRODUCTS, GRILL_PRODUCTS, SUPPLIERS

EXPENSE_ITEMS = [
    *GRILL_PRODUCTS,
    "CHARCOAL",
    "GAS",
    "COOKING OIL",
    "ONION",
    "CARROTS",
    "SPICES",
    "MAGGI",
    "TRANSPORT",
    "TISSUE",
    "OMO",
    "CLEANING",
    "ELECTRICITY BILL",
    "REPAIR",
    "STAFF",
    "OWNER WITHDRAWAL",
]
HELP = [
    "Sable Grill & Bar - monthly workbook",
    "",
    "One row per line. Do not merge cells, rename sheets or change the headings in row 1.",
    "Dates are real dates (2026-12-08). Amounts are plain numbers, never negative.",
    "grill_sales: one row per product per day. station is MAIN or SECOND.",
    "grill_expenses: everything bought or paid from the cash box.",
    "grill_cash: one row per day, with the cash counted at opening and closing.",
    "bar_stock: one row per product per week. week_start is the Monday.",
    "bar_purchases: one row per delivery, with the amount actually paid.",
    "Leave the sheets of the other section empty when you only report one.",
]
LISTS = {
    ("grill_sales", "station"): ["MAIN", "SECOND"],
    ("grill_sales", "product"): list(GRILL_PRODUCTS),
    ("grill_expenses", "item"): EXPENSE_ITEMS,
    ("bar_stock", "product"): list(BAR_PRODUCTS),
    ("bar_purchases", "supplier"): sorted({name for _p, name in SUPPLIERS}),
}


def build(tables: dict[str, pd.DataFrame] | None = None) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "README"
    for i, text in enumerate(HELP, start=1):
        ws.cell(i, 1, text).font = Font(bold=i == 1, size=14 if i == 1 else 11)
    ws.column_dimensions["A"].width = 100
    lists = wb.create_sheet("lists")
    head = PatternFill("solid", fgColor="1F3A4D")
    n_list = 0
    for sheet, columns in SHEETS.items():
        ws = wb.create_sheet(sheet)
        for c, name in enumerate(columns, start=1):
            cell = ws.cell(1, c, name)
            cell.font, cell.fill = Font(bold=True, color="FFFFFF"), head
            cell.alignment = Alignment(horizontal="center")
            ws.column_dimensions[get_column_letter(c)].width = (
                22 if name in ("product", "item", "supplier") else 14
            )
            if (sheet, name) in LISTS:
                n_list += 1
                values = LISTS[(sheet, name)]
                for r, v in enumerate([f"{sheet}.{name}", *values], start=1):
                    lists.cell(r, n_list, v)
                col = get_column_letter(n_list)
                dv = DataValidation("list", formula1=f"lists!${col}$2:${col}${len(values) + 1}")
                dv.errorStyle = "warning"
                ws.add_data_validation(dv)
                dv.add(f"{get_column_letter(c)}2:{get_column_letter(c)}2000")
        ws.freeze_panes = "A2"
        if tables and sheet in tables:
            for r, rec in enumerate(tables[sheet][columns].itertuples(index=False), start=2):
                for c, v in enumerate(rec, start=1):
                    if pd.isna(v):
                        continue
                    if isinstance(v, pd.Timestamp):
                        v = v.to_pydatetime()
                    ws.cell(r, c, v)
                    if hasattr(v, "year"):
                        ws.cell(r, c).number_format = "yyyy-mm-dd"
    lists.sheet_state = "hidden"
    wb.properties.creator = "Sable Grill & Bar"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def example(silver: dict[str, pd.DataFrame], period: str) -> dict[str, pd.DataFrame]:
    """Re-enter one month of the legacy books in the clean layout."""
    year, month = map(int, period.split("-"))
    g = silver["grill_lines"]
    g = g[(g["month"] == month) & (g["date"].dt.year == year)]
    cash = g[g["line_type"].isin(["opening_cash", "cash_in", "savings", "closing_cash"])].pivot_table(
        index="date", columns="line_type", values="amount", aggfunc="sum"
    )
    cash = cash.reindex(columns=["opening_cash", "cash_in", "savings", "closing_cash"]).reset_index()
    bar = {
        k: silver[k][silver[k]["month"] == month]
        for k in ("bar_stock", "bar_purchases", "bar_expenses", "bar_breakage")
    }
    broken = bar["bar_breakage"].groupby(["week_start", "product"])["quantity"].sum().rename("broken_qty")
    sales = g[g["line_type"] == "sale"]
    exp = g[g["line_type"].isin(["expense", "cash_out"])]
    return {
        "grill_sales": sales.rename(columns={"item": "product"}),
        "grill_expenses": exp.assign(item=exp["label"], unit=exp["quantity_unit"])[
            ["date", "item", "quantity", "unit", "amount"]
        ],
        "grill_cash": cash,
        "bar_stock": bar["bar_stock"].join(broken, on=["week_start", "product"]),
        "bar_purchases": bar["bar_purchases"].assign(date=lambda d: d["date"].fillna(d["week_start"])),
        "bar_expenses": bar["bar_expenses"]
        .rename(columns={"week_start": "date"})
        .loc[:, ["date", "label", "amount"]]
        .rename(columns={"label": "item"}),
    }
