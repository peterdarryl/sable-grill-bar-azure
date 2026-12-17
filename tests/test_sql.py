"""The T-SQL is translated to DuckDB, created, loaded and queried.

This checks columns, types, keys and view logic without a server. It does not replace a
first run on Azure SQL, where the same scripts are executed by the deploy workflow.
"""

import re
from pathlib import Path

import pytest

from sable import sql

duckdb = pytest.importorskip("duckdb")
sqlglot = pytest.importorskip("sqlglot")
SQL = Path(__file__).parents[1] / "sql"


def batches(name):
    text = re.sub(r"/\*.*?\*/", "", (SQL / name).read_text(), flags=re.S)
    return [b.strip() for b in re.split(r"^GO\s*$", text, flags=re.M) if b.strip()]


@pytest.fixture(scope="module")
def db(gold):
    con = duckdb.connect()
    con.execute("CREATE SCHEMA gold; CREATE SCHEMA rpt; CREATE SEQUENCE run_seq")
    for b in batches("01_schema.sql"):
        if "CREATE TABLE" not in b:
            continue
        b = b[b.index("CREATE TABLE") :]
        b = re.sub(r",\s*INDEX \w+ \([^)]*\)", "", b)
        b = re.sub(r"CONSTRAINT \w+ ", "", b).replace("IDENTITY(1, 1)", "DEFAULT nextval('run_seq')")
        b = b.replace("DEFAULT SYSUTCDATETIME()", "DEFAULT now()").replace("[", '"').replace("]", '"')
        b = re.sub(r"\bn?varchar\(\d+\)", "varchar", b).replace("datetime2(0)", "timestamp")
        con.execute(b.replace(" bit ", " boolean "))
    for b in batches("02_views.sql"):
        con.execute(sqlglot.transpile(b.replace("CREATE OR ALTER", "CREATE"), read="tsql", write="duckdb")[0])

    class Connection:  # the few pyodbc calls that load() uses
        def cursor(self):
            return self

        def execute(self, q, params=()):
            con.execute(q.replace("[", '"').replace("]", '"'), params)

        def executemany(self, q, data):
            con.executemany(q.replace("[", '"').replace("]", '"'), data)

        def commit(self): ...
        def rollback(self): ...

    n = sql.load(Connection(), gold, "test.xlsx")
    assert n == sum(len(gold[t]) for t in sql.TABLES)
    return con


def test_scripts_are_valid_tsql():
    for name in ("01_schema.sql", "02_views.sql"):
        for b in batches(name):
            sqlglot.parse(b, read="tsql", error_level=sqlglot.ErrorLevel.RAISE)


def test_columns_match_gold(gold):
    ddl = (SQL / "01_schema.sql").read_text()
    for t in sql.TABLES:
        body = re.search(rf"CREATE TABLE gold\.{t} \((.*?)\n\);", ddl, re.S).group(1)
        cols = re.findall(
            r"^    \[?(\w+)\]?\s+(?:int|date|smallint|tinyint|n?varchar|decimal|bit)", body, re.M
        )
        assert cols == list(gold[t].columns), t


def test_text_fits_its_columns(gold):
    ddl = (SQL / "01_schema.sql").read_text()
    for t in sql.TABLES:
        body = re.search(rf"CREATE TABLE gold\.{t} \((.*?)\n\);", ddl, re.S).group(1)
        for col, size in re.findall(r"^    \[?(\w+)\]?\s+n?varchar\((\d+)\)", body, re.M):
            longest = gold[t][col].dropna().astype(str).str.len().max()
            assert not longest > int(size), (t, col, longest)


def test_views(db, gold):
    k = gold["kpi_month"]
    rev, grill, bar = db.execute(
        "SELECT SUM(revenue), SUM(grill_revenue), SUM(bar_revenue) FROM rpt.business_month"
    ).fetchone()
    assert float(rev) == k["revenue"].sum() == float(grill) + float(bar)
    assert db.execute("SELECT COUNT(*) FROM rpt.data_quality").fetchone()[0] == len(gold["fact_dq_issue"])
    assert db.execute("SELECT COUNT(*) FROM rpt.grill_weekday").fetchone()[0] == 6
    over = db.execute("SELECT SUM(overstated_by) FROM rpt.bar_profit_check").fetchone()[0]
    w = gold["fact_bar_week"]
    assert float(over) == pytest.approx((w["typed_net_profit"] - w["net_profit_restated"]).sum(), abs=1)
