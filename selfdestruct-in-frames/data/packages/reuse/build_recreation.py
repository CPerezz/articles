"""Builds reuse/recreation.tsv: one row per operator cluster (its `factory`), summarising everything else in
this folder. Small operators (<=100 re-creations, 2 % of volume) are folded into one 'tail' row, not itemised,
per the plan's cost note. Re-run any time; reads whatever reuse/inflow_parts/*.json and reuse/balances.parquet
exist so far (clearly marked incomplete if balances.parquet is still partial/missing).
Usage: uv run --with duckdb python3 build_recreation.py"""
import json
import os

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
MIN_RECREATIONS = 100
TOKENS = ["usdt", "usdc", "weth", "dai"]


def token_flows(rows, op_addrs):
    tin, tout = 0, 0
    addrset = op_addrs
    for b, tx, fr, addr, v, tok in rows:
        v = int(v)
        if addr in addrset:
            tin += v
        if fr in addrset:
            tout += v
    return tin, tout


def main():
    con = duckdb.connect()
    addr_pq = f"'{os.path.join(HERE, 'addresses.parquet')}'"
    ops = con.execute(f"""
        SELECT operator, count() n_addr, sum(n_creations) n_sweeps, sum(n_creations-1) n_recreations,
          min(first_block) first_block, max(last_block) last_block, sum(wei_out_2nd_plus) wei_out_2nd_plus
        FROM {addr_pq} WHERE n_creations > 1 GROUP BY operator
    """).fetchall()
    cols = ["operator", "n_addr", "n_sweeps", "n_recreations", "first_block", "last_block", "wei_out_2nd_plus"]

    bal_path = os.path.join(HERE, "balances.parquet")
    have_bal = os.path.exists(bal_path)
    bal_by_op = {}
    if have_bal:
        bal_rows = con.execute(f"""
            SELECT a.operator, sum(bl.eth_wei) eth_wei, sum(bl.usdt) usdt, sum(bl.usdc) usdc,
              sum(bl.weth) weth, sum(bl.dai) dai
            FROM {addr_pq} a JOIN '{bal_path}' bl ON bl.addr = a.addr
            WHERE a.n_creations > 1 GROUP BY a.operator
        """).fetchall()
        for r in bal_rows:
            bal_by_op[r[0]] = r[1:]

    sec = {}
    if os.path.exists(os.path.join(HERE, "second-creation.tsv")):
        with open(os.path.join(HERE, "second-creation.tsv")) as f:
            next(f)
            for line in f:
                p = line.rstrip("\n").split("\t")
                sec[p[0]] = (p[5], p[6])  # sim_status, sim_error

    tp = {}
    if os.path.exists(os.path.join(HERE, "third-party.tsv")):
        with open(os.path.join(HERE, "third-party.tsv")) as f:
            next(f)
            for line in f:
                p = line.rstrip("\n").split("\t")
                tp[p[0]] = (p[4], p[5])  # sim_status, sim_error

    out_rows = []
    tail = {"operator": "TAIL (<=100 re-creations each)", "n_addr": 0, "n_sweeps": 0, "n_recreations": 0,
            "first_block": 10 ** 12, "last_block": 0, "wei_out_2nd_plus": 0,
            "eth_wei": 0, "usdt": 0, "usdc": 0, "weth": 0, "dai": 0}
    for r in ops:
        d = dict(zip(cols, r))
        major = d["n_recreations"] > MIN_RECREATIONS
        row = dict(d)
        if major:
            op_addrs = {a for (a,) in con.execute(
                f"SELECT addr FROM {addr_pq} WHERE operator = ? AND n_creations > 1", [d["operator"]]).fetchall()}
            inflow_path = os.path.join(HERE, "inflow_parts", f"{d['operator']}.json")
            if os.path.exists(inflow_path):
                rows = json.load(open(inflow_path))["rows"]
                tin, tout = token_flows(rows, op_addrs)
            else:
                tin = tout = None
            row["token_in_wei_equiv"] = tin
            row["token_out_wei_equiv"] = tout
            eb = bal_by_op.get(d["operator"])
            if eb:
                row["eth_balance_now"], row["usdt_now"], row["usdc_now"], row["weth_now"], row["dai_now"] = eb
            s = sec.get(d["operator"])
            row["second_creation_status"], row["second_creation_err"] = s if s else ("", "")
            t = tp.get(d["operator"])
            row["third_party_status"], row["third_party_err"] = t if t else ("", "")
            row["anyone_can_trigger"] = (t and t[0] == "0x1")
            out_rows.append(row)
        else:
            tail["n_addr"] += d["n_addr"]
            tail["n_sweeps"] += d["n_sweeps"]
            tail["n_recreations"] += d["n_recreations"]
            tail["first_block"] = min(tail["first_block"], d["first_block"])
            tail["last_block"] = max(tail["last_block"], d["last_block"])
            tail["wei_out_2nd_plus"] += int(d["wei_out_2nd_plus"] or 0)
            eb = bal_by_op.get(d["operator"])
            if eb:
                for k, v in zip(["eth_wei", "usdt", "usdc", "weth", "dai"], eb):
                    tail[k] += int(v or 0)

    out_rows.sort(key=lambda r: -r["n_recreations"])
    out_rows.append({**tail, "token_in_wei_equiv": None, "token_out_wei_equiv": None,
                      "eth_balance_now": tail["eth_wei"], "usdt_now": tail["usdt"], "usdc_now": tail["usdc"],
                      "weth_now": tail["weth"], "dai_now": tail["dai"],
                      "second_creation_status": "", "second_creation_err": "",
                      "third_party_status": "", "third_party_err": "", "anyone_can_trigger": ""})

    all_cols = ["operator", "n_addr", "n_sweeps", "n_recreations", "first_block", "last_block",
                "wei_out_2nd_plus", "token_in_wei_equiv", "token_out_wei_equiv", "eth_balance_now",
                "usdt_now", "usdc_now", "weth_now", "dai_now", "second_creation_status", "second_creation_err",
                "third_party_status", "third_party_err", "anyone_can_trigger"]
    with open(os.path.join(HERE, "recreation.tsv"), "w") as f:
        f.write("\t".join(all_cols) + "\n")
        for row in out_rows:
            f.write("\t".join(str(row.get(c, "")) for c in all_cols) + "\n")
    print(f"wrote recreation.tsv, {len(out_rows)} rows (balances {'present' if have_bal else 'MISSING'})")


if __name__ == "__main__":
    main()
