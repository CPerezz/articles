#!/usr/bin/env python3
"""base/monthly.tsv: executions and transactions per named cluster (and the 'tail' row) per month.

Recomputes each row's cluster id straight from exec.parquet (the same formula as cluster.py) rather than joining
exec_cluster.parquet by (block_number, tx_hash, internal_index): that key is not unique (20 pairs of duplicate
rows inherited from Xatu's own canonical_execution_traces, see extract.py), so a join on it fans out.

    uv run --with duckdb python3 monthly.py
"""
import os

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "monthly.tsv")


def main():
    con = duckdb.connect()
    con.execute("SET memory_limit='4GB'")
    con.execute(f"CREATE VIEW e AS SELECT * FROM read_parquet('{HERE}/exec.parquet')")
    con.execute(f"CREATE VIEW c AS SELECT cluster_id FROM read_csv_auto('{HERE}/clusters.tsv', delim='\t', header=true) WHERE is_named")

    con.execute("""
    CREATE TABLE ephemeral_creators AS SELECT DISTINCT tx_hash, contract AS addr FROM e WHERE created_same_tx
    """)
    con.execute("""
    CREATE TABLE keyed AS
    SELECT e.month,
      e.tx_hash,
      CASE WHEN e.entry = e.contract OR lower(e.entry) = lower(e.sender) THEN NULL ELSE e.entry END AS entry_eff,
      CASE WHEN e.factory IS NULL THEN NULL
           WHEN lower(e.factory) = lower(e.sender) THEN NULL
           WHEN ec.addr IS NOT NULL THEN NULL
           ELSE e.factory END AS factory_eff,
      substr(md5(e.family || '|' || COALESCE(e.code_id,'') || '|' || e.path_signature || '|' ||
        COALESCE(CASE WHEN e.entry = e.contract OR lower(e.entry) = lower(e.sender) THEN NULL ELSE e.entry END, '') || '|' ||
        COALESCE(CASE WHEN e.factory IS NULL THEN NULL WHEN lower(e.factory) = lower(e.sender) THEN NULL
                      WHEN ec.addr IS NOT NULL THEN NULL ELSE e.factory END, '')), 1, 12) AS raw_cluster_id
    FROM e LEFT JOIN ephemeral_creators ec ON e.tx_hash = ec.tx_hash AND e.factory = ec.addr
    """)
    con.execute(f"""
    COPY (
      SELECT CASE WHEN c.cluster_id IS NOT NULL THEN k.raw_cluster_id ELSE 'tail' END AS cluster_id,
             k.month, count(*) AS executions, count(DISTINCT k.tx_hash) AS transactions
      FROM keyed k LEFT JOIN c ON k.raw_cluster_id = c.cluster_id
      GROUP BY 1, 2
      ORDER BY 1, 2
    ) TO '{OUT}' (DELIMITER '\t', HEADER true)
    """)
    n = con.execute(f"SELECT count(*), sum(executions) FROM read_csv_auto('{OUT}', delim='\t', header=true)").fetchone()
    print("wrote", OUT, n[0], "rows, sum(executions)=", n[1])


if __name__ == "__main__":
    main()
