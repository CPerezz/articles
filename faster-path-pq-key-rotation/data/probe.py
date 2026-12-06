#!/usr/bin/env python3
"""After dupcensus.py: what the unconfirmed creations are, and the implementations behind the most copied proxies."""
import json, urllib.request, duckdb
RPC = "http://reth.dappnode:8545"
def rpc(m, p):
    req = urllib.request.Request(RPC, json.dumps({"jsonrpc": "2.0", "id": 1, "method": m, "params": p}).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)["result"]
con = duckdb.connect("/work/dup.duckdb", read_only=True)
con.execute("SET memory_limit='2GB'; SET threads=2")
out = {}
rows = con.execute("""SELECT w.block, hex(w.address), w.size FROM win w ANTI JOIN conf c ON c.block = w.block AND c.address = w.address
                      USING SAMPLE reservoir(150 ROWS) REPEATABLE (7)""").fetchall()
empty_at_block = empty_now = same_size = 0
for block, addr, size in rows:
    a = "0x" + addr.lower()
    c1 = rpc("eth_getCode", [a, hex(block)]); c2 = rpc("eth_getCode", [a, hex(26438999)])
    empty_at_block += c1 == "0x"; empty_now += c2 == "0x"; same_size += (len(c1) - 2) // 2 == size
out["unconfirmed_sample"] = {"sampled": len(rows), "no_code_at_end_of_its_block": empty_at_block, "no_code_at_pin": empty_now,
                             "code_of_the_listed_size_at_its_block": same_size}
res = json.load(open("/work/results.json"))
tops = []
for key in ("by_count", "by_bytes"):
    for t in res["top_duplicated_codes"][key][:8]:
        code = rpc("eth_getCode", [t["example"], hex(26438999)])
        impl = "0x" + code[22:62] if t["kind"].startswith("ERC-1167") else ""
        tops.append({"list": key, "size": t["size"], "duplicates": t["duplicates"], "example": t["example"], "implementation": impl,
                     "impl_code_size": (len(rpc("eth_getCode", [impl, hex(26438999)])) - 2) // 2 if impl else None})
out["tops"] = tops
# who deploys the three biggest proxy families: factories by count
fam = []
for t in res["top_duplicated_codes"]["by_count"][:3]:
    h = t["code_hash"][2:]
    fam.append({"code_hash": t["code_hash"], "distinct_blocks": con.execute("SELECT count(DISTINCT block) FROM winc WHERE runtime_hash = unhex(?)", [h]).fetchone()[0]})
out["families"] = fam
out["window_first_seen_codes_by_size"] = con.execute("""SELECT count(*), sum((size<=100)::INT), sum((size>100 AND size<=1000)::INT), sum((size>1000)::INT)
    FROM (SELECT runtime_hash, any_value(size) size, bool_or(old) old FROM bhd GROUP BY 1) WHERE NOT old""").fetchone()
out["dups_by_first"] = con.execute("SELECT sum(CASE WHEN old THEN n_dup ELSE 0 END)::BIGINT, sum(CASE WHEN NOT old THEN n_dup ELSE 0 END)::BIGINT FROM bhd").fetchone()
print(json.dumps(out, indent=1))
