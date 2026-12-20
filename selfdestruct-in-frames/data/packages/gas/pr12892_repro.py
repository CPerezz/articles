#!/usr/bin/env python3
"""Reproduce ethereum/EIPs#12892's gas figures for "CREATE2, initcode runs
SELFDESTRUCT to an existing account, value 0" (the PR body's Case 1: 58,036 gas
under Osaka, 215,636 under EIP-8037/Amsterdam, 32,036 with the refill).

Reuses the exact pre-state and signed transaction EELS's own reference test
(`tests/amsterdam/eip8037_state_creation_gas_cost_increase/test_state_gas_selfdestruct.py
::test_create_selfdestruct_no_refund_account_and_storage[fork_Amsterdam-create_opcode_CREATE2-
blockchain_test-no_storage]`) already generated and checked (`fill` passed, header_verify
asserted gasUsed == the test's own total_state_gas) -- not the PR's own fixture (not pinned
in this vault), so the shape may differ from the PR's "to an existing account" phrasing in
details (this test's SELFDESTRUCT beneficiary is itself); any difference from the PR's
numbers is reported, not hidden.

Runs under the amsterdam worktree's venv:
cd ~/dev/execution-specs-sdgas-wt && uv run <path-to-this-file> <fixture.json> [EIP8555=1 via env]
"""
import importlib
import json
import os
import sys

EELS = os.path.expanduser("~/dev/execution-specs-sdgas-wt/src")
sys.path.insert(0, EELS)

from ethereum_types.bytes import Bytes, Bytes32  # noqa: E402
from ethereum_types.numeric import U64, U256, Uint  # noqa: E402

FIXTURE = sys.argv[1]
KEY = sys.argv[2]
FORK = os.environ.get("EELS_FORK", "osaka")


def slot(k):
    return "0x%064x" % int(k, 16)


def run(fixture_path, key, fork_name):
    d = json.load(open(fixture_path))
    case = d[key]
    pre = case["pre"]
    block = case["blocks"][0]
    txj = block["transactions"][0]
    hdr = case["genesisBlockHeader"]  # block 0 env (parent of the one transaction block)

    base = "ethereum.forks." + fork_name
    fork = importlib.import_module(base + ".fork")
    vm = importlib.import_module(base + ".vm")
    mpt = importlib.import_module("ethereum.state_mpt")
    txmod = importlib.import_module(base + ".transactions")
    Address = importlib.import_module("ethereum.state").Address
    Account = importlib.import_module("ethereum.state").Account
    tracker = importlib.import_module(base + ".state_tracker")
    has_bal = fork_name != "osaka"

    pre_state = mpt.State()
    for a, acc in pre.items():
        A = Address(bytes.fromhex(a[2:]))
        code = Bytes(bytes.fromhex(acc.get("code", "0x")[2:]))
        code_hash = mpt.store_code(pre_state, code)
        mpt.set_account(pre_state, A, Account(nonce=Uint(int(acc.get("nonce", "0x0"), 16)),
                                               balance=U256(int(acc.get("balance", "0x0"), 16)),
                                               code_hash=code_hash))
        for k, v in (acc.get("storage") or {}).items():
            mpt.set_storage(pre_state, A, Bytes32(bytes.fromhex(slot(k)[2:])), U256(int(v, 16)))
    state = tracker.BlockState(pre_state=pre_state)

    number = int(block["blockHeader"]["number"], 16)
    extra = {}
    if has_bal:
        bal_mod = importlib.import_module(base + ".block_access_lists")
        extra = dict(block_access_list_builder=bal_mod.BlockAccessListBuilder(), slot_number=U64(0))
    env = vm.BlockEnvironment(
        chain_id=U64(1), state=state, block_gas_limit=Uint(int(block["blockHeader"]["gasLimit"], 16)),
        block_hashes=[], coinbase=Address(bytes.fromhex(block["blockHeader"]["coinbase"][2:])),
        number=Uint(number), base_fee_per_gas=Uint(int(block["blockHeader"]["baseFeePerGas"], 16)),
        time=U256(int(block["blockHeader"]["timestamp"], 16)),
        prev_randao=Bytes32(bytes.fromhex(hdr["mixHash"][2:])),
        excess_blob_gas=U64(int(block["blockHeader"].get("excessBlobGas", "0x0"), 16)),
        parent_beacon_block_root=Bytes32(bytes.fromhex(hdr["parentBeaconBlockRoot"][2:])),
        **extra,
    )
    # Osaka has no state-gas reservoir to carve out of a big gas limit (that's what the
    # fixture's gas_limit is sized for under Amsterdam); it needs only enough for the
    # execution-only cost, and below Osaka's own TX_MAX_GAS_LIMIT.
    tx_gas = int(txj["gasLimit"], 16) if fork_name != "osaka" else 1_000_000
    t = txmod.LegacyTransaction(
        nonce=Uint(int(txj["nonce"], 16)), gas_price=Uint(int(txj["gasPrice"], 16)),
        gas=Uint(tx_gas),
        to=(Address(bytes.fromhex(txj["to"][2:])) if txj.get("to") else Bytes(b"")),
        value=U256(int(txj["value"], 16)), data=Bytes(bytes.fromhex(txj["data"][2:])),
        v=U256(int(txj["v"], 16)), r=U256(int(txj["r"], 16)), s=U256(int(txj["s"], 16)),
    )
    if tx_gas != int(txj["gasLimit"], 16):
        # Changing gas invalidates the EIP-155 signature; bypass recovery with the
        # sender the fixture already names and fund it generously (it only ever
        # held enough balance for the original gas limit).
        known_sender = Address(bytes.fromhex(txj["sender"][2:]))
        txmod.recover_sender = lambda _tx: known_sender
        fork.recover_sender = txmod.recover_sender
        sender_account = pre_state.get_account_optional(known_sender)
        mpt.set_account(pre_state, known_sender, Account(
            nonce=sender_account.nonce, balance=U256(10**24), code_hash=sender_account.code_hash))
    out = vm.BlockOutput()
    cumulative_before = int(getattr(out, "cumulative_gas_used", 0))
    fork.process_transaction(env, out, t, Uint(0))
    return {
        "fork": fork_name, "eip8555": os.environ.get("EIP8555") == "1",
        "gas_used": int(getattr(out, "cumulative_gas_used", 0)) - cumulative_before,
        "block_execution_gas_used": int(out.block_gas_used),
        "block_state_gas_used": int(getattr(out, "block_state_gas_used", 0)),
    }


if __name__ == "__main__":
    print(json.dumps(run(FIXTURE, KEY, FORK)))
