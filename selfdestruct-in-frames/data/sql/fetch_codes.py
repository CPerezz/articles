#!/usr/bin/env python3
"""Fetches the runtime code, at block 26,649,505, of every contract that ran SELFDESTRUCT in the window without
having been created in the same transaction (families 1 and 5 of joined.sql; XEN Torrent's proxies excluded).

    python3 fetch_codes.py            # reads fam15_*.json, writes existing_sd_code_at_26649505.json

Resumable: addresses already in the output file are skipped. Four requests in flight to the archive node.
"""
import concurrent.futures as cf
import glob
import json
import os
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = os.environ.get("ETH_RPC_URL", "http://reth.dappnode:8545")
PIN = 26649505
OUT = os.path.join(HERE, f"existing_sd_code_at_{PIN}.json")


def rpc(method, params, timeout=30):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(NODE, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        j = json.loads(r.read())
    if "error" in j:
        raise RuntimeError(j["error"])
    return j["result"]


def getcode(a):
    for i in range(4):
        try:
            return a, rpc("eth_getCode", [a, hex(PIN)])
        except Exception:
            time.sleep(1 + 2 * i)
    return a, None


def main():
    addrs = set()
    for f in glob.glob(os.path.join(HERE, "fam15_*.json")):
        d = json.load(open(f))
        cols = d["columns"]
        for r in d["rows"]:
            row = dict(zip(cols, r))
            if row["fam"] in ("1", "5") and row["sd"]:
                addrs.add(row["sd"])
    have = json.load(open(OUT)) if os.path.exists(OUT) else {}
    todo = sorted(a for a in addrs if have.get(a) is None)
    print(f"{len(addrs)} addresses, {len(todo)} to fetch", flush=True)
    t = time.time()
    with cf.ThreadPoolExecutor(4) as ex:
        for i, (a, c) in enumerate(ex.map(getcode, todo), 1):
            have[a] = c
            if i % 2000 == 0:
                json.dump(have, open(OUT, "w"))
                print(f"{i} in {time.time() - t:.0f}s", flush=True)
    json.dump(have, open(OUT, "w"))
    print(f"done: {sum(1 for v in have.values() if v is None)} failed, "
          f"{sum(1 for v in have.values() if v == '0x')} empty, {time.time() - t:.0f}s")


if __name__ == "__main__":
    main()
