"""The Function, with a local folder instead of the lake and a fake database."""

from contextlib import nullcontext

import pytest
from conftest import RAW, book

pytest.importorskip("azure.functions")
from function_app import app, handle  # noqa: E402
from sable import sql  # noqa: E402
from sable.storage import LocalStorage  # noqa: E402


class Store(LocalStorage):
    def lock(self):
        return nullcontext()


class FakeDb:
    def __init__(self, fail_on=None):
        self.log, self.fail_on, self.closed = [], fail_on, False

    def cursor(self):
        return self

    def execute(self, q, params=()):
        self.log.append(q.split(" (")[0])

    def executemany(self, q, data):
        if self.fail_on and self.fail_on in q:
            raise RuntimeError("database error")
        self.log.append(q.split(" (")[0])

    def commit(self):
        self.log.append("COMMIT")

    def rollback(self):
        self.log.append("ROLLBACK")

    def close(self):
        self.closed = True


def test_workbook_goes_to_sql_in_one_transaction(tmp_path):
    db = FakeDb()
    handle("2026/grill_2026.xlsx", (RAW / "grill_2026.xlsx").read_bytes(), Store(tmp_path), lambda: db)
    assert db.log[0] == "DELETE FROM gold.fact_dq_issue"  # children first
    assert db.log.index("INSERT INTO gold.dim_date") < db.log.index("INSERT INTO gold.fact_grill_sales")
    assert db.log[-1] == "COMMIT" and db.log.count("COMMIT") == 1 and db.closed


def test_failed_load_rolls_back(tmp_path):
    db = FakeDb(fail_on="fact_expense")
    with pytest.raises(RuntimeError):
        handle("grill_2026.xlsx", (RAW / "grill_2026.xlsx").read_bytes(), Store(tmp_path), lambda: db)
    assert db.log[-1] == "ROLLBACK" and "COMMIT" not in db.log and db.closed


def test_wrong_file_is_rejected_without_retry(tmp_path):
    store = Store(tmp_path)
    handle("holiday.xlsx", book("Sheet1", {"A1": "hi"}), store, pytest.fail)
    assert "neither a grill" in store.read("rejected/holiday.xlsx.txt").decode()


def test_other_files_are_ignored(tmp_path):
    for name, data in (("notes.txt", b"x"), ("empty.xlsx", b"")):
        handle(name, data, Store(tmp_path), pytest.fail)
    assert Store(tmp_path).list("") == []


def test_trigger_settings():
    f = app.get_functions()[0]
    trigger = f.get_trigger().get_dict_repr()
    assert f.get_function_name() == "process_workbook"
    assert trigger["path"] == "raw/{name}" and trigger["connection"] == "LAKE"
    assert (
        str(trigger["source"].value if hasattr(trigger["source"], "value") else trigger["source"])
        == "EventGrid"
    )


def test_null_handling(gold):
    r = sql.rows(gold["fact_grill_cash_day"])
    assert any(None in row for row in r) and not any(v != v for row in r for v in row)
