#!/usr/bin/env python3
"""Q1 completeness check, reduced scope: node debug_traceBlockByNumber (callTracer) on 2,000 random blocks of the
window, every block of one random day, and the stretches where Xatu's canonical_execution_transaction table has
no row at all inside the window (a block with real transactions and none there is a hole: see
wiki/xatu-public-tables-holes.md and probes below). Compares the node's multiset (tx, contract, beneficiary,
value) of SELFDESTRUCTs against base/exec.parquet's rows for the same blocks. Writes base/holes.json (raw diffs,
resumable) and feeds base/holes.md.

    uv run --with duckdb python3 complete.py
"""
import concurrent.futures as cf
import json
import os
import random
import subprocess
import urllib.request

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = os.environ.get("ETH_RPC_URL", "http://reth.dappnode:8545")
FIRST, LAST = 24031780, 26649505
OUT = os.path.join(HERE, "holes.json")
N_RANDOM = 2000
random.seed(20261218)


def rpc(method, params, timeout=30):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(NODE, data=body, headers={"Content-Type": "application/json"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                j = json.loads(r.read())
            if "error" in j:
                raise RuntimeError(j["error"])
            return j["result"]
        except Exception:
            if attempt == 3:
                raise
            import time
            time.sleep(1 + 2 * attempt)


def node_selfdestructs(block):
    """[(tx_hash, contract, beneficiary, wei), ...] for one block, from callTracer."""
    res = rpc("debug_traceBlockByNumber", [hex(block), {"tracer": "callTracer"}], timeout=60)
    out = []

    def walk(txh, c):
        if c.get("type") == "SELFDESTRUCT":
            out.append((txh, c["from"].lower(), c.get("to", "0x0000000000000000000000000000000000000000").lower(),
                        int(c.get("value", "0x0"), 16)))
        for ch in c.get("calls", []) or []:
            walk(txh, ch)

    for r in res:
        walk(r.get("txHash"), r.get("result", {}))
    return out


def main():
    con = duckdb.connect()
    con.execute("SET memory_limit='4GB'")
    con.execute(f"CREATE VIEW e AS SELECT * FROM read_parquet('{HERE}/exec.parquet')")

    done = {}
    if os.path.exists(OUT):
        done = json.load(open(OUT))

    # 1. 2,000 random blocks
    random_blocks = random.sample(range(FIRST, LAST + 1), N_RANDOM)

    # 2. every block of one random day. exec.parquet keeps only 'month', not a day: fetch the day's block
    # bounds directly via panda, once (cached in raw/random_day_range.json).
    day_range_path = os.path.join(HERE, "raw", "random_day_range.json")
    if os.path.exists(day_range_path):
        day_lo, day_hi = json.load(open(day_range_path))
    else:
        day_block = random.randint(FIRST, LAST)
        sql = f"""SELECT min(block_number), max(block_number) FROM canonical_execution_block
                  WHERE meta_network_name='mainnet' AND block_number BETWEEN {FIRST} AND {LAST}
                  AND toDate(block_date_time) = (SELECT toDate(block_date_time) FROM canonical_execution_block
                      WHERE meta_network_name='mainnet' AND block_number={day_block} LIMIT 1)"""
        r = subprocess.run(["panda", "clickhouse", "query-raw", "clickhouse-raw", sql], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout)[-1000:])
        out_text = "\n".join(l for l in r.stdout.splitlines() if not l.startswith("Update available"))
        d = json.loads(out_text)
        day_lo, day_hi = int(d["rows"][0][0]), int(d["rows"][0][1])
        json.dump([day_lo, day_hi], open(day_range_path, "w"))
    day_blocks = list(range(day_lo, day_hi + 1))

    # 3. candidate hole blocks (zero rows in the transaction table), from the pre-fetched list
    hole_blocks = []
    cand_path = os.path.join(HERE, "raw", "holes_candidates.tsv")
    if os.path.exists(cand_path):
        with open(cand_path) as f:
            next(f)
            hole_blocks = [int(x.strip()) for x in f if x.strip()]

    all_blocks = sorted(set(random_blocks) | set(day_blocks) | set(hole_blocks))
    todo = [b for b in all_blocks if str(b) not in done]
    print(f"{len(all_blocks)} blocks to check ({len(random_blocks)} random, {len(day_blocks)} one day "
          f"{day_lo}-{day_hi}, {len(hole_blocks)} hole candidates); {len(todo)} not yet done")

    # Pull every exec.parquet row for the needed blocks once (avoids sharing one DuckDB connection across threads).
    xatu_by_block = {}
    if todo:
        blocks_sql = ",".join(str(b) for b in todo)
        for blk, tx, c, ben, w in con.execute(
            f"SELECT block_number, tx_hash, contract, beneficiary, wei FROM e WHERE block_number IN ({blocks_sql})"
        ).fetchall():
            xatu_by_block.setdefault(blk, []).append((tx, c, ben, int(w)))

    def check(b):
        node_set = node_selfdestructs(b)
        node_ms = sorted(node_set)
        xatu_ms = sorted(xatu_by_block.get(b, []))
        return b, node_ms == xatu_ms, len(node_ms), len(xatu_ms)

    with cf.ThreadPoolExecutor(4) as ex:
        for i, (b, ok, n_node, n_xatu) in enumerate(ex.map(check, todo)):
            done[str(b)] = {"ok": ok, "n_node": n_node, "n_xatu": n_xatu}
            if i % 200 == 0:
                json.dump(done, open(OUT + ".tmp", "w"))
                os.rename(OUT + ".tmp", OUT)
                print(f"{i}/{len(todo)}", flush=True)

    json.dump(done, open(OUT + ".tmp", "w"))
    os.rename(OUT + ".tmp", OUT)

    diffs = [int(b) for b, r in done.items() if not r["ok"]]
    print(f"done. {len(done)} blocks checked, {len(diffs)} differences: {diffs[:20]}")


if __name__ == "__main__":
    main()
