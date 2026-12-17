"""Draw the figure of the README from the gold tables: python docs/make_figures.py"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

ROOT = Path(__file__).parents[1]
BLUE, ORANGE, INK, SOFT, GRID = "#257de0", "#f47230", "#191919", "#666666", "#e7e7e7"


def gold(name):
    return pd.read_parquet(ROOT / "build" / "gold" / f"{name}.parquet")


def style(ax, title):
    ax.set_title(title, loc="left", fontsize=11, color=INK, pad=12, fontweight="bold")
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.spines["bottom"].set_color("#c2c2c2")
    ax.tick_params(colors=SOFT, length=0, labelsize=9)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def main():
    dates = gold("dim_date")
    plt.rcParams["font.family"] = "DejaVu Sans"
    fig, axes = plt.subplots(2, 2, figsize=(12, 7.6), dpi=150)
    (a, b), (c, d) = axes

    week = gold("fact_bar_week").merge(dates, left_on="week_key", right_on="date_key")
    sold = gold("fact_bar_stock_week").groupby("week_key")["sold_qty"].sum()
    week["bottles"] = week["week_key"].map(sold)
    rise = pd.Timestamp("2026-06-29")
    a.plot(week["date"], week["bottles"], color=BLUE, linewidth=2)
    for part, at in ((week[week["date"] < rise], "2026-02-02"), (week[week["date"] >= rise], "2026-08-31")):
        m = part["bottles"].mean()
        a.hlines(m, part["date"].min(), part["date"].max(), color=INK, linewidth=1, linestyle="--")
        a.annotate(f"average {m:,.0f}", (pd.Timestamp(at), 200), fontsize=9, color=INK)
    a.axvline(rise, color=SOFT, linewidth=1)
    a.annotate("new prices", (rise, 2250), xytext=(5, 0), textcoords="offset points", fontsize=9, color=SOFT)
    a.set_ylim(0, 2400)
    style(a, "Bar: bottles sold per week")

    b.plot(week["date"], week["typed_net_profit"] / 1e3, color="#f2a600", linewidth=2, label="As typed")
    b.plot(week["date"], week["net_profit_restated"] / 1e3, color=BLUE, linewidth=2, label="Recalculated")
    b.legend(frameon=False, fontsize=9, labelcolor=INK, loc="upper right")
    b.set_ylim(0)
    style(b, "Bar: weekly net profit, thousands")
    for ax in (a, b):
        ax.xaxis.set_major_locator(matplotlib.dates.MonthLocator(interval=2))
        ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%b"))

    cash = gold("fact_grill_cash_day").merge(dates, on="date_key")
    day = cash.groupby(["day_of_week", "day_name"])["sales"].mean().reset_index()
    bars = c.bar(day["day_name"], day["sales"] / 1e3, color=ORANGE, width=0.6)
    c.bar_label(bars, fmt="%.0f", fontsize=9, color=INK, padding=3)
    style(c, "Grill: average sales per day, thousands")

    month = gold("kpi_month")
    month = month[month["section"] == "GRILL"]
    share = 100 * month["cost_of_goods"] / month["revenue"]
    names = [f"{pd.Timestamp(str(k)):%b}" for k in month["month_key"]]
    colors = [ORANGE if s > 43 else "#c2c2c2" for s in share]
    bars = d.bar(names, share, color=colors, width=0.6)
    d.bar_label(bars, fmt="%.0f%%", fontsize=9, color=INK, padding=3)
    style(d, "Grill: fish bought as % of sales (grey = purchases probably missing)")

    fig.tight_layout(h_pad=3, w_pad=3)
    out = ROOT / "docs" / "img" / "findings.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out)


if __name__ == "__main__":
    main()
