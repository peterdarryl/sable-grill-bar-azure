"""Thin wrapper around openpyxl: values and formulas side by side, plus lineage."""

from __future__ import annotations

import io
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import openpyxl
from openpyxl.utils import get_column_letter

from .vocab import MONTHS, norm


@dataclass
class Sheet:
    title: str
    month: int | None
    values: list[list[object]]
    formulas: list[list[object]]

    @property
    def n_rows(self) -> int:
        return len(self.values)

    @property
    def n_cols(self) -> int:
        return max((len(r) for r in self.values), default=0)

    def _get(self, grid: list[list[object]], row: int, col: int) -> object:
        if 1 <= row <= len(grid) and 1 <= col <= len(grid[row - 1]):
            return grid[row - 1][col - 1]
        return None

    def val(self, row: int, col: int) -> object:
        """Cell value (1-based); blank strings count as empty."""
        v = self._get(self.values, row, col)
        return None if isinstance(v, str) and not v.strip() else v

    def num(self, row: int, col: int) -> float | None:
        v = self.val(row, col)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    def text(self, row: int, col: int) -> str | None:
        v = self.val(row, col)
        return norm(v) if isinstance(v, str) else None

    def is_formula(self, row: int, col: int) -> bool:
        v = self._get(self.formulas, row, col)
        return isinstance(v, str) and v.startswith("=")

    @staticmethod
    def ref(row: int, col: int) -> str:
        return f"{get_column_letter(col)}{row}"


class MissingCachedValues(ValueError):
    """The workbook holds formulas that were never calculated."""


def open_workbook(source: str | Path | bytes) -> list[Sheet]:
    """Read every sheet twice: calculated values, and the formulas behind them."""

    def load(data_only: bool) -> openpyxl.Workbook:
        src = io.BytesIO(source) if isinstance(source, bytes) else source
        return openpyxl.load_workbook(src, data_only=data_only)

    values, formulas = load(True), load(False)
    sheets = []
    n_formula = n_empty = 0
    for ws in values.worksheets:
        vals = [[c for c in r] for r in ws.iter_rows(min_row=1, min_col=1, values_only=True)]
        forms = [[c for c in r] for r in formulas[ws.title].iter_rows(min_row=1, min_col=1, values_only=True)]
        for rv, rf in zip(vals, forms, strict=True):
            for v, f in zip(rv, rf, strict=True):
                if isinstance(f, str) and f.startswith("="):
                    n_formula += 1
                    n_empty += v is None
        sheets.append(Sheet(ws.title, sheet_month(ws.title), vals, forms))
    if n_formula and n_empty / n_formula > 0.5:
        raise MissingCachedValues(
            "The workbook's formulas have no saved results. Open it in Excel or "
            "LibreOffice, save it, and upload it again."
        )
    return sheets


def sheet_month(title: str) -> int | None:
    for word in re.split(r"[^A-Z]+", title.upper()):
        if word in MONTHS:
            return MONTHS[word]
    return None


def workbook_year(sheets: list[Sheet], name: str = "") -> int:
    """Year from the file name, else the most common year among the date cells."""
    m = re.search(r"(20\d{2})", name)
    if m:
        return int(m.group(1))
    years = Counter(v.year for s in sheets for r in s.values for v in r if isinstance(v, datetime))
    if not years:
        raise ValueError("Cannot tell the year: put it in the file name, e.g. grill_2026.xlsx")
    return years.most_common(1)[0][0]
