"""Trading calendar: open Tuesday to Sunday, weeks keyed by their Monday."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd


def week_start(d: date | pd.Timestamp) -> date:
    d = pd.Timestamp(d).date()
    return d - timedelta(days=d.weekday())


def is_open(d: date | pd.Timestamp) -> bool:
    return pd.Timestamp(d).weekday() != 0


def open_days(first: date, last: date) -> list[date]:
    return [d.date() for d in pd.date_range(first, last) if is_open(d)]
