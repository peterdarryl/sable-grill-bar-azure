"""Reconcile the whole pipeline with figures counted separately from the two workbooks."""

import pandas as pd
import pytest

# Counted with a throw-away script that shares no code with the parsers.
GRILL_SALES = {
    2: 2_246_880,
    3: 204_600,
    4: 2_555_700,
    5: 2_590_920,
    6: 2_109_120,
    7: 1_329_120,
    8: 1_726_140,
    9: 1_217_460,
    10: 1_646_520,
    11: 1_723_620,
    12: 480_240,
}


def test_grill_sales_by_month(gold):
    f = gold["fact_grill_sales"].merge(gold["dim_date"], on="date_key")
    assert f.groupby("month")["amount"].sum().to_dict() == GRILL_SALES


def test_typed_bar_summaries(gold):
    w = gold["fact_bar_week"]
    assert len(w) == 43
    assert w["typed_revenue"].sum() == 48_307_440
    assert w["typed_net_profit"].sum() == 9_472_001


def test_owner_cogs_formula_is_reproduced(gold):
    """Opening + purchases - closing gives the typed C.O.G.S. in most weeks with a ledger."""
    w = gold["fact_bar_week"]
    led = w[w["purchases_source"] == "ledger"]
    assert ((led["typed_cogs"] - led["cogs_owner_method"]).abs() <= 1).sum() >= 20


def test_grill_cash_adds_up_almost_every_day(gold):
    c = gold["fact_grill_cash_day"].dropna(subset=["closing_cash_typed", "closing_cash_calc"])
    ok = (c["closing_cash_typed"] - c["closing_cash_calc"]).abs() < 1
    assert len(c) > 190 and (~ok).sum() == 3


def test_every_day_of_the_book_is_read_once(gold):
    c = gold["fact_grill_cash_day"]
    assert c["date_key"].is_unique and len(c) == 237


@pytest.mark.parametrize(
    "rule, day",
    [
        ("DATE_CORRECTED", 20261117),
        ("MISSING_WEEK", 20261026),
        ("COGS_MISMATCH", 20261130),
        ("STOCK_FORMULA", 20261012),
        ("MISSING_AMOUNT", 20260819),
        ("CASH_BALANCE", 20260206),
        ("NEGATIVE_CASH", 20261103),
        ("FISH_COST_OUTLIER", 20260501),
        ("COGS_OUTLIER", 20260209),
    ],
)
def test_known_irregularities_are_found(gold, rule, day):
    f = gold["fact_dq_issue"]
    assert ((f["rule_id"] == rule) & (f["date_key"] == day)).any()


def test_keys_and_references(gold):
    for table, key in [
        ("dim_date", "date_key"),
        ("dim_product", "product_key"),
        ("dim_expense_item", "expense_item_key"),
        ("dim_supplier", "supplier_key"),
        ("dim_dq_rule", "rule_id"),
        ("fact_dq_issue", "issue_id"),
    ]:
        assert gold[table][key].is_unique and gold[table][key].notna().all()
    dates = set(gold["dim_date"]["date_key"])
    for table, df in gold.items():
        for col in {"date_key", "week_key"} & set(df.columns):
            assert set(df[col]) <= dates, (table, col)
        if table.startswith("fact") and "product_key" in df:
            assert set(df["product_key"]) <= set(gold["dim_product"]["product_key"])
    assert set(gold["fact_expense"]["expense_item_key"]) <= set(gold["dim_expense_item"]["expense_item_key"])


def test_kpis_agree_with_facts(gold):
    for kpi in ("kpi_week", "kpi_month"):
        k = gold[kpi].groupby("section")["revenue"].sum()
        assert k["GRILL"] == gold["fact_grill_sales"]["amount"].sum()
        assert k["BAR"] == gold["fact_bar_stock_week"]["sold_amount"].sum()
    costs = gold["fact_expense"].merge(gold["dim_expense_item"], on="expense_item_key")
    op = costs[costs["expense_class"] == "operating"].groupby("section")["amount"].sum()
    k = gold["kpi_month"].groupby("section")[["cost_of_goods", "operating_expenses"]].sum()
    assert op["GRILL"] == k.loc["GRILL"].sum()
    assert op["BAR"] == k.loc["BAR", "operating_expenses"]


def test_no_person_is_named_in_gold(gold):
    from sable.vocab import PEOPLE

    names = {p for p in PEOPLE if p not in ("BOSS", "FAMILY HOUSE", "ACCOUNTANT", "ACCT")}
    for table, df in gold.items():
        text = df.select_dtypes(include=["object", "string"])
        words = {w for c in text for v in text[c].dropna() for w in str(v).upper().split()}
        assert not words & names, table


def test_dates_are_open_days(gold):
    d = gold["fact_grill_cash_day"].merge(gold["dim_date"], on="date_key")
    assert d["is_open"].all()
    assert pd.Timestamp("2026-12-06") == d["date"].max()


def test_only_handovers_are_called_handovers(gold):
    f = gold["fact_dq_issue"]
    h = f[f["rule_id"] == "LARGE_HANDOVER"]
    assert sorted(h["actual"]) == [63_600, 80_400, 96_240, 117_000]
    assert h["detail"].str.contains("back in the box").sum() == 2
