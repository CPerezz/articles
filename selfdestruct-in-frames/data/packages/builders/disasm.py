"""Fetch the runtime code of the three builder payout contracts at block 26,649,505 and disassemble it.
Run: python3 disasm.py > disasm.txt"""
import json, urllib.request

RPC = "http://reth.dappnode:8545"
BLOCK = 26649505
ADDRS = ["0xfeeeeee44046c3f61a8cc081e0918ef0de0a7ffc", "0xfeeeeee0e9c10f0484111144ba82788e0b550d91",
         "0xfeeeeeeaea9b3ce71ce8a252aaa11d2dc439cc69"]
OPS = {0x00: "STOP", 0x01: "ADD", 0x02: "MUL", 0x03: "SUB", 0x04: "DIV", 0x10: "LT", 0x11: "GT", 0x14: "EQ",
       0x15: "ISZERO", 0x16: "AND", 0x17: "OR", 0x18: "XOR", 0x19: "NOT", 0x1b: "SHL", 0x1c: "SHR", 0x33: "CALLER",
       0x34: "CALLVALUE", 0x35: "CALLDATALOAD", 0x36: "CALLDATASIZE", 0x42: "TIMESTAMP", 0x47: "SELFBALANCE",
       0x50: "POP", 0x51: "MLOAD", 0x52: "MSTORE", 0x56: "JUMP", 0x57: "JUMPI", 0x5a: "GAS", 0x5b: "JUMPDEST",
       0x5f: "PUSH0", 0xf1: "CALL", 0xf3: "RETURN", 0xfd: "REVERT", 0xff: "SELFDESTRUCT", 0x31: "BALANCE",
       0x30: "ADDRESS", 0x3d: "RETURNDATASIZE", 0x46: "CHAINID", 0x41: "COINBASE"}
OPS.update({0x60 + i: f"PUSH{i + 1}" for i in range(32)})
OPS.update({0x80 + i: f"DUP{i + 1}" for i in range(16)})
OPS.update({0x90 + i: f"SWAP{i + 1}" for i in range(16)})


def rpc(method, params):
    req = urllib.request.Request(RPC, json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
                                 {"content-type": "application/json"})
    return json.load(urllib.request.urlopen(req))["result"]


def disasm(code):
    i, out = 0, []
    while i < len(code):
        op = code[i]
        name = OPS.get(op, f"UNKNOWN_0x{op:02x}")
        if 0x60 <= op <= 0x7f:
            n = op - 0x5f
            out.append(f"{i:04x}  {name} 0x{code[i + 1:i + 1 + n].hex()}")
            i += 1 + n
        else:
            out.append(f"{i:04x}  {name}")
            i += 1
    return out


if __name__ == "__main__":
    print(f"# eth_getCode at block {BLOCK} from {RPC}")
    for a in ADDRS:
        h = rpc("eth_getCode", [a, hex(BLOCK)])
        print(f"\n## {a}  ({(len(h) - 2) // 2} bytes)\n{h}")
        print("\n".join(disasm(bytes.fromhex(h[2:]))))
