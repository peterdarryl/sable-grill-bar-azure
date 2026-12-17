"""Loading behaviour: idempotent, month by month, either layout, clear errors."""

from pathlib import Path

import pandas as pd
import pytest
from conftest import RAW, book
from openpyxl import load_workbook

from sable import make_template, pipeline
from sable.parsers.template import TemplateError
from sable.storage import LocalStorage
from sable.workbook import MissingCachedValues


def snapshot(store):
    return {p: pd.read_parquet(Path(store.root) / p) for p in store.list("gold")}


def test_loading_twice_changes_nothing(loaded, tmp_path):
    store = LocalStorage(tmp_path)
    data = (RAW / "bar_2026.xlsx").read_bytes()
    pipeline.run(data, "bar_2026.xlsx", store)
    before, files = snapshot(store), store.list("")
    pipeline.run(data, "bar_2026.xlsx", store)
    assert store.list("") == files
    for p, df in snapshot(store).items():
        pd.testing.assert_frame_equal(df, before[p])


def test_order_of_files_does_not_matter(loaded, tmp_path):
    store = LocalStorage(tmp_path)
    for name in ("bar_2026.xlsx", "grill_2026.xlsx"):  # the fixture loads grill first
        result = pipeline.run((RAW / name).read_bytes(), name, store)
    for t, df in result.gold.items():
        pd.testing.assert_frame_equal(df, loaded[1].gold[t])


def test_one_section_alone_works(tmp_path):
    result = pipeline.run((RAW / "grill_2026.xlsx").read_bytes(), "grill_2026.xlsx", LocalStorage(tmp_path))
    assert set(result.gold["kpi_week"]["section"]) == {"GRILL"}


def test_template_round_trip(silver, gold, tmp_path):
    """September re-entered in the clean template gives the same month."""
    data = make_template.build(make_template.example(silver, "2026-09"))
    store = LocalStorage(tmp_path)
    result = pipeline.run(data, "september.xlsx", store)
    assert result.layout == "template"
    new = result.gold["kpi_month"].set_index(["month_key", "section"]).loc[20260901]
    old = gold["kpi_month"].set_index(["month_key", "section"]).loc[20260901]
    for section, col in [
        ("GRILL", "revenue"),
        ("GRILL", "cost_of_goods"),
        ("GRILL", "operating_expenses"),
        ("GRILL", "owner_withdrawals"),
        ("BAR", "revenue"),
    ]:
        assert new.loc[section, col] == pytest.approx(old.loc[section, col]), (section, col)


def test_new_month_is_added_and_correction_replaces(loaded, silver, tmp_path):
    store = LocalStorage(tmp_path)
    pipeline.run((RAW / "grill_2026.xlsx").read_bytes(), "grill_2026.xlsx", store)
    ex = make_template.example(silver, "2026-09")
    sales = ex["grill_sales"].copy()
    sales["amount"] *= 2
    result = pipeline.run(make_template.build({**ex, "grill_sales": sales}), "fix.xlsx", store)
    f = result.gold["fact_grill_sales"].merge(result.gold["dim_date"], on="date_key")
    by = f.groupby("month")["amount"].sum()
    assert by[9] == 2 * 1_217_460 and by[8] == 1_726_140


def test_wrong_files_give_a_readable_error(tmp_path):
    store = LocalStorage(tmp_path)
    with pytest.raises(pipeline.UnknownLayoutError, match="neither a grill"):
        pipeline.run(book("Sheet1", {"A1": "hello"}), "x.xlsx", store)
    with pytest.raises(TemplateError, match="amount"):
        pipeline.run(
            book("grill_sales", {"A1": "date", "B1": "station", "C1": "product", "D1": "quantity"}),
            "x.xlsx",
            store,
        )
    with pytest.raises(MissingCachedValues, match="save it"):
        pipeline.run(book("JUNE", {"A1": "=1+1", "A2": "=2+2"}), "x.xlsx", store)
    assert store.list("") == []


def test_published_files_carry_no_author():
    for f in RAW.glob("*.xlsx"):
        props = load_workbook(f).properties
        assert props.creator == props.lastModifiedBy == "Sable Grill & Bar"
