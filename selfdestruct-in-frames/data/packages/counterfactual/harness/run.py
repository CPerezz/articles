#!/usr/bin/env python3
"""Re-execute a mainnet transaction on its exact pre-state under three SELFDESTRUCT semantics.

control: mainnet rules (Osaka; the BPO1/BPO2 forks by timestamp, which only change blob parameters).
A: SELFDESTRUCT reverts the current frame, before it reads the stack or charges gas (EIP-8141 c97a3d15,
   execution-specs#4199 953d0558: `raise Revert` first thing in `selfdestruct`).
B: SENDALL: move the whole balance to the beneficiary and halt with today's gas; never mark for deletion.

Usage: see README.md. Runs under the EELS checkout's venv (`harness/cf` does that).
"""
import argparse
import collections
import gzip
import importlib
import json
import os
import pkgutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
EELS = os.environ.get("CF_EELS", os.path.expanduser("~/checkouts/cf-eels"))
RPC = os.environ.get("CF_RPC", "http://reth.dappnode:8545")
CACHE = os.environ.get("CF_CACHE", os.path.join(ROOT, "cache"))
sys.path.insert(0, os.path.join(EELS, "src"))

from ethereum_rlp import rlp  # noqa: E402
from ethereum_types.bytes import Bytes, Bytes32  # noqa: E402
from ethereum_types.numeric import U64, U256, Uint  # noqa: E402

# Mainnet activation timestamps (geth params/config.go: OsakaTime, BPO1Time, BPO2Time).
FORKS = [(1767747671, "bpo2"), (1765290071, "bpo1"), (1764798551, "osaka")]
RULES = ("control", "A", "B")
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
CHECK_SEEDS = [  # one per shape: existing contract, XEN proxies, created-and-destroyed by a factory
    "0x62c83f3dc189b46745dcd6459630222c1f50b13ddce4de5e979d467ec6ff4573",
    "0xa7e2ae969476ae9fc48bb428960d6047fb93d7cf810895e040ed0a167c16b7ff",
    "0x51fe6bac3f76e4b58fb0725b2df966c95da5b1dfdc86f184d7becc3333857377",
]


def hx(b):
    return "0x" + bytes(b).hex()


def slot(k):
    return "0x%064x" % int(k, 16)


# ---------------------------------------------------------------- RPC with a per-transaction cache

class Node:
    """One request in flight per process; answers cached per transaction (gzip JSON)."""

    def __init__(self, tx_hash):
        self.path = os.path.join(CACHE, tx_hash + ".json.gz")
        self.data = {}
        if os.path.exists(self.path):
            with gzip.open(self.path, "rt") as f:
                self.data = json.load(f)
        self.dirty = False

    def __call__(self, method, *params):
        key = method + " " + json.dumps(params)
        if key not in self.data:
            self.data[key] = rpc(method, list(params))
            self.dirty = True
        return self.data[key]

    def save(self):
        if self.dirty:
            os.makedirs(CACHE, exist_ok=True)
            tmp = self.path + ".tmp"
            with gzip.open(tmp, "wt") as f:
                json.dump(self.data, f)
            os.replace(tmp, self.path)


def rpc(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(RPC, body, {"content-type": "application/json"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                out = json.load(r)
            break
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == 3:
                raise
            time.sleep(5 * (attempt + 1))
    if "error" in out:
        raise RuntimeError(f"{method}: {out['error']}")
    return out["result"]


# ---------------------------------------------------------------- EELS with the patches

class Rec:
    """What one execution did: rule, frames, SELFDESTRUCT count, reads outside the known pre-state."""

    def reset(self, rule, known, known_slots):
        self.rule, self.known, self.known_slots = rule, known, known_slots
        self.written, self.written_slots = set(), set()
        self.miss, self.miss_slots = set(), set()
        self.frames, self.sd, self.out = [], 0, None
        self.sd_depths = []
        self.stack = []  # currently-executing frames, top = innermost (process_message push/pop)


R = Rec()
_forks = {}


def fork(name):
    if name in _forks:
        return _forks[name]
    base = "ethereum.forks." + name
    pkg = importlib.import_module(base)
    for m in pkgutil.walk_packages(pkg.__path__, base + "."):
        importlib.import_module(m.name)
    mods = [m for k, m in sys.modules.items() if k == base or k.startswith(base + ".")]
    F = type("F", (), {})()
    F.name = name
    F.fork = sys.modules[base + ".fork"]
    F.vm = sys.modules[base + ".vm"]
    F.st = sys.modules[base + ".state"]
    F.tx = sys.modules[base + ".transactions"]
    F.Account = sys.modules[base + ".fork_types"].Account
    F.Address = sys.modules[base + ".fork_types"].Address
    interp = sys.modules[base + ".vm.interpreter"]
    sysm = sys.modules[base + ".vm.instructions.system"]
    instr = sys.modules[base + ".vm.instructions"]
    Revert = sys.modules[base + ".vm.exceptions"].Revert

    def rebind(mod, attr, new):
        orig = getattr(mod, attr)
        for m in mods:
            if getattr(m, attr, None) is orig:
                setattr(m, attr, new)
        return orig

    gao = F.st.get_account_optional
    sa = F.st.set_account
    gs = F.st.get_storage
    ss = F.st.set_storage
    F.set_account, F.set_storage = sa, ss  # originals, to load the pre-state
    pm = interp.process_message
    pmc = interp.process_message_call
    sd = sysm.selfdestruct

    def get_account_optional(state, address):
        a = gao(state, address)
        if (a is None and address not in R.known and address not in R.written
                and address not in state.created_accounts):
            R.miss.add(address)
        return a

    def set_account(state, address, account):
        R.written.add(address)
        sa(state, address, account)

    def get_storage(state, address, key):
        k = (address, key)
        if (k not in R.known_slots and k not in R.written_slots
                and address not in state.created_accounts):
            R.miss_slots.add(k)
        return gs(state, address, key)

    def set_storage(state, address, key, value):
        R.written_slots.add((address, key))
        ss(state, address, key, value)

    def process_message(message):
        f = {"depth": int(message.depth),
             "kind": "create" if len(message.target) == 0 else "call",
             "from": hx(message.caller), "to": hx(message.current_target),
             "code": hx(message.code_address) if message.code_address else None,
             "value": int(message.value) if message.should_transfer_value else 0,
             "static": bool(message.is_static), "error": None,
             "gas_in": int(message.gas)}
        R.frames.append(f)
        R.stack.append(f)
        evm = pm(message)
        R.stack.pop()
        f["gas_left"] = int(evm.gas_left)
        if evm.error:
            f["error"] = type(evm.error).__name__
        return evm

    def process_message_call(message):
        R.out = pmc(message)
        return R.out

    def sendall(evm, s=sysm):
        # Today's selfdestruct (stack, gas, static check, balance move, halt) without the EIP-6780 deletion.
        beneficiary = s.to_address_masked(s.pop(evm.stack))
        gas_cost = s.GAS_SELF_DESTRUCT
        if beneficiary not in evm.accessed_addresses:
            evm.accessed_addresses.add(beneficiary)
            gas_cost += s.GAS_COLD_ACCOUNT_ACCESS
        state = evm.message.block_env.state
        originator = evm.message.current_target
        if (not s.is_account_alive(state, beneficiary)
                and s.get_account(state, originator).balance != 0):
            gas_cost += s.GAS_SELF_DESTRUCT_NEW_ACCOUNT
        s.charge_gas(evm, gas_cost)
        if evm.message.is_static:
            raise s.WriteInStaticContext
        s.move_ether(state, originator, beneficiary, s.get_account(state, originator).balance)
        evm.running = False

    def selfdestruct(evm):
        R.sd += 1
        if R.stack:
            R.stack[-1]["sd_gas_at_entry"] = int(evm.gas_left)  # unchanged if A reverts: proof it charges nothing
        if R.rule == "control" and evm.stack:
            beneficiary = sysm.to_address_masked(evm.stack[-1])
            R.sd_depths.append({"depth": int(evm.message.depth),
                                "kind": "create" if len(evm.message.target) == 0 else "call",
                                "self_beneficiary": beneficiary == evm.message.current_target})
        if R.rule == "A":
            raise Revert  # execution-specs#4199: before the stack is read or gas is charged
        if R.rule == "B":
            return sendall(evm)
        return sd(evm)

    rebind(F.st, "get_account_optional", get_account_optional)
    rebind(F.st, "set_account", set_account)
    rebind(F.st, "get_storage", get_storage)
    rebind(F.st, "set_storage", set_storage)
    rebind(interp, "process_message", process_message)
    rebind(interp, "process_message_call", process_message_call)
    instr.op_implementation[instr.Ops.SELFDESTRUCT] = selfdestruct
    _forks[name] = F
    return F


class Hashes:
    """BLOCKHASH source: block_hashes[-k] is the hash of block number - k, fetched on use."""

    def __init__(self, node, number):
        self.node, self.number, self.used = node, number, set()

    def __getitem__(self, i):
        n = self.number + i
        self.used.add(n)
        return Bytes32(bytes.fromhex(self.node("eth_getBlockByNumber", hex(n), False)["hash"][2:]))


# ---------------------------------------------------------------- pre-state and views

def alloc_from_prestate(pre):
    alloc = {}
    for a, acc in pre.items():
        alloc[a.lower()] = {
            "balance": int(acc.get("balance", "0x0"), 16),
            "nonce": int(acc.get("nonce", 0)),
            "code": acc.get("code") or "0x",
            "storage": {slot(k): int(v, 16) for k, v in (acc.get("storage") or {}).items()},
            "src": "prestate",
        }
    return alloc


def empty(acc):
    return (acc["balance"] == 0 and acc["nonce"] == 0 and acc["code"] in ("0x", "")
            and not any(acc["storage"].values()))


def pre_view(alloc):
    return {a: (x["balance"], x["nonce"], x["code"], {k: v for k, v in x["storage"].items() if v})
            for a, x in alloc.items() if not empty(x)}


def rpc_diff_views(diff):
    """Pre and post views from prestateTracer diffMode (post lists changed fields; zero slots omitted)."""
    pre, post = {}, {}
    for a in set(diff["pre"]) | set(diff["post"]):
        p = alloc_from_prestate({a: diff["pre"].get(a, {})})[a.lower()]
        pre[a.lower()] = None if empty(p) else (p["balance"], p["nonce"], p["code"], p["storage"])
        if a not in diff["post"]:
            post[a.lower()] = None
            continue
        q = diff["post"][a]
        qs = {slot(k): int(v, 16) for k, v in (q.get("storage") or {}).items()}
        st = {k: qs.get(k, 0) for k in set(p["storage"]) | set(qs)}
        post[a.lower()] = (int(q["balance"], 16) if "balance" in q else p["balance"],
                           int(q["nonce"]) if "nonce" in q else p["nonce"],
                           q["code"] if "code" in q else p["code"], st)
    return pre, post


def flat(pre, post):
    """Every changed item: (addr, field[, slot]) -> post value; deletion and creation as 'exists'."""
    out = {}
    for a in set(pre) | set(post):
        p, q = pre.get(a), post.get(a)
        if q is None:
            if p is not None:
                out[(a, "exists")] = False
            continue
        if p is None:
            out[(a, "exists")] = True
            p = (0, 0, "0x", {})
        for i, f in enumerate(("balance", "nonce", "code")):
            if p[i] != q[i]:
                out[(a, f)] = q[i]
        for k in set(p[3]) | set(q[3]):
            if p[3].get(k, 0) != q[3].get(k, 0):
                out[(a, "slot", k)] = q[3].get(k, 0)
    return out


def norm_logs(logs):
    return [(l["address"].lower(), tuple(t.lower() for t in l["topics"]), l["data"].lower()) for l in logs]


# ---------------------------------------------------------------- one transaction

def load(node, tx_hash):
    tx = node("eth_getTransactionByHash", tx_hash)
    rcpt = node("eth_getTransactionReceipt", tx_hash)
    raw = node("eth_getRawTransactionByHash", tx_hash)
    hdr = node("eth_getBlockByNumber", tx["blockNumber"], False)
    pre = node("debug_traceTransaction", tx_hash, {"tracer": "prestateTracer", "timeout": "300s"})
    diff = node("debug_traceTransaction", tx_hash,
                {"tracer": "prestateTracer", "tracerConfig": {"diffMode": True}, "timeout": "300s"})
    return tx, rcpt, raw, hdr, pre, diff


def execute(F, node, ctx, alloc, rule):
    tx, hdr, raw = ctx["tx"], ctx["hdr"], ctx["raw"]
    known = {F.Address(bytes.fromhex(a[2:])) for a in alloc}
    known_slots = {(F.Address(bytes.fromhex(a[2:])), Bytes32(bytes.fromhex(k[2:])))
                   for a, x in alloc.items() for k in x["storage"]}
    state = F.st.State()
    for a, x in alloc.items():
        if empty(x):
            continue
        A = F.Address(bytes.fromhex(a[2:]))
        F.set_account(state, A, F.Account(nonce=Uint(x["nonce"]), balance=U256(x["balance"]),
                                          code=Bytes(bytes.fromhex(x["code"][2:]))))
        for k, v in x["storage"].items():
            if v:
                F.set_storage(state, A, Bytes32(bytes.fromhex(k[2:])), U256(v))
    number = int(hdr["number"], 16)
    hashes = Hashes(node, number)
    env = F.vm.BlockEnvironment(
        chain_id=U64(1), state=state, block_gas_limit=Uint(int(hdr["gasLimit"], 16)),
        block_hashes=hashes, coinbase=F.Address(bytes.fromhex(hdr["miner"][2:])),
        number=Uint(number), base_fee_per_gas=Uint(int(hdr["baseFeePerGas"], 16)),
        time=U256(int(hdr["timestamp"], 16)), prev_randao=Bytes32(bytes.fromhex(hdr["mixHash"][2:])),
        excess_blob_gas=U64(int(hdr.get("excessBlobGas", "0x0"), 16)),
        parent_beacon_block_root=Bytes32(bytes.fromhex(hdr["parentBeaconBlockRoot"][2:])))
    rawb = bytes.fromhex(raw[2:])
    t = rlp.decode_to(F.tx.LegacyTransaction, rawb) if rawb[0] >= 0xC0 else F.tx.decode_transaction(Bytes(rawb))
    out = F.vm.BlockOutput()
    R.reset(rule, known, known_slots)
    t0 = time.time()
    F.fork.process_transaction(env, out, t, Uint(int(tx["transactionIndex"], 16)))
    post = {}
    for A, acc in state._main_trie._data.items():
        st = state._storage_tries.get(A)
        post[hx(A)] = (int(acc.balance), int(acc.nonce), hx(acc.code),
                       {hx(k): int(v) for k, v in (st._data.items() if st else ())})
    return {
        "rule": rule,
        "status": 1 if R.out.error is None else 0,
        "error": type(R.out.error).__name__ if R.out.error else None,
        "gas_used": int(out.block_gas_used),
        "logs": [(hx(l.address), tuple(hx(x) for x in l.topics), hx(l.data)) for l in R.out.logs],
        "post": post,
        "deleted": sorted(hx(a) for a in R.out.accounts_to_delete),
        "frames": R.frames,
        "selfdestructs": R.sd,
        "sd_depths": list(R.sd_depths),
        "miss": {hx(a) for a in R.miss},
        "miss_slots": {(hx(a), hx(k)) for a, k in R.miss_slots},
        "blockhash": sorted(hashes.used),
        "seconds": round(time.time() - t0, 2),
    }


def fee_adjusted(run, sender, coinbase, price, base):
    """Post view with this run's execution fee given back, so runs with different gas compare on effects."""
    v = dict(run["post"])
    for a, d in ((sender, run["gas_used"] * price), (coinbase, -run["gas_used"] * (price - base))):
        if v.get(a) is not None:
            b, n, c, s = v[a]
            v[a] = (b + d, n, c, s)
    return v


def transfers(logs):
    net = collections.Counter()
    for addr, topics, data in logs:
        if len(topics) == 3 and topics[0] == TRANSFER and len(data) == 66:
            amt = int(data, 16)
            net[(addr, "0x" + topics[1][-40:])] -= amt
            net[(addr, "0x" + topics[2][-40:])] += amt
    return net


def acct_summary(v):
    return None if v is None else {"balance": v[0], "nonce": v[1], "code_size": (len(v[2]) - 2) // 2,
                                   "storage_slots": sum(1 for x in v[3].values() if x)}


def classify(rule, c, r, cv, rv):
    """Outcome of `rule` relative to the control run; cv/rv are fee-adjusted post views."""
    d = {"status": r["status"], "error": r["error"], "gas_used": r["gas_used"],
         "gas_delta": r["gas_used"] - c["gas_used"], "selfdestructs": r["selfdestructs"]}
    errs = collections.Counter((f["kind"], f["from"], f["to"], f["code"], f["value"], f["error"])
                               for f in c["frames"] if f["error"])
    failed = []
    for f in r["frames"]:
        key = (f["kind"], f["from"], f["to"], f["code"], f["value"], f["error"])
        if f["error"] and errs[key] > 0:
            errs[key] -= 1
        elif f["error"]:
            failed.append(f)
    d["failed_calls"] = failed
    if c["status"] == 1 and r["status"] == 0:
        return "tx_reverts", d
    accts = {a: (cv.get(a), rv.get(a)) for a in set(cv) | set(rv) if cv.get(a) != rv.get(a)}
    same_logs = c["logs"] == r["logs"]
    if same_logs and not accts and c["status"] == r["status"]:
        return "unchanged", d
    if (rule == "B" and same_logs and c["status"] == r["status"]
            and all(x is None and y is not None for x, y in accts.values())):
        d["persisting"] = {a: acct_summary(y) for a, (x, y) in sorted(accts.items())}
        return "persists", d
    lc, lr = collections.Counter(c["logs"]), collections.Counter(r["logs"])
    d["logs_lost"] = [list(l) for l in (lc - lr).elements()]
    d["logs_new"] = [list(l) for l in (lr - lc).elements()]
    d["balances"] = {a: {"control": (x or (0,))[0], "rule": (y or (0,))[0],
                         "delta": (y or (0,))[0] - (x or (0,))[0]}
                     for a, (x, y) in sorted(accts.items()) if (x or (0,))[0] != (y or (0,))[0]}
    d["storage"] = [{"address": a, "slot": k, "control": (x or (0, 0, 0, {}))[3].get(k, 0),
                     "rule": (y or (0, 0, 0, {}))[3].get(k, 0)}
                    for a, (x, y) in sorted(accts.items())
                    for k in sorted(set((x or (0, 0, 0, {}))[3]) | set((y or (0, 0, 0, {}))[3]))
                    if (x or (0, 0, 0, {}))[3].get(k, 0) != (y or (0, 0, 0, {}))[3].get(k, 0)]
    d["only_in_control"] = {a: acct_summary(x) for a, (x, y) in sorted(accts.items()) if y is None}
    d["only_in_rule"] = {a: acct_summary(y) for a, (x, y) in sorted(accts.items()) if x is None}
    tc, tr = transfers(c["logs"]), transfers(r["logs"])
    d["token_deltas"] = [{"token": t, "holder": h, "delta": tr[(t, h)] - tc[(t, h)]}
                         for t, h in sorted(set(tc) | set(tr)) if tr[(t, h)] != tc[(t, h)]]
    return "diverges", d


# Readers deployed by state override, to read another account's balance/code/storage exactly as they
# stood right before our transaction: no RPC exposes mid-block state by position, but these opcodes do
# (nonce has none, so it is always read at the parent block -- see `fetch_missing`).
READER_BALANCE = bytes.fromhex("6000353160005260206000f3")  # mem[0:32]=BALANCE(calldata[0:32]); return it
READER_CODE = bytes.fromhex("6000353b80600060006000353c6000f3")  # return EXTCODECOPY(calldata[0:32])
READER_STORAGE = bytes.fromhex("6000355460005260206000f3")  # mem[0:32]=SLOAD(calldata[0:32]); return it
SCRATCH = "0x" + "00" * 17 + "c0ffee"  # unused address holding the balance/code reader
MAX_REPLAY = 40  # prior transactions in the block; past this, or an unsupported type, fall back


def tx_to_call(t):
    ttype = int(t.get("type", "0x0"), 16)
    call = {"from": t["from"], "to": t.get("to"), "value": t.get("value", "0x0"),
            "input": t.get("input", "0x"), "gas": t["gas"], "nonce": t["nonce"]}
    if ttype == 0:
        call["gasPrice"] = t["gasPrice"]
    elif ttype == 1:
        call["gasPrice"], call["accessList"] = t["gasPrice"], t.get("accessList", [])
    elif ttype == 2:
        call["maxFeePerGas"], call["maxPriorityFeePerGas"] = t["maxFeePerGas"], t["maxPriorityFeePerGas"]
        call["accessList"] = t.get("accessList", [])
    else:
        return None  # blob (3) / set-code (4): not representable as a plain call; force the fallback
    return call


def block_overrides(hdr):
    return {"time": hdr["timestamp"], "feeRecipient": hdr["miner"], "baseFeePerGas": hdr["baseFeePerGas"]}


def simulate_at_position(node, hdr, idx, acct_addrs, storage_addrs):
    """Balance+code of `acct_addrs` and storage of `storage_addrs`, right before transaction `idx` of
    this block: one virtual block replays the block's earlier transactions, two more (each chained
    from the previous result) read through EVM-opcode readers installed by state override -- SLOAD
    needs the override on the target account itself (it only reads its own storage), so the storage
    stage runs last, after the account stage has already read the real balance/code. Raises if the
    block's earlier transactions cannot be replayed exactly (too many, or a blob/set-code transaction
    among them); the caller then falls back to the parent block.
    """
    if idx > MAX_REPLAY:
        raise RuntimeError(f"{idx} prior transactions: over the replay cap")
    full = node("eth_getBlockByNumber", hdr["number"], True)
    calls = [tx_to_call(t) for t in full["transactions"][:idx]]
    if any(c is None for c in calls):
        raise RuntimeError("a blob or set-code transaction precedes this one")
    bo = block_overrides(hdr)
    accts, keys = sorted(acct_addrs), sorted(storage_addrs)
    blocks = [{"blockOverrides": bo, "calls": calls}]
    if accts:
        blocks.append({"blockOverrides": bo, "stateOverrides": {SCRATCH: {"code": "0x" + READER_BALANCE.hex()}},
                       "calls": [{"to": SCRATCH, "data": "0x" + "00" * 12 + a[2:]} for a in accts]})
        blocks.append({"blockOverrides": bo, "stateOverrides": {SCRATCH: {"code": "0x" + READER_CODE.hex()}},
                       "calls": [{"to": SCRATCH, "data": "0x" + "00" * 12 + a[2:]} for a in accts]})
    if keys:
        blocks.append({"blockOverrides": bo,
                       "stateOverrides": {a: {"code": "0x" + READER_STORAGE.hex()} for a, _ in keys},
                       "calls": [{"to": a, "data": k} for a, k in keys]})
    res = node("eth_simulateV1", {"blockStateCalls": blocks, "validation": False},
              hex(int(hdr["number"], 16) - 1))
    i = 1
    balances = {a: int(c["returnData"], 16) for a, c in zip(accts, res[i]["calls"])} if accts else {}
    codes = {a: c["returnData"] for a, c in zip(accts, res[i + 1]["calls"])} if accts else {}
    i += 2 if accts else 0
    storages = {k: int(c["returnData"], 16) for k, c in zip(keys, res[i]["calls"])} if keys else {}
    return balances, codes, storages


def fetch_missing(node, alloc, tx, hdr, accts, slots):
    """Missing reads, filled exactly as they stood before this transaction when possible (see
    `simulate_at_position`), else at the parent block (flagged `approx`: an earlier transaction in the
    block may have changed them since). Nonce is always `approx`: no EVM opcode exposes another
    account's nonce, so a mid-block change to it cannot be read this way.
    """
    parent = hex(int(tx["blockNumber"], 16) - 1)
    idx = int(tx["transactionIndex"], 16)
    new_accts = sorted((accts | {a for a, _ in slots}) - set(alloc))
    new_slots = sorted({(a, k) for a, k in slots if k not in alloc.get(a, {}).get("storage", {})})
    for a in new_accts:
        alloc[a] = {"balance": 0, "nonce": int(node("eth_getTransactionCount", a, parent), 16),
                    "code": "0x", "storage": {}, "src": "approx"}
    try:
        balances, codes, storages = simulate_at_position(node, hdr, idx, set(new_accts), set(new_slots))
        approx_reason = None
    except Exception as e:
        balances = codes = storages = {}
        approx_reason = str(e)
    got = []
    for a in new_accts:
        if a in balances:
            alloc[a]["balance"], alloc[a]["code"], alloc[a]["src"] = balances[a], codes[a], "position"
            got.append({"account": a, "src": "position"})
        else:
            alloc[a]["balance"] = int(node("eth_getBalance", a, parent), 16)
            alloc[a]["code"] = node("eth_getCode", a, parent)
            got.append({"account": a, "src": "approx", "approx": approx_reason or "no reads needed"})
    for a, k in new_slots:
        if (a, k) in storages:
            alloc[a]["storage"][k] = storages[(a, k)]
            got.append({"account": a, "slot": k, "src": "position"})
        else:
            alloc[a]["storage"][k] = int(node("eth_getStorageAt", a, k, parent), 16)
            got.append({"account": a, "slot": k, "src": "approx", "approx": approx_reason or "no reads needed"})
    return got


def analyse(tx_hash, cluster="", reason="", control_only=False):
    tx_hash = tx_hash.lower()
    node = Node(tx_hash)
    try:
        tx, rcpt, raw, hdr, pre, diff = load(node, tx_hash)
        ts = int(hdr["timestamp"], 16)
        name = next((n for t, n in FORKS if ts >= t), None)
        res = {"hash": tx_hash, "block": int(tx["blockNumber"], 16), "cluster": cluster, "reason": reason,
               "fork": name, "pins": {"block": int(tx["blockNumber"], 16), "eels": eels_commit(), "rpc": RPC}}
        if name is None:
            return {**res, "control_match": False, "outcome_A": "excluded", "outcome_B": "excluded",
                    "details": {"excluded": "block before Osaka"}}
        F = fork(name)
        ctx = {"tx": tx, "hdr": hdr, "raw": raw}
        alloc = alloc_from_prestate(pre)
        rules = ("control",) if control_only else RULES
        fetched = []
        for _ in range(10):
            runs = {r: execute(F, node, ctx, alloc, r) for r in rules}
            need_a = set().union(*(x["miss"] for x in runs.values()))
            need_s = set().union(*(x["miss_slots"] for x in runs.values()))
            if not need_a and not need_s:
                break
            fetched.extend(fetch_missing(node, alloc, tx, hdr, need_a, need_s))
        else:
            raise RuntimeError("missing state did not converge in 10 rounds")
        c = runs["control"]
        # control vs the chain
        mism = []
        if c["status"] != int(rcpt["status"], 16):
            mism.append(f"status {c['status']} != {int(rcpt['status'], 16)} ({c['error']})")
        if c["gas_used"] != int(rcpt["gasUsed"], 16):
            mism.append(f"gasUsed {c['gas_used']} != {int(rcpt['gasUsed'], 16)}")
        if [list(l) for l in c["logs"]] != [list(l) for l in norm_logs(rcpt["logs"])]:
            mism.append(f"logs differ ({len(c['logs'])} vs {len(rcpt['logs'])})")
        fe = flat(pre_view(alloc), c["post"])
        fr = flat(*rpc_diff_views(diff))
        for k in sorted(set(fe) | set(fr), key=str):
            if fe.get(k) != fr.get(k):
                mism.append(f"state {k}: eels={fe.get(k)} chain={fr.get(k)}")
        res["control_match"] = not mism
        details = {"control": {"status": c["status"], "gas_used": c["gas_used"],
                               "selfdestructs": c["selfdestructs"], "deleted": c["deleted"],
                               "failed_calls": [f for f in c["frames"] if f["error"]],
                               "sd_depths": c["sd_depths"],
                               "seconds": c["seconds"]}}
        if not control_only:
            details["A"] = {"seconds": runs["A"]["seconds"]}
            details["B"] = {"seconds": runs["B"]["seconds"]}
        if mism:
            details["control_mismatch"] = mism[:40]
        if fetched:
            details["missing_state"] = {
                "items": fetched,
                "note": "the pre-state did not hold these (only a diverging run read them); `src: "
                        "position` read the exact value before this transaction (replaying the "
                        "block's earlier transactions under state overrides), `src: approx` fell back "
                        "to the parent block (see `approx` for why) -- nonce is always `approx`, no "
                        "EVM opcode exposes another account's nonce"}
        if any(x["blockhash"] for x in runs.values()):
            details["blockhash_reads"] = sorted(set().union(*(x["blockhash"] for x in runs.values())))
        res["details"] = details
        if control_only:
            return res
        if mism:
            res["outcome_A"] = res["outcome_B"] = "excluded"
            details["excluded"] = "control does not reproduce the receipt"
            return res
        price, base = int(tx["gasPrice"], 16), int(hdr["baseFeePerGas"], 16)
        sender, coinbase = tx["from"].lower(), hdr["miner"].lower()
        cv = fee_adjusted(c, sender, coinbase, price, base)
        for rule in ("A", "B"):
            r = runs[rule]
            res["outcome_" + rule], details[rule] = classify(
                rule, c, r, cv, fee_adjusted(r, sender, coinbase, price, base))
            details[rule]["seconds"] = r["seconds"]
        return res
    except Exception as e:  # one bad transaction must not stop a list
        return {"hash": tx_hash, "cluster": cluster, "reason": reason, "control_match": False,
                "outcome_A": "error", "outcome_B": "error", "details": {"error": f"{type(e).__name__}: {e}"}}
    finally:
        node.save()


_commit = None


def eels_commit():
    global _commit
    if _commit is None:
        _commit = subprocess.run(["git", "-C", EELS, "rev-parse", "HEAD"], capture_output=True,
                                 text=True).stdout.strip()
    return _commit


def _job(row):
    return analyse(*row)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tx", nargs="*", help="transaction hashes")
    ap.add_argument("--tsv", help="file with columns tx_hash, cluster, reason (header optional)")
    ap.add_argument("--out", help="append one JSON line per transaction here (hashes already in it are skipped)")
    ap.add_argument("-j", "--jobs", type=int, default=1, help="processes, at most 4 (one RPC request each)")
    ap.add_argument("--control-only", action="store_true")
    ap.add_argument("--check", action="store_true", help="control must match on three seeds; exit 1 if not")
    a = ap.parse_args()
    if a.check:
        bad = 0
        for h in CHECK_SEEDS:
            res = analyse(h)
            sds = {r: res["details"].get(r, {}).get("selfdestructs", 0) for r in ("control", "A", "B")}
            ok = res["control_match"] and all(sds.values())
            bad += not ok
            print(("ok  " if ok else "FAIL"), h, res["outcome_A"], res["outcome_B"], "selfdestructs", sds,
                  res["details"].get("control_mismatch") or res["details"].get("error") or "")
        sys.exit(1 if bad else 0)
    rows = [(h, "", "") for h in a.tx]
    if a.tsv:
        for line in open(a.tsv):
            f = line.rstrip("\n").split("\t")
            if f[0].startswith("0x"):
                rows.append((f + ["", ""])[:3])
    done = set()
    if a.out and os.path.exists(a.out):
        done = {json.loads(l)["hash"] for l in open(a.out) if l.strip()}
    rows = [r for r in rows if r[0].lower() not in done]
    if a.control_only:
        rows = [(*r, True) for r in rows]
    out = open(a.out, "a") if a.out else sys.stdout
    jobs = max(1, min(4, a.jobs))
    if jobs == 1:
        it = map(_job, rows)
    else:
        import multiprocessing
        it = multiprocessing.get_context("spawn").Pool(jobs).imap_unordered(_job, rows)
    for res in it:
        out.write(json.dumps(res, default=list) + "\n")
        out.flush()
        if out is not sys.stdout:
            print(res["hash"], res["control_match"], res.get("outcome_A"), res.get("outcome_B"), file=sys.stderr)


if __name__ == "__main__":
    main()
