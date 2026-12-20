"""Q5 (f): rules C and E over the whole window (Cancun, 19,426,587, to 26,649,505), from reuse/pairs.parquet
(no new panda query; same definition as probes 5 and 6 of the study's data plan).
- Rule C's upper bound: create-and-destroy pairs whose create sits below the top call (depth >= 1) and whose
  first direct sub-call of the entry differs from the destroy's first direct sub-call.
- Rule E: executions whose contract is the transaction's own sender.
Usage: uv run --with duckdb python3 rule_ce.py"""
import os

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))

if __name__ == "__main__":
    con = duckdb.connect()
    pq = f"'{os.path.join(HERE, 'pairs.parquet')}'"
    below_top = con.execute(f"SELECT count(), count(DISTINCT tx) FROM {pq} WHERE NOT ctop").fetchone()
    straddle = con.execute(f"""
        SELECT count(), count(DISTINCT tx) FROM {pq}
        WHERE NOT ctop AND split_part(ta, '_', 1) != split_part(cta, '_', 1)
    """).fetchone()
    rule_e = con.execute(f"SELECT count() FROM {pq} WHERE addr = sender").fetchone()[0]
    total = con.execute(f"SELECT count() FROM {pq}").fetchone()[0]
    print(f"total create-and-destroy executions (Cancun-now): {total}")
    print(f"create below the top call: {below_top[0]} pairs, {below_top[1]} transactions")
    print(f"rule C upper bound (create/destroy under different direct sub-calls): "
          f"{straddle[0]} pairs, {straddle[1]} transactions")
    print(f"rule E (contract is the transaction's own sender): {rule_e}")
    with open(os.path.join(HERE, "rule_ce.tsv"), "w") as f:
        f.write("metric\tpairs\ttransactions\n")
        f.write(f"total\t{total}\t\n")
        f.write(f"create_below_top\t{below_top[0]}\t{below_top[1]}\n")
        f.write(f"rule_c_straddle\t{straddle[0]}\t{straddle[1]}\n")
        f.write(f"rule_e_self_sender\t{rule_e}\t\n")
