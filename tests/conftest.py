import io
from pathlib import Path

import pytest
from openpyxl import Workbook

from sable import pipeline
from sable.storage import LocalStorage

RAW = Path(__file__).parents[1] / "data" / "raw"


@pytest.fixture(scope="session")
def loaded(tmp_path_factory):
    """Both real workbooks, processed once for the whole session."""
    store = LocalStorage(tmp_path_factory.mktemp("lake"))
    for name in ("grill_2026.xlsx", "bar_2026.xlsx"):
        result = pipeline.run((RAW / name).read_bytes(), name, store)
    return store, result


@pytest.fixture(scope="session")
def gold(loaded):
    return loaded[1].gold


@pytest.fixture(scope="session")
def silver(loaded):
    return pipeline.read_silver(loaded[0])[0]


def book(title: str, cells: dict[str, object]) -> bytes:
    """A one-sheet workbook from {'A1': value}."""
    wb = Workbook()
    ws = wb.active
    ws.title = title
    for ref, value in cells.items():
        ws[ref] = value
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def grid(rows: list[tuple], start_row: int = 1, start_col: int = 1) -> dict[str, object]:
    from openpyxl.utils import get_column_letter

    return {
        f"{get_column_letter(start_col + c)}{start_row + r}": v
        for r, row in enumerate(rows)
        for c, v in enumerate(row)
        if v is not None
    }
