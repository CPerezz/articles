"""Balances waiting now (block 26,649,505) at every address deleted by create-and-destroy since Cancun: ETH
(Multicall3 getEthBalance) and 4 tokens (USDT, USDC, WETH, DAI). One Multicall3 aggregate3 eth_call per batch
of addresses (node gas cap 60,000,000; a batch of 400 addresses x 5 sub-calls stays well under it), at most 4
batches in flight. Writes reuse/balances.parquet (addr, eth_wei, usdt, usdc, weth, dai).
Usage: uv run --with eth_abi --with duckdb python3 balances.py"""
import concurrent.futures as cf
import json
import os
import sys
import time
import urllib.request

from eth_abi import decode, encode

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = "http://reth.dappnode:8545"
PIN = hex(26649505)
MULTICALL3 = "0xcA11bde05977b3631167028862bE2a173976CA11"
TOKENS = {
    "usdt": "0xdAC17F958D2ee523a2206206994597C13D831ec7",
    "usdc": "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
    "weth": "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2",
    "dai": "0x6B175474E89094C44Da98b954EedeAC495271d0F",
}
SYMS = ["eth"] + list(TOKENS)
AGGREGATE3_SEL = bytes.fromhex("82ad56cb")
GET_ETH_BAL_SEL = bytes.fromhex("4d2301cc")
BALANCE_OF_SEL = bytes.fromhex("70a08231")
BATCH = 400


def rpc(method, params, timeout=60):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(NODE, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        j = json.loads(r.read())
    if "error" in j:
        raise RuntimeError(j["error"])
    return j["result"]


def calls_for(addr):
    a = bytes.fromhex(addr[2:].rjust(40, "0"))
    out = [(MULTICALL3, True, GET_ETH_BAL_SEL + encode(["address"], [addr]))]
    for sym, tok in TOKENS.items():
        out.append((tok, True, BALANCE_OF_SEL + encode(["address"], [addr])))
    return out


def fetch_batch(addrs):
    calls = []
    for a in addrs:
        calls.extend(calls_for(a))
    data = AGGREGATE3_SEL + encode(["(address,bool,bytes)[]"], [calls])
    res = rpc("eth_call", [{"to": MULTICALL3, "data": "0x" + data.hex()}, PIN])
    raw = bytes.fromhex(res[2:])
    results = decode(["(bool,bytes)[]"], raw)[0]
    out = []
    n = len(SYMS)
    for i, addr in enumerate(addrs):
        row = [addr]
        for j in range(n):
            ok, rd = results[i * n + j]
            row.append(int.from_bytes(rd, "big") if ok and rd else 0)
        out.append(row)
    return out


def fetch_batch_retry(addrs, attempts=8):
    for i in range(attempts):
        try:
            return fetch_batch(addrs)
        except Exception as e:
            if i == attempts - 1:
                raise
            print(f"retry batch of {len(addrs)}: {str(e)[:150]}", flush=True)
            time.sleep(min(5 * (i + 1), 30))


def main(addrs, out_path):
    import duckdb
    done = set()
    partial_rows = []
    if os.path.exists(out_path):
        con0 = duckdb.connect()
        done = {r[0] for r in con0.execute(f"SELECT addr FROM '{out_path}'").fetchall()}
        partial_rows = con0.execute(f"SELECT * FROM '{out_path}'").fetchall()
        print(f"resuming: {len(done)} addresses already read", flush=True)
    addrs = [a for a in addrs if a not in done]
    batches = [addrs[i:i + BATCH] for i in range(0, len(addrs), BATCH)]
    rows = list(partial_rows)

    def flush():
        con = duckdb.connect()
        con.execute("CREATE TABLE balances (addr VARCHAR, eth_wei HUGEINT, usdt HUGEINT, usdc HUGEINT, "
                    "weth HUGEINT, dai HUGEINT)")
        con.executemany("INSERT INTO balances VALUES (?,?,?,?,?,?)", rows)
        con.execute(f"COPY balances TO '{out_path}.tmp' (FORMAT PARQUET)")
        os.replace(out_path + ".tmp", out_path)

    with cf.ThreadPoolExecutor(4) as ex:
        for i, r in enumerate(ex.map(fetch_batch_retry, batches)):
            rows.extend(r)
            if i % 20 == 0:
                print(f"{i}/{len(batches)} batches, {len(rows)} addrs", flush=True)
            if i % 200 == 0 and i > 0:
                flush()
    flush()
    print("wrote", out_path, len(rows))


if __name__ == "__main__":
    import duckdb
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "addresses.parquet")
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "balances.parquet")
    con = duckdb.connect()
    addrs = [r[0] for r in con.execute(f"SELECT DISTINCT addr FROM '{src}'").fetchall()]
    print(f"{len(addrs)} addresses to read", flush=True)
    main(addrs, out)
