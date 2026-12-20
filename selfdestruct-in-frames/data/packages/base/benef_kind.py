#!/usr/bin/env python3
"""Beneficiary kind at block 26,649,505 (the window's pin; a kind can change later, acceptable per the plan).

Scans raw/s_*.tsv for distinct beneficiaries, batches eth_getCode (50 per JSON-RPC batch, 4 batches in flight),
classifies, writes raw/benef_kind.tsv: benef -> kind. "self" (beneficiary is the executing contract itself) is
per-execution, not per-address, so it is applied later in build.py by comparing each row's own benef and contract
columns, not stored here.

    python3 benef_kind.py
"""
import concurrent.futures as cf
import csv
import glob
import json
import os
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "raw")
OUT = os.path.join(RAW, "benef_kind.tsv")
NODE = os.environ.get("ETH_RPC_URL", "http://reth.dappnode:8545")
PIN = 26649505
ZERO = "0x0000000000000000000000000000000000000000"


def kind_of(addr, code):
    if addr == ZERO:
        return "zero"
    n = int(addr, 16)
    if 1 <= n <= 0x11 or n == 0x100:
        return "precompile"
    if code in ("0x", "", None):
        return "no code"
    if code.lower().startswith("0xef0100"):
        return "eip-7702 delegation"
    return "contract"


def batch_getcode(addrs):
    body = [{"jsonrpc": "2.0", "id": i, "method": "eth_getCode", "params": [a, hex(PIN)]} for i, a in enumerate(addrs)]
    data = json.dumps(body).encode()
    for attempt in range(5):
        try:
            req = urllib.request.Request(NODE, data=data, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                res = json.loads(r.read())
            break
        except Exception:
            if attempt == 4:
                raise
            time.sleep(2 + 2 * attempt)
    out = {}
    for item in res:
        out[addrs[item["id"]]] = item.get("result", "0x")
    return out


def main():
    if os.path.exists(OUT):
        print("already done:", OUT)
        return
    benefs = set()
    for f in glob.glob(os.path.join(RAW, "s_*.tsv")):
        with open(f, newline="") as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                benefs.add(row["benef"])
    benefs.discard("")
    addrs = sorted(benefs)
    print(f"{len(addrs)} distinct beneficiaries")

    batches = [addrs[i:i + 50] for i in range(0, len(addrs), 50)]
    codes = {}
    with cf.ThreadPoolExecutor(4) as ex:
        for i, got in enumerate(ex.map(batch_getcode, batches)):
            codes.update(got)
            if i % 50 == 0:
                print(f"{i}/{len(batches)} batches", flush=True)

    with open(OUT + ".tmp", "w", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["benef", "kind"])
        for a in addrs:
            w.writerow([a, kind_of(a, codes.get(a))])
    os.rename(OUT + ".tmp", OUT)
    print("wrote", OUT, len(addrs), "rows")


if __name__ == "__main__":
    main()
