"""raw workbook -> silver partitions -> gold.

Silver is split by section and month. Loading a workbook replaces the months it contains
and nothing else, so dropping the same file twice changes nothing, and a file with one
month works as well as a file with the whole year. Gold is then rebuilt from all of silver:
the data is small, and checks such as "opening equals previous closing" cross months.
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass, field

import pandas as pd

from . import gold as gold_layer
from .issues import ISSUE_COLUMNS, issues_frame
from .parsers import bar_legacy, grill_legacy, template
from .storage import Storage
from .workbook import Sheet, open_workbook

log = logging.getLogger("sable")

SILVER_TABLES = {  # table -> (section, date column)
    "grill_lines": ("GRILL", "date"),
    "bar_stock": ("BAR", "week_start"),
    "bar_weeks": ("BAR", "week_start"),
    "bar_purchases": ("BAR", "week_start"),
    "bar_expenses": ("BAR", "week_start"),
    "bar_breakage": ("BAR", "week_start"),
}
EMPTY = {
    "grill_lines": grill_legacy.LINE_COLUMNS,
    "bar_stock": bar_legacy.STOCK_COLUMNS,
    "bar_weeks": [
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
    "bar_purchases": [
        "week_start",
        "month",
        "week_no",
        "label",
        "date",
        "supplier",
        "amount",
        "sheet",
        "cell",
    ],
    "bar_expenses": [
        "week_start",
        "month",
        "week_no",
        "label",
        "item",
        "category",
        "expense_class",
        "amount",
        "sheet",
        "cell",
    ],
    "bar_breakage": [
        "week_start",
        "month",
        "week_no",
        "label",
        "product",
        "quantity",
        "amount",
        "sheet",
        "cell",
    ],
}


class UnknownLayoutError(ValueError):
    """Neither the legacy books nor the template."""


@dataclass
class Result:
    layout: str
    periods: dict[str, list[str]] = field(default_factory=dict)
    gold: dict[str, pd.DataFrame] = field(default_factory=dict)


def detect_layout(sheets: list[Sheet]) -> str:
    """Look at the content, not at the file name."""
    if template.is_template(sheets):
        return "template"
    for s in sheets:
        words = {
            t
            for r in range(1, min(40, s.n_rows) + 1)
            for c in range(1, min(40, s.n_cols) + 1)
            if (t := s.text(r, c))
        }
        if words & bar_legacy.PRICE and "CLOSING STOCK" in words:
            return "bar_legacy"
        if "SALES" in words and words & {"B/F", "C/F", "EXPENDITURE"}:
            return "grill_legacy"
    raise UnknownLayoutError(
        "This workbook is neither a grill cash book, a bar stock book nor the clean template."
    )


def parse_workbook(data: bytes, name: str) -> tuple[str, dict[str, pd.DataFrame], pd.DataFrame]:
    sheets = open_workbook(data)
    layout = detect_layout(sheets)
    if layout == "grill_legacy":
        lines, issues = grill_legacy.parse(sheets, name)
        tables = {"grill_lines": lines}
    elif layout == "bar_legacy":
        tables, issues = bar_legacy.parse(sheets, name)
    else:
        tables, issues = template.parse(sheets, name)
    for df in tables.values():
        df["source_file"] = name
    return layout, tables, issues_frame(issues)


def _parquet(df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    df.to_parquet(buf, index=False)
    return buf.getvalue()


def _period(df: pd.DataFrame, date_col: str) -> pd.Series:
    """2026-02: the month of the sheet, with the year of the date (Thursday for weeks)."""
    d = pd.to_datetime(df[date_col])
    if date_col == "week_start":
        d = d + pd.Timedelta(days=3)
    return d.dt.year.astype(str) + "-" + df["month"].astype(int).astype(str).str.zfill(2)


def write_silver(
    store: Storage, tables: dict[str, pd.DataFrame], issues: pd.DataFrame
) -> dict[str, list[str]]:
    periods: dict[str, set[str]] = {}
    parts: dict[str, pd.Series] = {}
    for t, df in tables.items():
        if len(df):
            section, col = SILVER_TABLES[t]
            parts[t] = _period(df, col)
            periods.setdefault(section, set()).update(parts[t])
    if not periods:
        raise ValueError("No dated rows were found in the workbook; nothing was loaded.")
    for t, (section, _col) in SILVER_TABLES.items():
        for period in sorted(periods.get(section, ())):
            path = f"silver/{t}/period={period}/part.parquet"
            rows = tables[t][parts[t] == period] if t in parts else None
            if rows is not None and len(rows):
                store.write(path, _parquet(rows))
            elif path in store.list(f"silver/{t}"):
                store.delete(path)
    # Findings of the parser travel with the month of the sheet they came from.
    month_of = {}
    for t, p in parts.items():
        month_of.update(
            dict(zip(zip([SILVER_TABLES[t][0]] * len(p), tables[t]["sheet"], strict=True), p, strict=True))
        )
    if len(issues):
        own = [month_of.get((s, sh)) for s, sh in zip(issues["section"], issues["sheet"], strict=True)]
        by_date = pd.to_datetime(issues["date"]).dt.strftime("%Y-%m")
        # Template sheets hold many months: there the date decides.
        is_tpl = issues["sheet"].isin(template.SHEETS)
        period = pd.Series(own, index=issues.index, dtype=object).where(~is_tpl, by_date).fillna(by_date)
    for section, months in periods.items():
        for m in months:
            path = f"silver/parse_issues/section={section}/period={m}/part.parquet"
            rows = issues[(issues["section"] == section) & (period == m)] if len(issues) else issues
            if len(rows):
                store.write(path, _parquet(rows))
            elif path in store.list("silver/parse_issues"):
                store.delete(path)
    return {s: sorted(p) for s, p in periods.items()}


def read_silver(store: Storage) -> tuple[dict[str, pd.DataFrame], pd.DataFrame]:
    def read_all(prefix: str, columns: list[str]) -> pd.DataFrame:
        frames = [pd.read_parquet(io.BytesIO(store.read(p))) for p in store.list(prefix)]
        # Columns that are entirely empty in one month would spoil the types of the others.
        frames = [f.dropna(axis=1, how="all") for f in frames]
        df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        return df.reindex(columns=columns)

    tables = {}
    for t, cols in EMPTY.items():
        df = read_all(f"silver/{t}", cols)
        for c in ("date", "week_start"):
            if c in df:
                df[c] = pd.to_datetime(df[c])
        for c in ("amount", "quantity"):
            if c in df:
                df[c] = pd.to_numeric(df[c]).astype(float)
        tables[t] = df
    issues = read_all("silver/parse_issues", ISSUE_COLUMNS)
    issues["date"] = pd.to_datetime(issues["date"])
    return tables, issues


def run(data: bytes, name: str, store: Storage) -> Result:
    """Process one workbook end to end. ``store`` is the curated container."""
    layout, tables, issues = parse_workbook(data, name)
    periods = write_silver(store, tables, issues)
    log.info("%s: %s, months %s", name, layout, periods)
    silver, parse_issues = read_silver(store)
    gold = gold_layer.build(silver, parse_issues)
    for table, df in gold.items():
        store.write(f"gold/{table}.parquet", _parquet(df))
    return Result(layout, periods, gold)
