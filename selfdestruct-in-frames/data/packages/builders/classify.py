"""Classify the top-2000-by-ETH beneficiaries of the three builder payout contracts: EOA / contract that
accepts a plain value transfer / contract that rejects / contract that needs more than 2,300 gas.
RPC: at most 4 requests in flight (ThreadPoolExecutor(4)), block 26,649,505, state overrides only (no writes).
Run: python3 classify.py > recipients.tsv"""
import csv
import json
import urllib.request
from concurrent.futures import ThreadPoolExecutor

RPC = "http://reth.dappnode:8545"
BLOCK = hex(26649505)
FUNDED = "0x" + format(0x071CE1, "040x")  # scratch sender, balance overridden (20 bytes)
HELPER = "0x" + format(0x746E2C, "040x")  # scratch helper contract, code overridden (20 bytes)
BIG_BALANCE = hex(10_000 * 10**18)
# Forwards callvalue to the calldata-encoded address (abi-encoded, low 20 bytes) with exactly 2,300 gas;
# reverts iff that CALL fails. Disassembly (verified against disasm.py):
#   PUSH1 0 x4 (retSize,retOffset,argsSize,argsOffset) CALLVALUE PUSH0 CALLDATALOAD
#   PUSH20 <mask> AND PUSH2 0x08fc CALL ISZERO PUSH1 0x2a JUMPI STOP
#   JUMPDEST(0x2a) PUSH0 PUSH0 REVERT
HELPER_CODE = "0x6000600060006000345f3573" + "ff" * 20 + "166108fcf115602a57005b5f5ffd"


def rpc(method, params):
    req = urllib.request.Request(
        RPC, json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
        {"content-type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def classify_one(addr, median_wei):
    out = {"benef": addr}
    code = rpc("eth_getCode", [addr, BLOCK])["result"]
    if code == "0x":
        out["kind"] = "EOA"
        out["delegate"] = ""
    elif code.lower().startswith("0xef0100"):
        out["kind"] = "7702"
        out["delegate"] = "0x" + code[8:48]
    else:
        out["kind"] = "contract"
        out["delegate"] = ""

    value = hex(median_wei)
    overrides_full = {FUNDED: {"balance": BIG_BALANCE}}
    full = rpc("eth_call", [{"from": FUNDED, "to": addr, "value": value, "gas": hex(5_000_000)}, BLOCK, overrides_full])
    out["full_gas_ok"] = "error" not in full

    overrides_2300 = {FUNDED: {"balance": BIG_BALANCE}, HELPER: {"code": HELPER_CODE}}
    data = "0x" + "00" * 12 + addr[2:].lower()
    r2300 = rpc(
        "eth_call",
        [{"from": FUNDED, "to": HELPER, "value": value, "data": data, "gas": hex(200_000)}, BLOCK, overrides_2300],
    )
    out["gas2300_ok"] = "error" not in r2300
    if out["kind"] == "EOA":
        cls = "EOA"
    elif out["full_gas_ok"] and out["gas2300_ok"]:
        cls = "contract, accepts"
    elif out["full_gas_ok"] and not out["gas2300_ok"]:
        cls = "contract, needs >2300 gas"
    else:
        cls = "contract, rejects"
    out["class"] = cls
    return out


def main():
    medians = {}
    with open("median.tsv") as f:
        for line in f:
            a, m = line.rstrip("\n").split("\t")
            medians[a] = int(m)

    addrs = list(medians)
    rows = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        for row in ex.map(lambda a: classify_one(a, medians[a]), addrs):
            rows.append(row)

    w = csv.DictWriter(
        __import__("sys").stdout, delimiter="\t",
        fieldnames=["benef", "kind", "delegate", "full_gas_ok", "gas2300_ok", "class"],
    )
    w.writeheader()
    for row in rows:
        w.writerow(row)


if __name__ == "__main__":
    main()
