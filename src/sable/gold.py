"""Silver -> gold: a star schema plus ready-made weekly and monthly KPIs."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from .calendar import is_open, open_days, week_start
from .issues import RULES, Issue, issues_frame
from .parsers.bar_legacy import complete_stock
from .quality import bar_issues, bar_stock_values, bar_weeks, grill_days, grill_issues
from .vocab import BAR_PRODUCTS, GRILL_PRODUCT_CATEGORY

NOT_ITEMISED = ("NOT ITEMISED", "Not itemised", "operating")


def date_key(values: pd.Series) -> pd.Series:
    return pd.to_datetime(values).dt.strftime("%Y%m%d").astype("int64")


def build(silver: dict[str, pd.DataFrame], parse_issues: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Every gold table from every silver row loaded so far."""
    lines, stock_raw = silver["grill_lines"], silver["bar_stock"]
    found: list[Issue] = []
    days = grill_days(lines)
    stock = bar_stock_values(complete_stock(stock_raw, found))
    weeks = bar_weeks(
        stock, silver["bar_weeks"], silver["bar_purchases"], silver["bar_expenses"], silver["bar_breakage"]
    )
    found += grill_issues(lines, days) + bar_issues(stock, weeks, silver["bar_breakage"])
    issues = pd.concat([f for f in (parse_issues, issues_frame(found)) if len(f)], ignore_index=True)
    issues = issues.sort_values(["date", "section", "rule_id", "sheet", "cell", "item"], kind="stable")

    expenses = pd.concat([_grill_expenses(lines, days), _bar_expenses(silver, weeks)], ignore_index=True)
    expenses = expenses[expenses["amount"] != 0]
    purchases = silver["bar_purchases"].dropna(subset=["amount"]).copy()
    purchases["date"] = purchases["date"].fillna(purchases["week_start"])

    gold: dict[str, pd.DataFrame] = {}
    gold["dim_date"] = _dim_date([days["date"], weeks["week_start"], purchases["date"], issues["date"]])
    gold["dim_product"] = _dim_product(lines, stock)
    items = (
        expenses[["item", "category", "expense_class"]]
        .drop_duplicates()
        .sort_values(["item", "category"])
        .reset_index(drop=True)
    )
    items.insert(0, "expense_item_key", items.index + 1)
    gold["dim_expense_item"] = items
    sup = pd.DataFrame({"supplier": sorted(purchases["supplier"].unique())})
    sup.insert(0, "supplier_key", sup.index + 1)
    gold["dim_supplier"] = sup
    gold["dim_dq_rule"] = pd.DataFrame(
        [(k, *v) for k, v in RULES.items()], columns=["rule_id", "severity", "title", "meaning"]
    )

    product_key = gold["dim_product"].set_index(["section", "product"])["product_key"]
    sales = lines[lines["line_type"] == "sale"]
    gold["fact_grill_sales"] = pd.DataFrame(
        {
            "date_key": date_key(sales["date"]),
            "product_key": [product_key[("GRILL", p)] for p in sales["item"]],
            "station": sales["station"],
            "quantity": sales["quantity"],
            "amount": sales["amount"],
            "source_sheet": sales["sheet"],
            "source_cell": sales["cell"],
        }
    )
    gold["fact_expense"] = pd.DataFrame(
        {
            "date_key": date_key(expenses["date"]),
            "section": expenses["section"],
            "expense_item_key": expenses.merge(items, how="left")["expense_item_key"].to_numpy(),
            "quantity": expenses["quantity"],
            "quantity_unit": expenses["quantity_unit"],
            "amount": expenses["amount"],
            "source_sheet": expenses["sheet"],
            "source_cell": expenses["cell"],
        }
    )
    cash = [
        "opening_cash",
        "sales",
        "cash_in",
        "expenses_paid",
        "cash_out",
        "savings",
        "closing_cash_typed",
        "closing_cash_calc",
        "previous_closing",
        "cash_gap",
    ]
    gold["fact_grill_cash_day"] = pd.concat([date_key(days["date"]).rename("date_key"), days[cash]], axis=1)
    gold["fact_bar_stock_week"] = pd.DataFrame(
        {
            "week_key": date_key(stock["week_start"]),
            "product_key": [product_key[("BAR", p)] for p in stock["product"]],
            "unit_price": stock["unit_price"],
            "opening_qty": stock["opening_qty"],
            "purchased_qty": stock["purchased_qty"],
            "closing_qty": stock["closing_qty"],
            "sold_qty": stock["sold_qty_calc"],
            "sold_amount": stock["sold_amount_calc"],
            "sold_amount_typed": stock["sold_amount"],
            "closing_value": stock["closing_value"],
            "source_sheet": stock["sheet"],
            "source_cell": stock["cell"],
        }
    )
    gold["fact_bar_purchase"] = pd.DataFrame(
        {
            "date_key": date_key(purchases["date"]),
            "week_key": date_key(purchases["week_start"]),
            "supplier_key": purchases["supplier"].map(sup.set_index("supplier")["supplier_key"]),
            "amount": purchases["amount"],
            "source_sheet": purchases["sheet"],
            "source_cell": purchases["cell"],
        }
    )
    cols = [
        "typed_revenue",
        "typed_cogs",
        "typed_gross_profit",
        "typed_expenses",
        "typed_net_profit",
        "revenue_calc",
        "opening_stock_value",
        "closing_stock_value",
        "purchases_cost",
        "purchases_source",
        "cost_ratio",
        "cogs_owner_method",
        "cogs_restated",
        "gross_profit_restated",
        "operating_expenses",
        "net_profit_restated",
        "breakage_amount",
        "owner_withdrawals",
        "date_source",
    ]
    gold["fact_bar_week"] = pd.concat([date_key(weeks["week_start"]).rename("week_key"), weeks[cols]], axis=1)
    gold["kpi_week"], gold["kpi_month"] = _kpis(days, expenses, weeks)
    gold["fact_dq_issue"] = pd.DataFrame(
        {
            "issue_id": range(1, len(issues) + 1),
            "rule_id": issues["rule_id"].to_numpy(),
            "section": issues["section"].to_numpy(),
            "date_key": date_key(issues["date"]).to_numpy(),
            "item": issues["item"].to_numpy(),
            "expected": issues["expected"].to_numpy(),
            "actual": issues["actual"].to_numpy(),
            "difference": issues["difference"].to_numpy(),
            "detail": issues["detail"].to_numpy(),
            "source_sheet": issues["sheet"].to_numpy(),
            "source_cell": issues["cell"].to_numpy(),
        }
    )
    return {name: df.reset_index(drop=True) for name, df in gold.items()}


def _dim_date(series: list[pd.Series]) -> pd.DataFrame:
    stamps = pd.concat([pd.to_datetime(s) for s in series if len(s)])
    first, last = week_start(stamps.min().replace(day=1)), stamps.max()
    d = pd.DataFrame({"date": pd.date_range(first, last + pd.Timedelta(days=6))})
    d.insert(0, "date_key", date_key(d["date"]))
    d["year"], d["month"] = d["date"].dt.year, d["date"].dt.month
    d["month_start"] = d["date"].dt.to_period("M").dt.start_time
    d["month_name"], d["day_name"] = d["date"].dt.strftime("%b"), d["date"].dt.strftime("%a")
    d["day_of_week"] = d["date"].dt.weekday + 1
    d["week_start"] = [pd.Timestamp(week_start(x)) for x in d["date"]]
    d["is_open"] = [is_open(x) for x in d["date"]]
    return d


def _dim_product(lines: pd.DataFrame, stock: pd.DataFrame) -> pd.DataFrame:
    """Vocabulary first, so keys stay stable when months are added; unknown labels after."""
    known = [("GRILL", p, c) for p, c in GRILL_PRODUCT_CATEGORY.items()]
    known += [("GRILL", "UNITEMISED", "Unitemised"), ("GRILL", "OTHER", "Other")]
    known += [("BAR", p, c) for p, (c, _a) in BAR_PRODUCTS.items()]
    seen = {(s, p) for s, p, _ in known}
    sales = lines[lines["line_type"] == "sale"]
    extra = {("GRILL", p, c) for p, c in zip(sales["item"], sales["category"], strict=True)}
    extra |= {("BAR", p, c) for p, c in zip(stock["product"], stock["category"], strict=True)}
    known += sorted(e for e in extra if e[:2] not in seen)
    df = pd.DataFrame(known, columns=["section", "product", "category"])
    df.insert(0, "product_key", df.index + 1)
    return df


_EXPENSE_COLS = [
    "date",
    "month",
    "section",
    "item",
    "category",
    "expense_class",
    "quantity",
    "quantity_unit",
    "amount",
    "sheet",
    "cell",
]


def _grill_expenses(lines: pd.DataFrame, days: pd.DataFrame) -> pd.DataFrame:
    e = lines[lines["line_type"].isin(["expense", "cash_out"])].assign(section="GRILL")
    no_list = days[days["expenses_listed"].isna() & days["expenses_deducted"].notna()]
    src = lines[lines["line_type"] == "expenses_deducted"].drop_duplicates("date").set_index("date")
    rest = pd.DataFrame(
        [
            {
                "date": r.date,
                "month": r.month,
                "section": "GRILL",
                "item": NOT_ITEMISED[0],
                "category": NOT_ITEMISED[1],
                "expense_class": NOT_ITEMISED[2],
                "amount": r.expenses_deducted,
                "sheet": src.at[r.date, "sheet"],
                "cell": src.at[r.date, "cell"],
            }
            for r in no_list.itertuples()
        ],
        columns=_EXPENSE_COLS,
    )
    return pd.concat([e[_EXPENSE_COLS], rest], ignore_index=True) if len(rest) else e[_EXPENSE_COLS]


def _bar_expenses(silver: dict[str, pd.DataFrame], weeks: pd.DataFrame) -> pd.DataFrame:
    """Listed lines, then breakage, then whatever the weekly summary has left unexplained."""
    e = (
        silver["bar_expenses"]
        .rename(columns={"week_start": "date"})
        .assign(section="BAR", quantity=np.nan, quantity_unit=None)
    )
    has_breakage = set(e.loc[e["category"] == "Breakage", "date"])
    extra = []
    for w in weeks.itertuples():
        listed = 0.0 if np.isnan(w.expenses_listed) else w.expenses_listed
        left = w.total_expenses - listed
        base = {"date": w.week_start, "month": w.month, "section": "BAR", "sheet": w.sheet, "cell": ""}
        if left > 0 and w.week_start not in has_breakage and 0 < w.breakage_amount <= left:
            extra.append(
                {
                    **base,
                    "item": "BROKEN BOTTLES",
                    "category": "Breakage",
                    "expense_class": "operating",
                    "amount": w.breakage_amount,
                }
            )
            left -= w.breakage_amount
        if abs(left) >= 1:
            extra.append(
                {
                    **base,
                    "item": NOT_ITEMISED[0],
                    "category": NOT_ITEMISED[1],
                    "expense_class": NOT_ITEMISED[2],
                    "amount": left,
                }
            )
    frames = [f for f in (e[_EXPENSE_COLS], pd.DataFrame(extra, columns=_EXPENSE_COLS)) if len(f)]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=_EXPENSE_COLS)


def _kpis(days: pd.DataFrame, expenses: pd.DataFrame, weeks: pd.DataFrame):
    """Combined view, one row per period and section.

    cost_of_goods  grill: fish and seafood bought (the grill keeps no stock count)
                   bar: C.O.G.S. with stock valued at cost
    """
    g = expenses[expenses["section"] == "GRILL"]
    if len(g):
        fish = g["category"] == "Fish & seafood"
        op = g["expense_class"] == "operating"
        e = (
            pd.DataFrame(
                {
                    "date": g["date"],
                    "cost_of_goods": g["amount"].where(op & fish, 0.0),
                    "operating_expenses": g["amount"].where(op & ~fish, 0.0),
                    "people_payments": g["amount"].where(g["expense_class"] == "people", 0.0),
                    "owner_withdrawals": g["amount"].where(g["expense_class"] == "owner", 0.0),
                }
            )
            .groupby("date")
            .sum()
        )
    else:
        e = pd.DataFrame(
            columns=["cost_of_goods", "operating_expenses", "people_payments", "owner_withdrawals"]
        )
    grill = days[["date", "sales"]].set_index("date").rename(columns={"sales": "revenue"})
    grill = grill.join(e).fillna(0.0).astype(float).reset_index()
    grill["days_recorded"] = 1
    grill["week_start"] = [pd.Timestamp(week_start(d)) for d in grill["date"]]
    grill["month_start"] = grill["date"].dt.to_period("M").dt.start_time
    bar = pd.DataFrame(
        {
            "week_start": weeks["week_start"],
            "revenue": weeks["revenue_calc"],
            "cost_of_goods": weeks["cogs_restated"],
            "operating_expenses": weeks["operating_expenses"],
            "people_payments": 0.0,
            "owner_withdrawals": weeks["owner_withdrawals"],
            "days_recorded": 6,
            # A bar week belongs to the month of its sheet; the year is that of its Thursday.
            "month_start": [
                pd.Timestamp(date((w + pd.Timedelta(days=3)).year, int(m), 1))
                for w, m in zip(weeks["week_start"], weeks["month"], strict=True)
            ],
        }
    )
    out = []
    for period in ("week_start", "month_start"):
        parts = []
        for section, df in (("GRILL", grill), ("BAR", bar)):
            num = [c for c in df.columns if c not in ("date", "week_start", "month_start")]
            p = df.groupby(period)[num].sum().reset_index()
            p.insert(1, "section", section)
            parts.append(p)
        k = pd.concat([p for p in parts if len(p)], ignore_index=True)
        k["operating_profit"] = k["revenue"] - k["cost_of_goods"] - k["operating_expenses"]
        k["net_after_people"] = k["operating_profit"] - k["people_payments"]
        if period == "week_start":
            k["days_open"] = 6
        else:
            last = max(grill["date"].max(), (bar["week_start"] + pd.Timedelta(days=6)).max())
            k["days_open"] = [
                len(open_days(m.date(), min(m + pd.offsets.MonthEnd(0), last).date()))
                for m in k["month_start"]
            ]
            k.loc[k["section"] == "BAR", "days_open"] = np.nan
        k = k.rename(columns={"week_start": "week_key", "month_start": "month_key"})
        key = k.columns[0]
        k[key] = date_key(k[key])
        out.append(k.sort_values([key, "section"]).reset_index(drop=True))
    return tuple(out)
