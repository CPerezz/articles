#!/usr/bin/env python3
"""Builds base/exec.parquet: one row per SELFDESTRUCT execution of the window, from raw/s_*.tsv (extract.py),
raw/p_*.tsv (ancestor path), raw/ih_codeid.tsv and raw/existing_codeid.tsv (codeid.py via init_sample.py /
existing_codeid.py) and raw/benef_kind.tsv (benef_kind.py). DuckDB, capped at 6 GB.

    uv run --with duckdb python3 build.py
"""
import os

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "raw")
OUT = os.path.join(HERE, "exec.parquet")
XEN_CODEID = open(os.path.join(RAW, "xen_codeid.txt")).read().strip()


def main():
    con = duckdb.connect()
    con.execute("SET memory_limit='6GB'")
    con.execute("SET threads=4")

    # ClickHouse's TSV output marks NULL as the literal two characters \N, not an empty field (an empty field is a
    # real empty string, e.g. a deploy transaction's `to_address`); DuckDB's CSV reader defaults the other way.
    con.execute(f"""
        CREATE VIEW s AS SELECT * FROM read_csv_auto('{RAW}/s_*.tsv', delim='\t', header=true, union_by_name=true, all_varchar=true, nullstr='\\N')
    """)
    con.execute(f"""
        CREATE VIEW p AS SELECT * FROM read_csv_auto('{RAW}/p_*.tsv', delim='\t', header=true, union_by_name=true, all_varchar=true, nullstr='\\N')
    """)
    con.execute(f"CREATE VIEW codeid_created AS SELECT * FROM read_csv_auto('{RAW}/ih_codeid.tsv', delim='\t', header=true, types={{'ih': 'VARCHAR'}})")
    con.execute(f"CREATE VIEW codeid_existing AS SELECT * FROM read_csv_auto('{RAW}/existing_codeid.tsv', delim='\t', header=true)")
    con.execute(f"CREATE VIEW benefkind AS SELECT * FROM read_csv_auto('{RAW}/benef_kind.tsv', delim='\t', header=true)")

    con.execute(f"""
    CREATE TABLE base AS
    WITH s2 AS (
      -- extract.py's `created` is `(c.result_address != '')`: NULL (not '0'), by SQL's three-valued logic, when
      -- there is no matching create row. COALESCE it to a clean boolean before using it to pick a join or branch.
      SELECT *, COALESCE(created, '0') = '1' AS created_same_tx FROM s
    ),
    j AS (
      SELECT
        s.blk::BIGINT AS block_number,
        s.tx AS tx_hash,
        s.ii AS internal_index,
        s.ta AS ta,
        s.contract AS contract,
        s.benef AS beneficiary,
        -- Kept as a decimal-string VARCHAR, not HUGEINT: this DuckDB build's parquet writer silently narrows
        -- HUGEINT to DOUBLE (loses precision above 2^53, i.e. for any SELFDESTRUCT above about 0.009 ETH).
        -- Consumers TRY_CAST(wei AS HUGEINT) when summing.
        CAST(TRY_CAST(s.wei AS HUGEINT) AS VARCHAR) AS wei,
        s.fam AS family,
        s.sender AS sender,
        s.entry AS entry,
        TRY_CAST(s.ttype AS SMALLINT) AS tx_type,
        (s.ok = 'true') AS tx_ok,
        s.created_same_tx AS created_same_tx,
        s.creator AS creator,
        s.cta AS cta,
        s.ih AS ih,
        s.d AS block_date,
        p.reverted AS p_reverted,
        p.exec_at AS exec_at,
        p.path AS path,
        ce.code_id AS code_id_created,
        cx.code_id AS code_id_existing,
        COALESCE(bk.kind, 'no code') AS benef_kind_raw
      FROM s2 s
      LEFT JOIN p ON s.tx = p.tx AND s.ii = p.ii
      LEFT JOIN codeid_created ce ON s.ih = ce.ih AND s.created_same_tx
      LEFT JOIN codeid_existing cx ON lower(s.contract) = cx.address AND NOT s.created_same_tx
      LEFT JOIN benefkind bk ON s.benef = bk.benef
    ),
    k AS (
      SELECT *,
        CASE WHEN ta = '' THEN NULL ELSE len(string_split(ta, '_')) - 1 END AS depth,
        (exec_at = 'create') AS is_init_code,
        (p_reverted = '1') AS in_reverted_subcall,
        CASE WHEN family = '2' THEN '{XEN_CODEID}'
             WHEN created_same_tx THEN code_id_created
             ELSE code_id_existing END AS code_id,
        (beneficiary = contract) AS benef_is_self,
        (lower(contract) = lower(sender)) AS contract_is_sender,
        CASE WHEN created_same_tx AND cta != '' AND
                  string_split(ta, '_')[1] != string_split(cta, '_')[1]
             THEN true ELSE false END AS straddle_subcalls,
        CASE WHEN created_same_tx THEN creator ELSE NULL END AS factory,
        substr(block_date, 1, 7) AS month
      FROM j
    ),
    m AS (
      SELECT *,
        md5(COALESCE(path, '') || '|' || COALESCE(code_id, '')) AS path_signature,
        CASE WHEN benef_is_self THEN 'self' ELSE benef_kind_raw END AS beneficiary_kind,
        COUNT(*) OVER (PARTITION BY contract ORDER BY block_number, tx_hash, internal_index
                       ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) > 0 AS created_before_in_window,
        COUNT(*) OVER (PARTITION BY contract ORDER BY block_number, tx_hash, internal_index
                       ROWS BETWEEN 1 FOLLOWING AND UNBOUNDED FOLLOWING) > 0 AS recreated_later_in_window
      FROM k
    )
    SELECT
      block_number, tx_hash, internal_index, family, contract, beneficiary, wei, created_same_tx,
      is_init_code, depth, in_reverted_subcall, beneficiary_kind, contract_is_sender,
      straddle_subcalls, created_before_in_window, recreated_later_in_window, tx_type, sender, entry,
      factory, path_signature, code_id, month
    FROM m
    """)

    n = con.execute("SELECT count(*) FROM base").fetchone()[0]
    print("rows:", n)
    con.execute(f"COPY base TO '{OUT}' (FORMAT PARQUET)")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
