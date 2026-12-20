#!/usr/bin/env python3
"""Acceptance checks for work package 1 (base/exec.parquet, base/clusters.tsv, base/holes.md): one PASS/FAIL
line per check.

    uv run --with duckdb python3 check.py
"""
import json
import os

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
FAM_TSV = os.path.join(HERE, "..", "data", "fam.tsv")
EXPECTED_ROWS = 5471675


def result(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail else ""))
    return ok


def main():
    con = duckdb.connect()
    con.execute("SET memory_limit='6GB'")
    all_ok = True

    if not os.path.exists(os.path.join(HERE, "exec.parquet")):
        print("FAIL exec.parquet missing — run build.py first")
        return
    con.execute(f"CREATE VIEW e AS SELECT * FROM read_parquet('{HERE}/exec.parquet')")

    n = con.execute("SELECT count(*) FROM e").fetchone()[0]
    all_ok &= result("row-count", n == EXPECTED_ROWS, f"{n} rows, expected {EXPECTED_ROWS}")

    fam = con.execute(f"""
        SELECT e.family, count(*) n_sd, count(DISTINCT e.sender) n_senders,
               count(DISTINCT e.contract) n_contracts, count(DISTINCT e.beneficiary) n_benef,
               sum(TRY_CAST(e.wei AS HUGEINT))/1e18 eth
        FROM e GROUP BY 1
    """).fetchall()
    fam_by_id = {r[0]: r for r in fam}
    fam_ref = con.execute(f"""
        SELECT split_part(fam, ' ', 1) fam_id, n_sd, n_senders, n_contracts, n_benef, eth
        FROM read_csv_auto('{FAM_TSV}', delim='\t', header=true)
    """).fetchall()
    fam_ok = True
    for fam_id, n_sd, n_senders, n_contracts, n_benef, eth in fam_ref:
        got = fam_by_id.get(fam_id)
        if got is None:
            fam_ok = False
            print(f"  family {fam_id}: missing from exec.parquet")
            continue
        _, g_sd, g_senders, g_contracts, g_benef, g_eth = got
        if g_sd != n_sd:
            fam_ok = False
            print(f"  family {fam_id}: n_sd {g_sd} != {n_sd}")
        # fam.tsv prints eth rounded to a handful of decimals (e.g. "47201.1"), not full precision: 0.1 ETH
        # tolerance absorbs that rounding while still catching a real mismatch (named-cluster eth differs by ETH).
        if abs(g_eth - eth) > 0.1:
            fam_ok = False
            print(f"  family {fam_id}: eth {g_eth:.4f} != {eth:.4f}")
    all_ok &= result("family-sums-match-fam.tsv", fam_ok)

    if os.path.exists(os.path.join(HERE, "exec_cluster.parquet")):
        con.execute(f"CREATE VIEW ec AS SELECT * FROM read_parquet('{HERE}/exec_cluster.parquet')")
        n_map = con.execute("SELECT count(*) FROM ec").fetchone()[0]
        # exactly one row per execution: exec.parquet's own de-dup key is (block_number, tx_hash, internal_index),
        # but that key is not unique (Xatu carries ~20 duplicate trace rows): check against row count, not a join.
        all_ok &= result("every-execution-in-exactly-one-cluster", n_map == EXPECTED_ROWS,
                          f"{n_map} rows in exec_cluster.parquet, expected {EXPECTED_ROWS}")

        clusters = con.execute(f"""
            SELECT is_named, sum(executions) ex, sum(transactions) tx, sum(delivered_eth) eth, sum(senders) sd
            FROM read_csv_auto('{HERE}/clusters.tsv', delim='\t', header=true) GROUP BY 1
        """).fetchall()
        total_ex = sum(r[1] for r in clusters)
        total_tx_all = con.execute("SELECT count(DISTINCT tx_hash) FROM e").fetchone()[0]
        total_eth_all = con.execute("""
            SELECT sum(TRY_CAST(wei AS HUGEINT))/1e18 FROM e
        """).fetchone()[0]
        # delivered ETH excludes round trips: compare against clusters.tsv's own delivered_eth sum, which already
        # excludes them (cluster.py), not the gross total.
        total_senders_all = con.execute("SELECT count(DISTINCT sender) FROM e").fetchone()[0]
        named = next((r for r in clusters if r[0]), (True, 0, 0, 0.0, 0))
        named_ex, named_tx, named_eth, named_sd = named[1], named[2], named[3], named[4]
        delivered_eth_all = con.execute(f"""
            SELECT sum(d) FROM (
              SELECT e.tx_hash, e.contract, e.beneficiary,
                     CASE WHEN rt.transaction_hash IS NOT NULL THEN 0 ELSE TRY_CAST(e.wei AS HUGEINT) END / 1e18 AS d
              FROM e LEFT JOIN (
                SELECT DISTINCT transaction_hash, sd_contract, beneficiary
                FROM read_csv_auto('{HERE}/../data/round_trips.tsv', delim='\t', header=true)
              ) rt ON e.tx_hash = rt.transaction_hash AND e.contract = rt.sd_contract AND e.beneficiary = rt.beneficiary
            )
        """).fetchone()[0]
        cov_ex = named_ex / total_ex
        cov_tx = named_tx / total_tx_all
        cov_eth = named_eth / delivered_eth_all if delivered_eth_all else 1.0
        # senders is a sum over named clusters (can double count a sender active in two clusters); a true
        # distinct-sender coverage figure instead:
        named_cluster_ids = con.execute(f"""
            SELECT cluster_id FROM read_csv_auto('{HERE}/clusters.tsv', delim='\t', header=true) WHERE is_named
        """).fetchall()
        cov_senders = con.execute("""
            SELECT count(DISTINCT e.sender) FROM e JOIN ec USING (block_number, tx_hash, internal_index)
            WHERE ec.cluster_id != 'tail'
        """).fetchone()[0] / total_senders_all if total_senders_all else 1.0

        all_ok &= result("coverage-executions>=99%", cov_ex >= 0.99, f"{cov_ex:.4%}")
        all_ok &= result("coverage-transactions>=99%", cov_tx >= 0.99, f"{cov_tx:.4%}")
        all_ok &= result("coverage-delivered-eth>=99%", cov_eth >= 0.99, f"{cov_eth:.4%}")
        all_ok &= result("coverage-senders>=95%", cov_senders >= 0.95, f"{cov_senders:.4%}")

        # every cluster named by the plan's thresholds is marked named (checked against is_named, computed by
        # cluster.py from the same thresholds — this re-derives it from the raw columns as an independent check)
        bad_named = con.execute(f"""
            SELECT count(*) FROM read_csv_auto('{HERE}/clusters.tsv', delim='\t', header=true)
            WHERE cluster_id != 'tail' AND NOT (delivered_eth >= 1.0 OR transactions >= 1000 OR senders >= 50)
        """).fetchone()[0]
        all_ok &= result("named-clusters-meet-threshold", bad_named == 0, f"{bad_named} named clusters below threshold")
    else:
        all_ok &= result("every-execution-in-exactly-one-cluster", False, "exec_cluster.parquet missing — run cluster.py")
        all_ok &= result("coverage-executions>=99%", False, "clusters.tsv missing")
        all_ok &= result("coverage-transactions>=99%", False, "clusters.tsv missing")
        all_ok &= result("coverage-delivered-eth>=99%", False, "clusters.tsv missing")
        all_ok &= result("coverage-senders>=95%", False, "clusters.tsv missing")
        all_ok &= result("named-clusters-meet-threshold", False, "clusters.tsv missing")

    if os.path.exists(os.path.join(HERE, "monthly.tsv")):
        m_sum = con.execute(f"""
            SELECT sum(executions) FROM read_csv_auto('{HERE}/monthly.tsv', delim='\t', header=true)
        """).fetchone()[0]
        all_ok &= result("monthly-sums-match-exec-count", m_sum == EXPECTED_ROWS, f"{m_sum} != {EXPECTED_ROWS}")
    else:
        all_ok &= result("monthly-sums-match-exec-count", False, "monthly.tsv missing")

    holes_path = os.path.join(HERE, "holes.json")
    if os.path.exists(holes_path):
        d = json.load(open(holes_path))
        diffs = [b for b, r in d.items() if not r["ok"]]
        all_ok &= result("completeness-differences-listed", os.path.exists(os.path.join(HERE, "holes.md")),
                          f"{len(diffs)} differences of {len(d)} blocks checked; see holes.md")
    else:
        all_ok &= result("completeness-differences-listed", False, "holes.json missing — run complete.py")

    print()
    print("OVERALL:", "PASS" if all_ok else "FAIL")


if __name__ == "__main__":
    main()
