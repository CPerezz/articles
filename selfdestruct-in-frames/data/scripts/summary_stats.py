#!/usr/bin/env python3
"""Headline statistics for the article from the base feature table (base/exec.parquet) and the per-package results.

    uv run --with duckdb python analysis/summary_stats.py     # writes analysis/summary_stats.json

Pins: window blocks 24,031,780 to 26,649,505 (2025-12-17 to 2026-12-17). DuckDB capped at 4 GB.
"""
import csv
import json
import os

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
P = os.path.dirname(HERE)
EXEC = os.path.join(P, "base", "exec.parquet")
OUT = os.path.join(HERE, "summary_stats.json")

c = duckdb.connect()
c.sql("SET memory_limit='4GB'; SET threads=4")
c.sql(f"CREATE VIEW e AS SELECT * REPLACE (CAST(wei AS DOUBLE) AS wei) FROM '{EXEC}'")
res = {}


def rows(sql):
    cur = c.sql(sql)
    cols = cur.columns
    return [dict(zip(cols, r)) for r in cur.fetchall()]


res["columns"] = [r[0] for r in c.sql("DESCRIBE e").fetchall()]
res["totals"] = rows("SELECT count(*) executions, count(DISTINCT tx_hash) transactions, sum(wei)/1e18 eth FROM e")[0]
res["by_family"] = rows("""SELECT family, count(*) executions, count(DISTINCT tx_hash) transactions, sum(wei)/1e18 eth,
    count(*) FILTER (WHERE created_same_tx) deletes, count(*) FILTER (WHERE in_reverted_subcall) in_reverted
    FROM e GROUP BY family ORDER BY family""")
res["depth"] = rows("""SELECT least(depth, 4) depth, count(*) executions, count(DISTINCT tx_hash) transactions
    FROM e GROUP BY 1 ORDER BY 1""")
res["depth_by_family"] = rows("""SELECT family, count(*) FILTER (WHERE depth = 0) d0, count(*) FILTER (WHERE depth >= 1) d1plus,
    count(*) FILTER (WHERE is_init_code) in_init_code FROM e GROUP BY family ORDER BY family""")
res["beneficiary_kind"] = rows("""SELECT beneficiary_kind, count(*) executions, count(*) FILTER (WHERE wei > 0) with_value,
    sum(wei)/1e18 eth FROM e GROUP BY 1 ORDER BY executions DESC""")
res["contract_is_sender"] = rows("SELECT count(*) n FROM e WHERE contract_is_sender")[0]
res["straddle"] = rows("""SELECT count(*) executions, count(DISTINCT tx_hash) transactions FROM e
    WHERE created_same_tx AND straddle_subcalls""")[0]
cols = set(res["columns"])
if "tx_type" in cols:
    res["tx_type"] = rows("SELECT tx_type, count(DISTINCT tx_hash) transactions FROM e GROUP BY 1 ORDER BY 2 DESC")
if "sender" in cols:
    res["senders"] = rows("SELECT family, count(DISTINCT sender) senders FROM e GROUP BY family ORDER BY family")
    res["senders_total"] = rows("SELECT count(DISTINCT sender) senders FROM e")[0]
    res["sender_concentration"] = rows("""WITH s AS (SELECT sender, count(DISTINCT tx_hash) n FROM e GROUP BY sender)
        SELECT count(*) FILTER (WHERE n <= 10) le10, count(*) FILTER (WHERE n > 1000) gt1000,
        sum(n) FILTER (WHERE n > 1000) txs_gt1000, sum(n) txs FROM s""")[0]
with open(OUT, "w") as fh:
    json.dump(res, fh, indent=1, default=str)
print(json.dumps(res, indent=1, default=str))
