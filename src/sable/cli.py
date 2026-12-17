"""Run the pipeline on a laptop, without Azure.

sable run data/raw/grill_2026.xlsx data/raw/bar_2026.xlsx --out build
sable template data/samples/monthly_template.xlsx
sable load --out build          (needs SQL_CONNECTION)
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import pandas as pd

from . import make_template, pipeline
from .storage import LocalStorage


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="sable", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="process workbooks into silver and gold")
    r.add_argument("files", nargs="+", type=Path)
    r.add_argument("--out", type=Path, default=Path("build"))
    r.add_argument("--csv", action="store_true", help="also write gold as CSV")
    t = sub.add_parser("template", help="write the empty clean template")
    t.add_argument("file", type=Path)
    s = sub.add_parser("load", help="load gold into SQL Server / Azure SQL")
    s.add_argument("--out", type=Path, default=Path("build"))
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    if a.cmd == "template":
        a.file.parent.mkdir(parents=True, exist_ok=True)
        a.file.write_bytes(make_template.build())
        return 0
    store = LocalStorage(a.out)
    if a.cmd == "load":
        from . import sql

        gold = {
            Path(f).stem: pd.read_parquet(a.out / f) for f in store.list("gold") if f.endswith(".parquet")
        }
        with sql.connect() as con:
            sql.load(con, gold, source_file="cli")
        return 0
    gold = {}
    for f in a.files:
        gold = pipeline.run(f.read_bytes(), f.name, store).gold
    for name, df in gold.items():
        print(f"{name:22s}{len(df):6d} rows")
        if a.csv:
            store.write(f"csv/{name}.csv", df.to_csv(index=False).encode())
    n = gold["fact_dq_issue"].merge(gold["dim_dq_rule"], on="rule_id")["severity"].value_counts()
    print("data-quality findings:", ", ".join(f"{v} {k}" for k, v in n.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
