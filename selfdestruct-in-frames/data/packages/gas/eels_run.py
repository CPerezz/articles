#!/usr/bin/env python3
"""Replay one real mainnet transaction on its exact pre-state through EELS, osaka or
amsterdam (EIP-8037 state gas; set EIP8555=1 in the environment to add the EIP-8555 /
PR #12892 refill, ported into this worktree's amsterdam fork).

Pre-state, env and tx decoding borrow the shape of
`counterfactual/harness/run.py` (same node, same prestateTracer, same BlockEnvironment
fields) but run the fork's `process_transaction` unmodified: no rule A/B patch, just
the gas the fork itself charges.

Usage: EELS_FORK=osaka|amsterdam [EIP8555=1] uv run gas/eels_run.py <tx_hash>
Runs under the amsterdam worktree's venv: `cd ~/dev/execution-specs-sdgas-wt && uv run
<path-to-this-file> <tx_hash>`.
"""
import importlib
import json
import os
import sys
import urllib.request

RPC = os.environ.get("CF_RPC", "http://reth.dappnode:8545")
FORK = os.environ.get("EELS_FORK", "osaka")


def rpc(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(RPC, body, {"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        out = json.load(r)
    if "error" in out:
        raise RuntimeError(f"{method}: {out['error']}")
    return out["result"]


def slot(k):
    return "0x%064x" % int(k, 16)


def alloc_from_prestate(pre):
    alloc = {}
    for a, acc in pre.items():
        alloc[a.lower()] = {
            "balance": int(acc.get("balance", "0x0"), 16),
            "nonce": int(acc.get("nonce", 0)),
            "code": acc.get("code") or "0x",
            "storage": {slot(k): int(v, 16) for k, v in (acc.get("storage") or {}).items()},
        }
    return alloc


def empty(acc):
    return (acc["balance"] == 0 and acc["nonce"] == 0 and acc["code"] in ("0x", "")
            and not any(acc["storage"].values()))


class Hashes:
    def __init__(self, number):
        self.number = number

    def __getitem__(self, i):
        n = self.number + i
        return Bytes32(bytes.fromhex(rpc("eth_getBlockByNumber", [hex(n), False])["hash"][2:]))


def run(tx_hash, fork_name=FORK):
    base = "ethereum.forks." + fork_name
    fork = importlib.import_module(base + ".fork")
    vm = importlib.import_module(base + ".vm")
    # Every fork here (osaka onward) wraps an ethereum.state_mpt.State pre-state
    # with a per-transaction overlay (TransactionState/BlockState); only amsterdam
    # onward adds the EIP-7928 block-access-list fields to BlockEnvironment.
    has_bal = fork_name != "osaka"
    mpt = importlib.import_module("ethereum.state_mpt")
    txmod = importlib.import_module(base + ".transactions")
    Address = importlib.import_module("ethereum.state").Address
    Account = importlib.import_module("ethereum.state").Account
    tracker = importlib.import_module(base + ".state_tracker")

    tx = rpc("eth_getTransactionByHash", [tx_hash])
    raw = rpc("eth_getRawTransactionByHash", [tx_hash])
    hdr = rpc("eth_getBlockByNumber", [tx["blockNumber"], False])
    pre = rpc("debug_traceTransaction", [tx_hash, {"tracer": "prestateTracer", "timeout": "300s"}])
    alloc = alloc_from_prestate(pre)

    uncapped = os.environ.get("UNCAPPED_GAS") == "1"
    if uncapped:
        sender_key = tx["from"].lower()
        alloc.setdefault(sender_key, {"balance": 0, "nonce": 0, "code": "0x", "storage": {}})
        alloc[sender_key]["balance"] = max(alloc[sender_key]["balance"], 10**24)

    pre_state = mpt.State()
    for a, x in alloc.items():
        if empty(x):
            continue
        A = Address(bytes.fromhex(a[2:]))
        code_hash = mpt.store_code(pre_state, Bytes(bytes.fromhex(x["code"][2:])))
        mpt.set_account(pre_state, A, Account(nonce=Uint(x["nonce"]), balance=U256(x["balance"]),
                                               code_hash=code_hash))
        for k, v in x["storage"].items():
            if v:
                mpt.set_storage(pre_state, A, Bytes32(bytes.fromhex(k[2:])), U256(v))
    state = tracker.BlockState(pre_state=pre_state)

    number = int(hdr["number"], 16)
    extra = {}
    if has_bal:
        bal_mod = importlib.import_module(base + ".block_access_lists")
        extra = dict(block_access_list_builder=bal_mod.BlockAccessListBuilder(), slot_number=U64(0))
    env = vm.BlockEnvironment(
        chain_id=U64(1), state=state, block_gas_limit=Uint(int(hdr["gasLimit"], 16)),
        block_hashes=Hashes(number), coinbase=Address(bytes.fromhex(hdr["miner"][2:])),
        number=Uint(number), base_fee_per_gas=Uint(int(hdr["baseFeePerGas"], 16)),
        time=U256(int(hdr["timestamp"], 16)), prev_randao=Bytes32(bytes.fromhex(hdr["mixHash"][2:])),
        excess_blob_gas=U64(int(hdr.get("excessBlobGas", "0x0"), 16)),
        parent_beacon_block_root=Bytes32(bytes.fromhex(hdr["parentBeaconBlockRoot"][2:])),
        **extra,
    )
    rawb = bytes.fromhex(raw[2:])
    t = (rlp.decode_to(txmod.LegacyTransaction, rawb) if rawb[0] >= 0xC0
         else txmod.decode_transaction(Bytes(rawb)))

    if uncapped:
        # Real receipts carry today's gas_limit, sized for today's cost; under a
        # repriced fork that is not enough headroom to see the real cost (it just
        # runs out of gas). Replace the limit, and bypass the now-invalid
        # signature's sender recovery with the sender this transaction already has.
        import dataclasses

        t = dataclasses.replace(t, gas=Uint(int(os.environ.get("UNCAPPED_GAS_LIMIT", "30000000"))))
        known_sender = Address(bytes.fromhex(tx["from"][2:]))
        orig_recover = txmod.recover_sender
        txmod.recover_sender = lambda _tx: known_sender
        fork.recover_sender = txmod.recover_sender

    out = vm.BlockOutput()
    cumulative_before = int(getattr(out, "cumulative_gas_used", 0))
    interp = importlib.import_module(base + ".vm.interpreter")
    # amsterdam/bogota call `process_top_level`; osaka calls `process_message_call`
    # directly (no separate state-gas dimension). Patch whichever exists to
    # capture the top-level TransactionOutput/MessageCallOutput's `.error`.
    entry_name = "process_top_level" if hasattr(interp, "process_top_level") else "process_message_call"
    captured = {}
    orig_entry = getattr(interp, entry_name)

    def traced_entry(*args, **kwargs):
        result = orig_entry(*args, **kwargs)
        captured["error"] = result.error
        return result

    setattr(interp, entry_name, traced_entry)
    setattr(fork, entry_name, traced_entry)
    try:
        fork.process_transaction(env, out, t, Uint(int(tx["transactionIndex"], 16)))
    finally:
        setattr(interp, entry_name, orig_entry)
        setattr(fork, entry_name, orig_entry)
    tx_gas_limit = int(t.gas) if uncapped else int(tx["gas"], 16)
    return {
        "fork": fork_name, "eip8555": os.environ.get("EIP8555") == "1", "uncapped": uncapped,
        # Sender-facing total (receipt-equivalent): the block's cumulative_gas_used
        # delta from this transaction, post-refund, held to the calldata floor.
        # block_gas_used/block_state_gas_used are dimension splits for EIP-7778
        # block limits (pre-refund) and are not individually sender-facing.
        "gas_used": int(getattr(out, "cumulative_gas_used", 0)) - cumulative_before,
        "block_execution_gas_used": int(out.block_gas_used),
        "block_state_gas_used": int(getattr(out, "block_state_gas_used", 0)),
        "receipt_gas_used_onchain": int(rpc("eth_getTransactionReceipt", [tx_hash])["gasUsed"], 16),
        "tx_gas_limit": tx_gas_limit,
        "status": 0 if captured.get("error") else 1,
        "error": type(captured["error"]).__name__ if captured.get("error") else None,
    }  # noqa: E501


if __name__ == "__main__":
    EELS = os.path.expanduser("~/dev/execution-specs-sdgas-wt/src")
    sys.path.insert(0, EELS)
    from ethereum_rlp import rlp
    from ethereum_types.bytes import Bytes, Bytes32
    from ethereum_types.numeric import U64, U256, Uint

    result = run(sys.argv[1])
    print(json.dumps(result))
