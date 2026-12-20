"""Helpers shared by the cluster scripts: panda queries, node calls, merging the quarter parts."""
import collections
import json
import os
import subprocess
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = os.environ.get("ETH_RPC_URL", "http://reth.dappnode:8545")
FIRST, LAST = 24031780, 26649505
W = f"meta_network_name='mainnet' AND block_number BETWEEN {FIRST} AND {LAST}"
QUARTERS = [(24031780, 24680000), (24680001, 25340000), (25340001, 26000000), (26000001, 26649505)]
EMPTY_HASH = "0xc5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"  # keccak256 of no bytes


def Q(sql, timeout=600):
    """One panda query; returns {'columns': [...], 'rows': [[...]]} with values as strings."""
    r = subprocess.run(["panda", "clickhouse", "query-raw", "clickhouse-raw", sql],
                       capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout)[-2000:])
    return json.loads(r.stdout)


def rows_of(d):
    cols = d["columns"]
    return [dict(zip(cols, r)) for r in d["rows"]]


def rpc(method, params, timeout=30):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(NODE, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        j = json.loads(r.read())
    if "error" in j:
        raise RuntimeError(j["error"])
    return j["result"]


def parse_arr(s):
    """ClickHouse's text form of an array of strings, "['a','b']", as a list."""
    if isinstance(s, list):
        return s
    s = s.strip()[1:-1]
    return [x.strip("'") for x in s.split(",")] if s else []


def merge(parts, key):
    """Sums the per-quarter cluster rows of `parts` by the columns in `key`."""
    agg = {}
    for d in parts:
        for r in rows_of(d):
            k = tuple(r[c] for c in key)
            a = agg.get(k)
            if a is None:
                a = agg[k] = {c: r[c] for c in key}
                a.update(n_sd=0, n_tx=0, senders=set(), n_contracts=0, benefs=set(), wei=0, n_val=0,
                         ex_tx=r["ex_tx"], mindepth=99, maxdepth=0, b_first=10 ** 9, b_last=0, max_code=0)
            a["n_sd"] += int(r["n_sd"])
            a["n_tx"] += int(r["n_tx"])
            a["senders"].update(parse_arr(r["senders"]))
            a["n_contracts"] += int(r["n_contracts"])
            a["benefs"].update(parse_arr(r["benefs"]))
            a["wei"] += int(r["wei"])
            a["n_val"] += int(r["n_val"])
            a["mindepth"] = min(a["mindepth"], int(r["mindepth"]))
            a["maxdepth"] = max(a["maxdepth"], int(r["maxdepth"]))
            a["b_first"] = min(a["b_first"], int(r["b_first"]))
            a["b_last"] = max(a["b_last"], int(r["b_last"]))
            if "max_code" in r:
                a["max_code"] = max(a["max_code"], int(r["max_code"]))
    return agg


def load_clusters():
    """(ephemeral clusters keyed by fam/entry/factory/init code hash, pre-existing ones keyed by fam/sd/entry)."""
    import glob
    eph = merge(json.load(open(os.path.join(HERE, "eph_parts.json")))["parts"], ["fam", "entry", "factory", "ich"])
    ex = merge([json.load(open(f)) for f in sorted(glob.glob(os.path.join(HERE, "fam15_*.json")))],
               ["fam", "sd", "entry"])
    return eph, ex
