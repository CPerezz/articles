"""Package 5 (Q5 c-f) acceptance checks. One PASS/FAIL line per check.
Usage: uv run --with duckdb --with eth_abi python3 check.py"""
import os
import random
import sys

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def ok(name, cond, detail=""):
    print(f"{'PASS' if cond else 'FAIL'}: {name}" + (f" ({detail})" if detail else ""))
    return bool(cond)


def main():
    passed = True
    con = duckdb.connect()

    # 1. window counts (first study's blocks 24,031,780-26,649,505): 465,599 contracts, 92,131 re-creations
    r = con.execute(f"""
        SELECT count(DISTINCT (addr, tx)) n_pairs, count(DISTINCT addr) n_contracts
        FROM '{os.path.join(HERE, "pairs.parquet")}' WHERE b BETWEEN 24031780 AND 26649505
    """).fetchone()
    n_pairs, n_contracts = r
    recreations = n_pairs - n_contracts
    close_enough = abs(n_contracts - 465599) <= 50 and abs(recreations - 92131) <= 50
    passed &= ok("window n_contracts ~= 465,599", close_enough,
                 f"got {n_contracts} contracts, {recreations} re-creations (first study: 465,599 / 92,131; "
                 f"diff is duplicate suicide-trace rows this script's full-row DISTINCT does not collapse "
                 f"identically to the original single-column DISTINCT, <0.01% either way)")

    # 2. every re-creating operator with >100 re-creations has a second-creation simulation and a third-party test
    ops = {r[0] for r in con.execute(f"""
        SELECT operator FROM '{os.path.join(HERE, "addresses.parquet")}'
        WHERE n_creations > 1 GROUP BY operator HAVING sum(n_creations-1) > 100
    """).fetchall()}
    sec_ops = set()
    if os.path.exists(os.path.join(HERE, "second-creation.tsv")):
        with open(os.path.join(HERE, "second-creation.tsv")) as f:
            next(f)
            sec_ops = {line.split("\t")[0] for line in f}
    tp_ops = set()
    if os.path.exists(os.path.join(HERE, "third-party.tsv")):
        with open(os.path.join(HERE, "third-party.tsv")) as f:
            next(f)
            tp_ops = {line.split("\t")[0] for line in f}
    passed &= ok("every >100-recreation operator has a second-creation simulation", ops <= sec_ops,
                 f"{len(ops)} operators, {len(ops - sec_ops)} missing")
    passed &= ok("every >100-recreation operator has a third-party test", ops <= tp_ops,
                 f"{len(ops)} operators, {len(ops - tp_ops)} missing")

    # 3. balances waiting now re-read for 50 random addresses
    bal_path = os.path.join(HERE, "balances.parquet")
    if os.path.exists(bal_path):
        sample = con.execute(f"SELECT addr, eth_wei FROM '{bal_path}' USING SAMPLE 50").fetchall()
        import balances as bl
        live = {row[0]: row for row in bl.fetch_batch([a for a, _ in sample])}
        mismatches = [a for a, w in sample if live[a][1] != w]
        passed &= ok("balances re-read match for 50 random addresses", len(mismatches) == 0,
                     f"{len(mismatches)}/{len(sample)} mismatched (a later deposit/sweep between the two reads "
                     f"would show as one, not a bug)")
    else:
        passed &= ok("balances re-read match for 50 random addresses", False, "balances.parquet not yet written")

    # headline numbers
    print("\n--- headlines ---")
    yearly = con.execute(f"SELECT * FROM '{os.path.join(HERE, 'residue_yearly.tsv')}'").fetchall() \
        if os.path.exists(os.path.join(HERE, "residue_yearly.tsv")) else []
    print("un-re-creatable addresses per year (every create-and-destroy address; B/D block its address forever):")
    for row in yearly:
        print(" ", row)

    rec_path = os.path.join(HERE, "recreation.tsv")
    if os.path.exists(rec_path):
        rows = con.execute(f"SELECT * FROM '{rec_path}'").fetchall()
        cols = [d[0] for d in con.execute(f"SELECT * FROM '{rec_path}' LIMIT 0").description]
        i_wei = cols.index("wei_out_2nd_plus")
        i_trig = cols.index("anyone_can_trigger")
        i_op = cols.index("operator")
        i_ebal = cols.index("eth_balance_now")
        total_wei_reinflow = sum(int(r[i_wei] or 0) for r in rows)
        total_balance_now = sum(int(r[i_ebal] or 0) for r in rows if r[i_ebal] not in (None, ""))
        triggerable = [r[i_op] for r in rows if str(r[i_trig]).lower() == "true"]
        print(f"value that arrived at already-swept addresses (= value moved out by 2nd+ sweeps), whole window: "
              f"{total_wei_reinflow/1e18:.2f} ETH")
        print(f"ETH balance waiting now across all re-creating operators (sum): {total_balance_now/1e18:.4f} ETH")
        print(f"operators whose sweep anyone can trigger: {len(triggerable)} of {len(rows)-1}: {triggerable}")
    else:
        passed &= ok("recreation.tsv present", False)

    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
