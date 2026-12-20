#!/usr/bin/env python3
"""Fetches one raw init-code sample per distinct `ih` (cityHash64 of the full init code, from extract.py's s_*.tsv)
among created-in-tx executions, then writes raw/ih_codeid.tsv: ih -> code_id (codeid.init_code_id).

Representatives are grouped by the chunk they were first seen in and fetched with one scoped panda query per
chunk (block range from extract.rng), 2 queries in flight at most, so this never re-reads init code for creations
that share a program (144,920 distinct ih out of 557,742 creations, measured 2026-12-18). Resumable: each chunk's
result is cached in raw/initsample/<g>.json (a busy chunk's IN-list over its creates can take minutes).

    python3 init_sample.py
"""
import concurrent.futures as cf
import csv
import glob
import json
import os
import re
import subprocess

import extract
from codeid import init_code_id

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "raw")
CACHE = os.path.join(RAW, "initsample")
OUT = os.path.join(RAW, "ih_codeid.tsv")


def chunk_of(name):
    return int(re.match(r"s_(\d+)\.tsv", name).group(1))


def representatives():
    """{ih: (chunk, tx, contract)}, first occurrence only, chunks visited in order."""
    reps = {}
    for f in sorted(glob.glob(os.path.join(RAW, "s_*.tsv")), key=lambda p: chunk_of(os.path.basename(p))):
        g = chunk_of(os.path.basename(f))
        with open(f, newline="") as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                if row["created"] == "1" and row["ih"] not in reps:
                    reps[row["ih"]] = (g, row["tx"], row["contract"])
    return reps


BATCH = 1500  # tx hashes per query, well under ClickHouse's max_query_size


def fetch_batch(a, b, tx_batch, needed):
    txs = "','".join(tx_batch)
    sql = f"""SELECT transaction_hash, result_address, ifNull(action_init,'') code FROM canonical_execution_traces
WHERE meta_network_name='mainnet' AND block_number BETWEEN {a} AND {b} AND action_type='create'
AND transaction_hash IN ('{txs}')"""
    for attempt in range(3):
        r = subprocess.run(["panda", "clickhouse", "query-raw", "clickhouse-raw", sql], capture_output=True, text=True, timeout=400)
        if r.returncode == 0 and not r.stdout.lstrip().startswith('{"error"'):
            break
    else:
        raise RuntimeError((r.stderr or r.stdout)[-1500:])
    d = json.loads(r.stdout)
    cols = d["columns"]
    out = {}
    for row in d["rows"]:
        rec = dict(zip(cols, row))
        c = needed.get(rec["transaction_hash"], {}).get(rec["result_address"])
        if c:
            out[c] = rec["code"]
    return out


def fetch_chunk(g, needed):
    """needed: {tx: {contract: ih}} for this chunk. Returns {ih: init_hex}. Cached per chunk."""
    cache_f = os.path.join(CACHE, f"{g}.json")
    if os.path.exists(cache_f):
        return json.load(open(cache_f))
    a, b = extract.rng(g)
    tx_list = list(needed)
    out = {}
    for i in range(0, len(tx_list), BATCH):
        out.update(fetch_batch(a, b, tx_list[i:i + BATCH], needed))
    os.makedirs(CACHE, exist_ok=True)
    json.dump(out, open(cache_f + ".tmp", "w"))
    os.rename(cache_f + ".tmp", cache_f)
    return out


def main():
    if os.path.exists(OUT):
        print("already done:", OUT)
        return
    reps = representatives()
    print(f"{len(reps)} distinct init codes to fetch")
    by_chunk = {}
    for ih, (g, tx, contract) in reps.items():
        by_chunk.setdefault(g, {}).setdefault(tx, {})[contract] = ih

    results = {}
    with cf.ThreadPoolExecutor(1) as ex:
        futs = {ex.submit(fetch_chunk, g, needed): g for g, needed in by_chunk.items()}
        for fut in cf.as_completed(futs):
            g = futs[fut]
            got = fut.result()
            results.update(got)
            print(f"chunk {g}: {len(got)}/{len(by_chunk[g])} fetched", flush=True)

    missing = [ih for ih in reps if ih not in results]
    if missing:
        print(f"WARNING: {len(missing)} ih values not found (e.g. {missing[:5]})")

    with open(OUT + ".tmp", "w", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["ih", "code_id"])
        for ih, code in results.items():
            w.writerow([ih, init_code_id(code) if code else init_code_id("0x")])
    os.rename(OUT + ".tmp", OUT)
    print("wrote", OUT, len(results), "rows")


if __name__ == "__main__":
    main()
