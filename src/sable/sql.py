"""Load gold into Azure SQL. One transaction: readers see the old data or the new, never half."""

from __future__ import annotations

import os
import time

import numpy as np
import pandas as pd

# Parents first. Deletes run in reverse.
TABLES = [
    "dim_date",
    "dim_product",
    "dim_expense_item",
    "dim_supplier",
    "dim_dq_rule",
    "fact_grill_sales",
    "fact_expense",
    "fact_grill_cash_day",
    "fact_bar_stock_week",
    "fact_bar_purchase",
    "fact_bar_week",
    "kpi_week",
    "kpi_month",
    "fact_dq_issue",
]


def connect(attempts: int = 6, wait: float = 10.0):
    """A paused serverless database refuses the first connection while it wakes up: retry."""
    import pyodbc

    for i in range(attempts):
        try:
            return pyodbc.connect(os.environ["SQL_CONNECTION"], timeout=60, autocommit=False)
        except pyodbc.Error:
            if i == attempts - 1:
                raise
            time.sleep(wait)


def rows(df: pd.DataFrame) -> list[tuple]:
    """Plain Python values; NaN and NaT become NULL."""
    out = df.copy()
    for c in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[c]):
            out[c] = out[c].dt.date
        elif pd.api.types.is_float_dtype(out[c]):
            out[c] = out[c].round(6)
    return [
        tuple(
            None if v is None or v is pd.NaT or v != v else v.item() if isinstance(v, np.generic) else v
            for v in r
        )
        for r in out.astype(object).itertuples(index=False, name=None)
    ]


def load(con, gold: dict[str, pd.DataFrame], source_file: str) -> int:
    missing = set(TABLES) - set(gold)
    if missing:
        raise ValueError(f"gold is incomplete: {sorted(missing)}")
    cur = con.cursor()
    total = 0
    try:
        for table in reversed(TABLES):
            cur.execute(f"DELETE FROM gold.{table}")
        for table in TABLES:
            data = rows(gold[table])
            if not data:
                continue
            cols = ", ".join(f"[{c}]" for c in gold[table].columns)
            marks = ", ".join("?" * gold[table].shape[1])
            cur.executemany(f"INSERT INTO gold.{table} ({cols}) VALUES ({marks})", data)
            total += len(data)
        rules = gold["dim_dq_rule"].set_index("rule_id")["severity"]
        critical = int((gold["fact_dq_issue"]["rule_id"].map(rules) == "critical").sum())
        cur.execute(
            "INSERT INTO gold.etl_run (source_file, rows_loaded, dq_critical) VALUES (?, ?, ?)",
            (source_file, total, critical),
        )
        con.commit()
    except Exception:
        con.rollback()
        raise
    return total
