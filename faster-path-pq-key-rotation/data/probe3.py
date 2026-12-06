#!/usr/bin/env python3
"""After dupcensus.py: are the 45-byte duplicates ERC-1167 minimal proxies? Reads the 400 most copied 45-byte codes."""
import json, urllib.request, duckdb
RPC = "http://reth.dappnode:8545"
def rpc(m, p):
    req = urllib.request.Request(RPC, json.dumps({"jsonrpc": "2.0", "id": 1, "method": m, "params": p}).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)["result"]
con = duckdb.connect("/work/dup.duckdb", read_only=True)
con.execute("SET memory_limit='2GB'; SET threads=2")
total = con.execute("SELECT sum(n_dup) FROM bhd WHERE size = 45").fetchone()[0]
rows = con.execute("SELECT hex(runtime_hash), sum(n_dup)::BIGINT d FROM bhd WHERE size = 45 GROUP BY 1 ORDER BY d DESC LIMIT 400").fetchall()
covered = match = 0
impls = {}
for h, d in rows:
    addr = con.execute("SELECT hex(address) FROM winc WHERE runtime_hash = unhex(?) LIMIT 1", [h]).fetchone()[0]
    code = rpc("eth_getCode", ["0x" + addr.lower(), hex(26438999)])[2:].lower()
    if code == "":  # destroyed since: read it at a block where it was alive
        blk = con.execute("SELECT max(block) FROM winc WHERE runtime_hash = unhex(?)", [h]).fetchone()[0]
        addr = con.execute("SELECT hex(address) FROM winc WHERE runtime_hash = unhex(?) AND block = ? LIMIT 1", [h, blk]).fetchone()[0]
        code = rpc("eth_getCode", ["0x" + addr.lower(), hex(blk)])[2:].lower()
    covered += d
    if len(code) == 90 and code.startswith("363d3d373d3d3d363d73") and code.endswith("5af43d82803e903d91602b57fd5bf3"):
        match += d
        impls["0x" + code[20:60]] = impls.get("0x" + code[20:60], 0) + d
print(json.dumps({"duplicates_of_45_bytes": int(total), "codes_read": len(rows), "duplicates_covered": int(covered),
                  "covered_that_are_erc1167": int(match), "distinct_implementations_among_them": len(impls),
                  "top_implementations": sorted(impls.items(), key=lambda kv: -kv[1])[:6]}, indent=1))
