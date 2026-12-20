"""Q5 (d), second half: for the operators with over 100 re-creations, replay one real second-or-later sweep
transaction with its address pre-set to nonce 1 and residue code (today's rule leaves no residue, so this is
what rules B/D would have left after the *first* sweep): does the real transaction's own CREATE2 collide (EIP-684:
an address with nonce != 0 or non-empty code refuses a new contract), and if so does the whole call fail, or does
the entry contract carry on with a different effect?

Residue code = the chosen transaction's own creation result_code (same operator, same init-code cluster, so the
runtime code this transaction would itself produce if let through) — fetched once per operator via a single
Xatu query for that one (block, tx, address). Replayed with eth_simulateV1 at the transaction's own parent block
(the pitfall every replay in this project shares: an earlier transaction of the same block may have written state
this misses; noted in the output, not hidden), validation off, against the same from/to/data/value as the real
transaction (eth_getTransactionByHash).
Usage: uv run --with duckdb --with eth_abi python3 second_creation.py"""
import json
import os
import sys
import urllib.request

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "clusters"))
from sdlib import Q  # noqa: E402

NODE = "http://reth.dappnode:8545"


def rpc(method, params, timeout=60):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(NODE, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        j = json.loads(r.read())
    if "error" in j:
        raise RuntimeError(j["error"])
    return j["result"]


def pick_cases(con, min_recreations=100):
    """One (addr, destroy_block, destroy_tx) per qualifying operator: the address with the most re-creations,
    at its 2nd sweep (rn=2, the first point a residue/nonce-1 collision could occur)."""
    return con.execute(f"""
        WITH ops AS (
          SELECT operator FROM '{os.path.join(HERE, "addresses.parquet")}'
          WHERE n_creations > 1 GROUP BY operator HAVING sum(n_creations-1) > {min_recreations}
        ),
        best_addr AS (
          SELECT a.operator operator, a.addr addr,
            row_number() OVER (PARTITION BY a.operator ORDER BY a.n_creations DESC) rn
          FROM '{os.path.join(HERE, "addresses.parquet")}' a JOIN ops ON ops.operator = a.operator
          WHERE a.n_creations > 1
        )
        SELECT ba.operator operator, s.addr, s.b, s.tx
        FROM (SELECT addr, operator FROM best_addr WHERE rn = 1) ba
        JOIN (SELECT addr, b, tx, rn FROM '{os.path.join(HERE, "sweeps.parquet")}') s
          ON s.addr = ba.addr AND s.rn = 2
    """).fetchall()


def pick_cases_first(con, min_recreations=100):
    """Same operators, but each address's *first* sweep (rn=1): the transaction a third party might race."""
    return con.execute(f"""
        WITH ops AS (
          SELECT operator FROM '{os.path.join(HERE, "addresses.parquet")}'
          WHERE n_creations > 1 GROUP BY operator HAVING sum(n_creations-1) > {min_recreations}
        ),
        best_addr AS (
          SELECT a.operator operator, a.addr addr,
            row_number() OVER (PARTITION BY a.operator ORDER BY a.n_creations DESC) rn
          FROM '{os.path.join(HERE, "addresses.parquet")}' a JOIN ops ON ops.operator = a.operator
          WHERE a.n_creations > 1
        )
        SELECT ba.operator operator, s.addr, s.b, s.tx
        FROM (SELECT addr, operator FROM best_addr WHERE rn = 1) ba
        JOIN (SELECT addr, b, tx, rn FROM '{os.path.join(HERE, "sweeps.parquet")}') s
          ON s.addr = ba.addr AND s.rn = 1
    """).fetchall()


def fetch_code(block, tx, addr):
    sql = f"""
    SELECT any(result_code) FROM canonical_execution_traces
    WHERE meta_network_name='mainnet' AND block_number={block} AND transaction_hash='{tx}'
      AND action_type='create' AND result_address='{addr}'
    """
    d = Q(sql, timeout=60)
    code = d["rows"][0][0] if d["rows"] else None
    # these constructors often SELFDESTRUCT before ever RETURNing runtime code: no deployed code, residue is
    # empty (matches residue.tsv's code_empty for the same cluster)
    return code if code and code not in ("\\N", r"\N") and code.startswith("0x") else "0x"


def simulate(addr, code, block, tx):
    t = rpc("eth_getTransactionByHash", [tx])
    parent = hex(block - 1)
    call = {"from": t["from"], "to": t.get("to"), "data": t.get("input", "0x"), "value": t.get("value", "0x0")}
    body = {
        "blockStateCalls": [{
            "stateOverrides": {addr: {"nonce": "0x1", "code": code}},
            "calls": [call],
        }],
        "validation": False,
    }
    res = rpc("eth_simulateV1", [body, parent])
    c = res[0]["calls"][0]
    return c


def main():
    con = duckdb.connect()
    cases = pick_cases(con)
    print(f"{len(cases)} operator cases", flush=True)
    rows = []
    for operator, addr, block, tx in cases:
        try:
            code = fetch_code(block, tx, addr)
            sim = simulate(addr, code, block, tx)
            status = sim.get("status")
            err = sim.get("error", {}).get("message", "") if isinstance(sim.get("error"), dict) else ""
            logs_n = len(sim.get("logs", []))
            rows.append((operator, addr, block, tx, len(code) // 2 - 1 if code != "0x" else 0,
                         status, err, logs_n))
            print(operator, addr, block, status, err, logs_n, flush=True)
        except Exception as e:
            rows.append((operator, addr, block, tx, -1, None, str(e)[:200], 0))
            print(operator, addr, block, "ERROR", str(e)[:200], flush=True)
    with open(os.path.join(HERE, "second-creation.tsv"), "w") as f:
        f.write("operator\taddr\tblock\ttx\tresidue_code_len\tsim_status\tsim_error\tsim_logs\n")
        for r in rows:
            f.write("\t".join(str(x) for x in r) + "\n")
    print(f"wrote second-creation.tsv, {len(rows)} rows")


if __name__ == "__main__":
    main()
