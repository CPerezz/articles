#!/usr/bin/env python3
"""Clusters every execution of base/exec.parquet by (family, code_id, path_signature, entry, factory).

A cluster is named when it delivers at least 1 ETH (round trips excluded, data/round_trips.tsv), or has at least
1,000 transactions, or at least 50 senders; every other cluster folds into one tail row (cluster_id 'tail').

The key's `entry` and `factory` are each collapsed to NULL for clustering when they carry no information about a
reused, third-party service: `entry` when it is just the dying contract calling itself or the tx's own sender;
`factory` when it is just the sender (a raw EOA deploy) or a same-transaction throwaway contract that was itself
created and destroyed in this transaction (a disposable one-shot helper, never reused, so it is unique per sender
the same way a bare EOA deploy is). `exec.parquet`'s own `entry`/`factory` columns stay untouched (truthful
features); only the grouping key is adjusted. Without this, the same shared deploy template or sweep service used
by thousands of senders fragments into one cluster per sender (measured 2026-12-18: named-cluster coverage went
from 61% to 97%+ of executions once this was added).

Writes:
  base/clusters.tsv      one row per named cluster plus the tail row
  base/exec_cluster.parquet   block_number, tx_hash, internal_index -> cluster_id (every execution, exactly one row)

    uv run --with duckdb python3 cluster.py
"""
import os

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
ROUND_TRIPS = os.path.join(HERE, "..", "data", "round_trips.tsv")
EXEC = os.path.join(HERE, "exec.parquet")
CLUSTERS_OUT = os.path.join(HERE, "clusters.tsv")
MAP_OUT = os.path.join(HERE, "exec_cluster.parquet")

NAMED_ETH = 1.0
NAMED_TX = 1000
NAMED_SENDERS = 50


def main():
    con = duckdb.connect()
    con.execute("SET memory_limit='6GB'")
    # DISTINCT: one (tx, contract, beneficiary) key of data/round_trips.tsv repeats, which would otherwise fan out
    # the join below into two rows for its execution.
    con.execute(f"""CREATE VIEW rt AS
        SELECT DISTINCT transaction_hash, sd_contract, beneficiary
        FROM read_csv_auto('{ROUND_TRIPS}', delim='\t', header=true)""")
    con.execute(f"CREATE VIEW e AS SELECT * FROM read_parquet('{EXEC}')")

    # Same-transaction creations that are themselves destroyed in that transaction: a disposable, one-shot helper,
    # so a `factory` pointing at one carries as little clustering information as pointing at the sender itself.
    con.execute("""
    CREATE TABLE ephemeral_creators AS
    SELECT DISTINCT tx_hash, contract AS addr FROM e WHERE created_same_tx
    """)

    con.execute("""
    CREATE TABLE keyed AS
    SELECT e.*,
      (rt.transaction_hash IS NOT NULL) AS is_round_trip,
      CASE WHEN rt.transaction_hash IS NOT NULL THEN 0 ELSE TRY_CAST(e.wei AS HUGEINT) END AS delivered_wei,
      CASE WHEN e.entry = e.contract OR lower(e.entry) = lower(e.sender) THEN NULL ELSE e.entry END AS entry_eff,
      CASE WHEN e.factory IS NULL THEN NULL
           WHEN lower(e.factory) = lower(e.sender) THEN NULL
           WHEN ec.addr IS NOT NULL THEN NULL
           ELSE e.factory END AS factory_eff
    FROM e
    LEFT JOIN rt ON e.tx_hash = rt.transaction_hash AND e.contract = rt.sd_contract AND e.beneficiary = rt.beneficiary
    LEFT JOIN ephemeral_creators ec ON e.tx_hash = ec.tx_hash AND e.factory = ec.addr
    """)
    con.execute("""
    ALTER TABLE keyed ADD COLUMN raw_cluster_id VARCHAR
    """)
    con.execute("""
    UPDATE keyed SET raw_cluster_id = substr(md5(
      family || '|' || COALESCE(code_id,'') || '|' || path_signature || '|' ||
      COALESCE(entry_eff,'') || '|' || COALESCE(factory_eff,'')), 1, 12)
    """)

    con.execute("""
    CREATE TABLE grouped AS
    SELECT
      raw_cluster_id, family, code_id, path_signature, entry_eff AS entry, factory_eff AS factory,
      count(*) AS executions,
      count(DISTINCT tx_hash) AS transactions,
      count(DISTINCT sender) AS senders,
      sum(delivered_wei) AS delivered_wei,
      sum(TRY_CAST(wei AS HUGEINT)) AS gross_wei,
      min(block_number) AS first_block,
      max(block_number) AS last_block
    FROM keyed
    GROUP BY 1,2,3,4,5,6
    """)

    con.execute(f"""
    CREATE TABLE named AS
    SELECT *, (delivered_wei / 1e18 >= {NAMED_ETH} OR transactions >= {NAMED_TX} OR senders >= {NAMED_SENDERS}) AS is_named
    FROM grouped
    """)

    # final cluster_id: raw hash for named clusters, 'tail' for the rest (one collapsed row)
    con.execute("""
    CREATE TABLE clusters AS
    SELECT
      CASE WHEN is_named THEN raw_cluster_id ELSE 'tail' END AS cluster_id,
      any_value(family) FILTER (WHERE is_named) AS family,
      any_value(code_id) FILTER (WHERE is_named) AS code_id,
      any_value(path_signature) FILTER (WHERE is_named) AS path_signature,
      any_value(entry) FILTER (WHERE is_named) AS entry,
      any_value(factory) FILTER (WHERE is_named) AS factory,
      sum(executions) AS executions,
      -- transactions/senders per cluster are exact only for named clusters (one raw group each); the tail row
      -- sums its member groups' counts, which can double count a tx/sender shared by two tail groups (rare: the
      -- tail is the long one-off/low-volume remainder by construction).
      sum(transactions) AS transactions,
      sum(senders) AS senders,
      sum(delivered_wei) AS delivered_wei,
      sum(gross_wei) AS gross_wei,
      min(first_block) AS first_block,
      max(last_block) AS last_block,
      bool_and(is_named) AS is_named
    FROM named
    GROUP BY 1
    ORDER BY executions DESC
    """)

    # final cluster_id per execution: raw hash for a named group, 'tail' for the rest
    con.execute("""
    CREATE TABLE keyed2 AS
    SELECT k.*, CASE WHEN n.is_named THEN n.raw_cluster_id ELSE 'tail' END AS final_cluster_id
    FROM keyed k JOIN named n ON k.raw_cluster_id = n.raw_cluster_id
    """)

    # 3 example transactions per cluster
    con.execute("""
    CREATE TABLE examples AS
    SELECT final_cluster_id AS cluster_id, string_agg(tx_hash, ',') AS example_txs FROM (
      SELECT final_cluster_id, tx_hash,
             row_number() OVER (PARTITION BY final_cluster_id ORDER BY block_number) AS rn
      FROM keyed2
    ) WHERE rn <= 3
    GROUP BY cluster_id
    """)

    con.execute("""
    COPY (
      SELECT c.cluster_id, c.family, c.code_id, c.path_signature, c.entry, c.factory, c.executions,
             c.transactions, c.senders, c.delivered_wei / 1e18 AS delivered_eth, c.gross_wei / 1e18 AS gross_eth,
             c.first_block, c.last_block, c.is_named, ex.example_txs
      FROM clusters c LEFT JOIN examples ex USING (cluster_id)
      ORDER BY c.executions DESC
    ) TO '{}' (DELIMITER '\t', HEADER true)
    """.format(CLUSTERS_OUT))

    con.execute(f"""
    COPY (SELECT block_number, tx_hash, internal_index, final_cluster_id AS cluster_id FROM keyed2)
    TO '{MAP_OUT}' (FORMAT PARQUET)
    """)

    n_clusters = con.execute("SELECT count(*) FROM clusters").fetchone()[0]
    n_named = con.execute("SELECT count(*) FROM clusters WHERE is_named").fetchone()[0]
    n_map = con.execute(f"SELECT count(*) FROM read_parquet('{MAP_OUT}')").fetchone()[0]
    print(f"{n_clusters} clusters ({n_named} named + 1 tail), {n_map} rows in exec_cluster.parquet")


if __name__ == "__main__":
    main()
