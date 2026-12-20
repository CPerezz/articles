#!/usr/bin/env python3
"""Call tree for one transaction under one rule, with gas and a short disassembly at each caller's
resumption point -- evidence that rule A reverts only the SELFDESTRUCT's own frame (gas_left
unchanged, nothing charged) and that the caller's own code, not an exceptional halt, decides what
happens next. Layers extra instrumentation on `run.py`'s patched opcodes; only used for reporting,
so the heavier per-call bookkeeping here never runs during the bulk analysis.

Usage: python trace.py <tx_hash> <rule>   (rule: control | A | B)
"""
import sys

sys.path.insert(0, __import__("os").path.dirname(__file__))
import run  # noqa: E402

OPNAMES = {
    0x00: "STOP", 0x01: "ADD", 0x02: "MUL", 0x03: "SUB", 0x04: "DIV", 0x06: "MOD",
    0x0a: "EXP", 0x10: "LT", 0x11: "GT", 0x14: "EQ", 0x15: "ISZERO", 0x16: "AND", 0x17: "OR",
    0x18: "XOR", 0x19: "NOT", 0x1a: "BYTE", 0x1b: "SHL", 0x1c: "SHR",
    0x20: "SHA3", 0x30: "ADDRESS", 0x31: "BALANCE", 0x32: "ORIGIN", 0x33: "CALLER",
    0x34: "CALLVALUE", 0x35: "CALLDATALOAD", 0x36: "CALLDATASIZE", 0x37: "CALLDATACOPY",
    0x38: "CODESIZE", 0x39: "CODECOPY", 0x3a: "GASPRICE", 0x3b: "EXTCODESIZE", 0x3c: "EXTCODECOPY",
    0x3d: "RETURNDATASIZE", 0x3e: "RETURNDATACOPY", 0x3f: "EXTCODEHASH", 0x40: "BLOCKHASH",
    0x41: "COINBASE", 0x42: "TIMESTAMP", 0x43: "NUMBER", 0x45: "GASLIMIT", 0x46: "CHAINID",
    0x47: "SELFBALANCE", 0x48: "BASEFEE", 0x50: "POP", 0x51: "MLOAD", 0x52: "MSTORE",
    0x53: "MSTORE8", 0x54: "SLOAD", 0x55: "SSTORE", 0x56: "JUMP", 0x57: "JUMPI", 0x58: "PC",
    0x59: "MSIZE", 0x5a: "GAS", 0x5b: "JUMPDEST", 0x5f: "PUSH0",
    0xf0: "CREATE", 0xf1: "CALL", 0xf2: "CALLCODE", 0xf3: "RETURN", 0xf4: "DELEGATECALL",
    0xf5: "CREATE2", 0xfa: "STATICCALL", 0xfd: "REVERT", 0xfe: "INVALID", 0xff: "SELFDESTRUCT",
}
for i in range(1, 33):
    OPNAMES[0x5f + i] = f"PUSH{i}"
for i in range(1, 17):
    OPNAMES[0x7f + i] = f"DUP{i}"
    OPNAMES[0x8f + i] = f"SWAP{i}"
for i in range(5):
    OPNAMES[0xa0 + i] = f"LOG{i}"


def disasm(code, pc, n=10):
    """Up to `n` mnemonics starting at `pc` (PUSH1..32 shown with their operand)."""
    out, i = [], pc
    for _ in range(n):
        if i >= len(code):
            break
        op = code[i]
        if 0x60 <= op <= 0x7f:
            ln = op - 0x5f
            out.append(f"PUSH{ln} 0x{code[i + 1:i + 1 + ln].hex()}")
            i += 1 + ln
        else:
            out.append(OPNAMES.get(op, f"UNKNOWN(0x{op:02x})"))
            i += 1
    return out


def wrap_call_ops(name):
    """After each CALL-family/CREATE-family opcode returns, attach the caller's own gas_left, pc and
    next few opcodes to every frame it just entered (there is exactly one, except the depth-limit
    short-circuit in `generic_call`/`generic_create`, which enters none).
    """
    base = f"ethereum.forks.{name}"
    instr = sys.modules[base + ".vm.instructions"]
    sysm = sys.modules[base + ".vm.instructions.system"]
    for fname in ("call", "callcode", "delegatecall", "staticcall", "create", "create2"):
        orig = getattr(sysm, fname)
        op = getattr(instr.Ops, fname.upper())

        def wrapped(evm, orig=orig):
            start = len(run.R.frames)
            orig(evm)
            for f in run.R.frames[start:]:
                f["caller_gas_left"] = int(evm.gas_left)
                f["caller_pc_after"] = int(evm.pc)
                f["caller_next_ops"] = disasm(bytes(evm.code), int(evm.pc))

        instr.op_implementation[op] = wrapped


def trace(tx_hash, rule):
    tx_hash = tx_hash.lower()
    node = run.Node(tx_hash)
    tx, rcpt, raw, hdr, pre, diff = run.load(node, tx_hash)
    ts = int(hdr["timestamp"], 16)
    name = next(n for t, n in run.FORKS if ts >= t)
    F = run.fork(name)
    wrap_call_ops(name)
    alloc = run.alloc_from_prestate(pre)
    ctx = {"tx": tx, "hdr": hdr, "raw": raw}
    res = run.execute(F, node, ctx, alloc, rule)
    node.save()
    return res["frames"]


def render(frames):
    lines = []
    for f in frames:
        tag = ""
        if "sd_gas_at_entry" in f:
            same = f["sd_gas_at_entry"] == f.get("gas_left")
            tag = (f"  <-- SELFDESTRUCT ran here, gas_left at entry={f['sd_gas_at_entry']}, "
                  f"frame's final gas_left={f.get('gas_left')} ({'unchanged: charged nothing' if same else 'spent by opcodes before SELFDESTRUCT'})")
        lines.append(f"{'  ' * f['depth']}{f['kind'].upper()} depth={f['depth']} {f['from'][:10]}.. -> "
                     f"{f['to'][:10]}.. value={f['value']} gas_in={f.get('gas_in')} "
                     f"gas_left={f.get('gas_left')} error={f['error']}{tag}")
        if f.get("caller_next_ops"):
            lines.append(f"{'  ' * f['depth']}  caller resumes at pc={f['caller_pc_after']} "
                         f"gas_left={f['caller_gas_left']}: {' '.join(f['caller_next_ops'])}")
    return "\n".join(lines)


if __name__ == "__main__":
    print(render(trace(sys.argv[1], sys.argv[2])))
