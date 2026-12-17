"""Data-quality rules that need whole days or weeks, on top of the parsers' own findings."""

from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from .calendar import is_open, open_days
from .issues import Issue

TOLERANCE = 1  # money is in whole francs
MAX_GAP_DAYS = 7  # beyond this, two records are not "consecutive"
FISH_COST_TOLERANCE = 0.15  # share of sales
COST_RATIO_RANGE = (0.65, 0.95)


# ------------------------------------------------------------------------- grill
def grill_days(lines: pd.DataFrame) -> pd.DataFrame:
    """One row per trading day: what the book says, and what it should say.

    Without a written opening there is nothing to calculate from, so the closing stays empty
    rather than being guessed.
    """

    def total(line_type: str, mask=None) -> pd.Series:
        sel = lines["line_type"] == line_type
        if mask is not None:
            sel &= mask
        return lines[sel].groupby("date")["amount"].sum(min_count=1)

    days = pd.DataFrame(index=pd.DatetimeIndex(sorted(lines["date"].unique()), name="date"))
    days["month"] = lines.groupby("date")["month"].first()
    days["sales"] = total("sale")
    for col in ("cash_in", "cash_out", "savings"):
        days[col] = total(col)
    days[["sales", "cash_in", "cash_out", "savings"]] = days[
        ["sales", "cash_in", "cash_out", "savings"]
    ].fillna(0.0)
    days["opening_cash"] = total("opening_cash")
    days["closing_cash_typed"] = total("closing_cash")
    days["expenses_listed"] = total("expense")
    days["expenses_deducted"] = total("expenses_deducted")
    # Early sheets list the expenses but write no separate deduction line.
    days["expenses_paid"] = days["expenses_deducted"].fillna(days["expenses_listed"]).fillna(0.0)
    days["closing_cash_calc"] = (
        days["opening_cash"]
        + days["sales"]
        + days["cash_in"]
        - days["expenses_paid"]
        - days["cash_out"]
        - days["savings"]
    )
    days["closing_cash"] = days["closing_cash_typed"].fillna(days["closing_cash_calc"])
    prev_date = days.index.to_series().shift()
    recent = (days.index.to_series() - prev_date).dt.days <= MAX_GAP_DAYS
    days["previous_closing"] = days["closing_cash"].shift().where(recent)
    days["cash_gap"] = days["opening_cash"] - days["previous_closing"]
    return days.reset_index()


def grill_issues(lines: pd.DataFrame, days: pd.DataFrame) -> list[Issue]:
    out: list[Issue] = []
    where = lines.groupby("date")["sheet"].first()
    cells = lines.drop_duplicates(["date", "line_type"]).set_index(["date", "line_type"])["cell"]

    def add(rule, d, item, expected, actual, detail, line_type=""):
        out.append(
            Issue(
                rule,
                "GRILL",
                d,
                item,
                expected,
                actual,
                detail,
                where.get(d, ""),
                cells.get((d, line_type), ""),
            )
        )

    previous_date = None
    for r in days.itertuples():
        d = r.date
        if not is_open(d):
            add("CLOSED_DAY_RECORD", d, "day", None, None, f"{d:%A} {d:%d %b}: the business is closed")
        if pd.isna(r.opening_cash):
            add("CASH_OPENING_MISSING", d, "B/F", r.previous_closing, None, "no B/F line")
        elif not pd.isna(r.cash_gap) and abs(r.cash_gap) >= TOLERANCE:
            add(
                "CASH_GAP",
                d,
                "B/F",
                r.previous_closing,
                r.opening_cash,
                f"closed {previous_date:%d %b} with {r.previous_closing:,.0f}, opened with "
                f"{r.opening_cash:,.0f}",
                "opening_cash",
            )
        if pd.isna(r.closing_cash_typed):
            add("CASH_CLOSING_MISSING", d, "C/F", r.closing_cash_calc, None, "no C/F line")
        elif not pd.isna(r.opening_cash) and abs(r.closing_cash_typed - r.closing_cash_calc) >= TOLERANCE:
            add(
                "CASH_BALANCE",
                d,
                "C/F",
                r.closing_cash_calc,
                r.closing_cash_typed,
                f"{r.opening_cash:,.0f} + {r.sales + r.cash_in:,.0f} in - "
                f"{r.expenses_paid + r.cash_out + r.savings:,.0f} out",
                "closing_cash",
            )
        if r.closing_cash < 0:
            add("NEGATIVE_CASH", d, "C/F", 0, r.closing_cash, "cash box below zero", "closing_cash")
        if not pd.isna(r.expenses_deducted):
            if pd.isna(r.expenses_listed):
                add(
                    "EXPENSE_NOT_LISTED",
                    d,
                    "expenses",
                    None,
                    r.expenses_deducted,
                    "deducted from cash, no list",
                    "expenses_deducted",
                )
            elif abs(r.expenses_deducted - r.expenses_listed) >= TOLERANCE:
                add(
                    "EXPENSE_MISMATCH",
                    d,
                    "expenses",
                    r.expenses_listed,
                    r.expenses_deducted,
                    f"listed {r.expenses_listed:,.0f}, deducted {r.expenses_deducted:,.0f}",
                    "expenses_deducted",
                )
        previous_date = d
    recorded = set(days["date"].dt.date)
    if recorded:
        for d in open_days(min(recorded), max(recorded)):
            if d not in recorded:
                add("MISSING_DAY", pd.Timestamp(d), "day", None, None, f"{d:%A} {d:%d %b}: nothing written")
    out += _fish_cost_issues(lines)
    next_gap = days.set_index("date")["cash_gap"].shift(-1)
    for r in lines[lines["item"] == "CASH HANDOVER"].itertuples():
        back = abs(next_gap.get(r.date, np.nan) - r.amount) < TOLERANCE
        out.append(
            Issue(
                "LARGE_HANDOVER",
                "GRILL",
                r.date,
                "STAFF",
                None,
                r.amount,
                "cash handed to a person; "
                + (
                    "the same amount is back in the box the next day"
                    if back
                    else "no trace of it coming back"
                ),
                r.sheet,
                r.cell,
            )
        )
    return out


def _fish_cost_issues(lines: pd.DataFrame) -> list[Issue]:
    """Fish bought / fish sold, month by month, against the median month."""
    fish = lines[lines["category"] == "Fish & seafood"]
    sold = lines[lines["line_type"] == "sale"].groupby("month")["amount"].sum()
    bought = fish[fish["line_type"].isin(["expense", "cash_out"])].groupby("month")["amount"].sum()
    share = (bought.reindex(sold.index).fillna(0) / sold).dropna()
    if len(share) < 3:
        return []
    usual, out = share.median(), []
    for month, value in share.items():
        if abs(value - usual) > FISH_COST_TOLERANCE:
            m = lines[lines["month"] == month]
            out.append(
                Issue(
                    "FISH_COST_OUTLIER",
                    "GRILL",
                    m["date"].min().replace(day=1),
                    "fish cost",
                    round(usual * sold[month]),
                    bought.get(month, 0.0),
                    f"fish bought is {value:.0%} of sales, usually {usual:.0%}",
                    m["sheet"].iloc[0],
                )
            )
    return out


# --------------------------------------------------------------------------- bar
def bar_stock_values(stock: pd.DataFrame) -> pd.DataFrame:
    """Recalculate every stock line from quantities; compare with the week before."""
    s = stock.copy()
    s["available_qty"] = s["opening_qty"] + s["purchased_qty"]
    # Sold is what the count implies. It stays negative when the count is impossible, so the
    # error cancels out against the next week instead of inflating revenue twice.
    s["sold_qty_calc"] = s["total_qty"] - s["closing_qty"]
    s["sold_amount_calc"] = s["sold_qty_calc"] * s["unit_price"]
    s["opening_value"] = s["opening_qty"] * s["unit_price"]
    s["closing_value"] = s["closing_qty"] * s["unit_price"]
    s["purchased_value"] = s["purchased_qty"] * s["unit_price"]
    g = s.sort_values("week_start", kind="stable").groupby("product")
    gap = (s["week_start"] - g["week_start"].shift()).dt.days
    # Stock does not move while a week is missing, so compare across a hole of one week too.
    near = gap.between(1, 14)
    s["previous_closing_qty"] = g["closing_qty"].shift().where(near)
    s["previous_price"] = g["unit_price"].shift().where(near)
    return s


def bar_weeks(
    stock: pd.DataFrame,
    weeks: pd.DataFrame,
    purchases: pd.DataFrame,
    expenses: pd.DataFrame,
    breakage: pd.DataFrame,
) -> pd.DataFrame:
    """One row per bar week: typed summary next to the recalculated one."""
    w = weeks.set_index("week_start").sort_index().copy()
    typed = [c for c in w.columns if c.startswith("typed_")]
    w[typed] = w[typed].apply(pd.to_numeric, errors="coerce").astype(float)
    by = stock.groupby("week_start")
    w["revenue_calc"] = by["sold_amount_calc"].sum()
    w["opening_stock_value"] = by["opening_value"].sum()
    w["closing_stock_value"] = by["closing_value"].sum()
    w["purchases_at_price"] = by["purchased_value"].sum()
    at_price = w["purchases_at_price"].replace(0, np.nan)  # a week without deliveries
    ledger = purchases.groupby("week_start")["amount"].sum(min_count=1)
    w["purchases_ledger"] = ledger.reindex(w.index)
    # The owner opens from last week's closing total, valued at last week's prices.
    near = w.index.to_series().diff().dt.days.between(1, 14)
    w["owner_opening_value"] = w["closing_stock_value"].shift().where(near).fillna(w["opening_stock_value"])
    # Weeks without a ledger: read the purchases back from the typed C.O.G.S.
    implied = w["typed_cogs"] - w["owner_opening_value"] + w["closing_stock_value"]
    ratio = implied / at_price
    plausible = ratio.between(*COST_RATIO_RANGE)
    w["purchases_source"] = np.select(
        [w["purchases_ledger"].notna(), plausible], ["ledger", "implied by typed C.O.G.S."], "estimated"
    )
    w["purchases_cost"] = w["purchases_ledger"].fillna(implied.where(plausible))
    w["cost_ratio_week"] = w["purchases_cost"].fillna(implied) / at_price
    w["cost_ratio"] = _local_cost_ratio(w)
    w["purchases_cost"] = w["purchases_cost"].fillna(w["cost_ratio"] * w["purchases_at_price"])
    w["cogs_owner_method"] = w["owner_opening_value"] + w["purchases_cost"] - w["closing_stock_value"]
    # Same formula with stock valued at what it cost, not at what it sells for.
    w["cogs_restated"] = w["purchases_cost"] + w["cost_ratio"] * (
        w["opening_stock_value"] - w["closing_stock_value"]
    )
    w["expenses_listed"] = expenses.groupby("week_start")["amount"].sum(min_count=1)
    w["breakage_amount"] = breakage.groupby("week_start")["amount"].sum()
    w["breakage_amount"] = w["breakage_amount"].fillna(0.0)
    owner = expenses[expenses["expense_class"] == "owner"].groupby("week_start")["amount"].sum()
    w["owner_withdrawals"] = owner.reindex(w.index).fillna(0.0)
    # Broken bottles count as sold in a stock sheet, so they must also count as an expense.
    w["total_expenses"] = w["typed_expenses"].fillna(w["expenses_listed"].fillna(0) + w["breakage_amount"])
    w["operating_expenses"] = w["total_expenses"] - w["owner_withdrawals"]
    w["gross_profit_restated"] = w["revenue_calc"] - w["cogs_restated"]
    w["net_profit_restated"] = w["gross_profit_restated"] - w["operating_expenses"]
    return w.reset_index()


def _local_cost_ratio(w: pd.DataFrame, n: int = 8) -> pd.Series:
    """Cost / selling value, pooled over the n nearest weeks (prices changed during the year)."""
    known = w[w["purchases_cost"].notna()]
    out = {}
    for d in w.index:
        near = known.iloc[np.argsort(np.abs((known.index - d).days), kind="stable")[:n]]
        out[d] = near["purchases_cost"].sum() / near["purchases_at_price"].sum() if len(near) else np.nan
    return pd.Series(out)


def bar_issues(stock: pd.DataFrame, weeks: pd.DataFrame, breakage: pd.DataFrame) -> list[Issue]:
    out: list[Issue] = []

    def add(rule, r, item, expected, actual, detail):
        out.append(
            Issue(rule, "BAR", r.week_start, item, expected, actual, detail, r.sheet, getattr(r, "cell", ""))
        )

    for r in stock.itertuples():
        prev, price = r.previous_closing_qty, r.unit_price
        if r.purchased_qty < 0:
            rule = "STOCK_GAP" if r.purchases_derived else "NEGATIVE_PURCHASE"
            add(
                rule,
                r,
                r.product,
                r.opening_qty,
                r.total_qty,
                f"{r.opening_qty:.0f} in stock but only {r.total_qty:.0f} available: "
                f"{-r.purchased_qty:.0f} missing ({-r.purchased_qty * price:,.0f})",
            )
        elif not r.purchases_derived and not np.isnan(prev) and abs(prev - r.opening_qty) >= 0.5:
            add(
                "STOCK_GAP",
                r,
                r.product,
                prev,
                r.opening_qty,
                f"closed at {prev:.0f}, opened at {r.opening_qty:.0f} "
                f"({(r.opening_qty - prev) * price:+,.0f})",
            )
        if r.sold_qty_calc < 0:
            add(
                "NEGATIVE_SOLD",
                r,
                r.product,
                0,
                r.sold_qty_calc,
                f"{r.total_qty:.0f} available but {r.closing_qty:.0f} counted at closing",
            )
        if abs(r.sold_qty_calc - r.sold_qty) >= 0.5:
            add(
                "STOCK_FORMULA",
                r,
                r.product,
                r.sold_qty_calc,
                r.sold_qty,
                f"{r.total_qty:.0f} - {r.closing_qty:.0f} is {r.sold_qty_calc:.0f}, "
                f"the sheet says {r.sold_qty:.0f}",
            )
        elif abs(r.available_qty - r.total_qty) >= 0.5:
            add(
                "STOCK_FORMULA",
                r,
                r.product,
                r.available_qty,
                r.total_qty,
                f"{r.opening_qty:.0f} + {r.purchased_qty:.0f} is not {r.total_qty:.0f}",
            )
        elif not np.isnan(r.sold_amount) and abs(r.sold_amount - r.sold_amount_calc) >= TOLERANCE:
            add(
                "LINE_VALUE",
                r,
                r.product,
                r.sold_amount_calc,
                r.sold_amount,
                f"{r.sold_qty_calc:.0f} x {price:,.0f}",
            )
        if not np.isnan(r.previous_price) and price != r.previous_price:
            add(
                "PRICE_CHANGE",
                r,
                r.product,
                r.previous_price,
                price,
                f"{r.previous_price:,.0f} -> {price:,.0f} ({price / r.previous_price - 1:+.0%})",
            )

    for r in weeks.itertuples():
        pairs = [
            ("typed_total_closing", r.closing_stock_value, r.typed_total_closing, "closing stock total"),
            ("typed_total_purchases", r.purchases_ledger, r.typed_total_purchases, "purchases total"),
        ]
        for _k, exp, act, what in pairs:
            if not np.isnan(exp) and not np.isnan(act) and abs(exp - act) >= TOLERANCE:
                add(
                    "TOTAL_MISMATCH",
                    r,
                    what,
                    exp,
                    act,
                    f"{what}: lines add up to {exp:,.0f}, total says {act:,.0f}",
                )
        if not np.isnan(r.typed_revenue) and abs(r.typed_revenue - r.revenue_calc) >= TOLERANCE:
            add(
                "REVENUE_MISMATCH",
                r,
                "revenue",
                r.revenue_calc,
                r.typed_revenue,
                f"typed {r.typed_revenue:,.0f}, stock lines give {r.revenue_calc:,.0f}",
            )
        if r.purchases_source == "ledger" and abs(r.typed_cogs - r.cogs_owner_method) > TOLERANCE:
            same = abs(r.typed_cogs - r.closing_stock_value) < TOLERANCE
            add(
                "COGS_MISMATCH",
                r,
                "C.O.G.S.",
                r.cogs_owner_method,
                r.typed_cogs,
                "the closing stock value was typed instead of the C.O.G.S."
                if same
                else f"{r.owner_opening_value:,.0f} + {r.purchases_cost:,.0f} - {r.closing_stock_value:,.0f}",
            )
        if not np.isnan(r.cost_ratio_week) and not (
            COST_RATIO_RANGE[0] <= r.cost_ratio_week <= COST_RATIO_RANGE[1]
        ):
            # The first week has no earlier closing to check against, but opening is written.
            add(
                "COGS_OUTLIER",
                r,
                "C.O.G.S.",
                r.cost_ratio * r.purchases_at_price,
                r.cost_ratio_week * r.purchases_at_price,
                f"purchases cost {r.cost_ratio_week:.0%} of selling value, usually {r.cost_ratio:.0%}",
            )
        net = r.typed_revenue - r.typed_cogs - r.typed_expenses
        if not np.isnan(net) and abs(net - r.typed_net_profit) >= TOLERANCE:
            add(
                "PROFIT_ARITHMETIC",
                r,
                "net profit",
                net,
                r.typed_net_profit,
                "revenue - C.O.G.S. - expenses gives another figure",
            )
        if not np.isnan(r.expenses_listed):
            listed = (r.expenses_listed, r.expenses_listed + r.breakage_amount)
            if min(abs(r.typed_expenses - v) for v in listed) >= TOLERANCE:
                add(
                    "EXPENSE_MISMATCH",
                    r,
                    "expenses",
                    listed[0],
                    r.typed_expenses,
                    "weekly summary and expense list disagree",
                )
    starts = sorted(weeks["week_start"])
    for a, b in zip(starts, starts[1:], strict=False):
        d = a + timedelta(weeks=1)
        while d < b:
            out.append(
                Issue(
                    "MISSING_WEEK",
                    "BAR",
                    d,
                    "week",
                    None,
                    None,
                    f"no sheet for {d + timedelta(days=1):%d %b} - {d + timedelta(days=6):%d %b}",
                )
            )
            d += timedelta(weeks=1)
    return out
