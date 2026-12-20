#!/usr/bin/env python3
"""Control for `diverges`: a parent contract CALLs a child that immediately SELFDESTRUCTs, ignores
the success flag, then emits a log. Proves rule A (and B, and control) classify this shape the way
`run.classify` expects: under control and B, both succeed with the log; under A, the child's own
call fails (frame reverts), but the parent -- never checking `success` -- still emits the log, and
the whole transaction still succeeds. If A instead halted the transaction (today's SELFDESTRUCT
error paths) or burned the child's gas, this would fail with the log missing or the gas spent far
higher than the handful of opcodes the parent actually runs.

No RPC: a synthetic pre-state built by hand. Run directly: `python test_frame_revert.py`.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
import run  # noqa: E402

from ethereum_types.bytes import Bytes, Bytes0, Bytes32  # noqa: E402
from ethereum_types.numeric import U64, U256, Uint  # noqa: E402

PARENT = bytes.fromhex("c" * 40)
CHILD = bytes.fromhex("d" * 40)
BENEFICIARY = bytes.fromhex("b" * 40)
ORIGIN = bytes.fromhex("a" * 40)
CHILD_GAS = 100_000

CHILD_CODE = b"\x73" + BENEFICIARY + b"\xff"  # PUSH20 <beneficiary> SELFDESTRUCT
PARENT_CODE = (
    b"\x60\x00" * 5  # retLength, retOffset, argsLength, argsOffset, value = 0 0 0 0 0
    + b"\x73" + CHILD  # PUSH20 <child>
    + b"\x62" + CHILD_GAS.to_bytes(3, "big")  # PUSH3 <gas>
    + b"\xf1"  # CALL -- pushes success (0 or 1); never checked below
    + b"\x50"  # POP (discard success)
    + b"\x60\x00\x60\x00\xa0"  # PUSH1 0 PUSH1 0 LOG0 -- zero-length log, still a receipt entry
    + b"\x00"  # STOP
)


def run_once(F, rule):
    state = F.st.State()
    for addr, code in ((PARENT, PARENT_CODE), (CHILD, CHILD_CODE)):
        F.set_account(state, F.Address(addr), F.Account(nonce=Uint(0), balance=U256(0), code=Bytes(code)))
    env = F.vm.BlockEnvironment(
        chain_id=U64(1), state=state, block_gas_limit=Uint(30_000_000), block_hashes=[],
        coinbase=F.Address(b"\x00" * 20), number=Uint(1), base_fee_per_gas=Uint(0), time=U256(0),
        prev_randao=Bytes32(b"\x00" * 32), excess_blob_gas=U64(0), parent_beacon_block_root=Bytes32(b"\x00" * 32))
    tx_env = F.vm.TransactionEnvironment(
        origin=F.Address(ORIGIN), gas_price=Uint(0), gas=Uint(200_000), access_list_addresses=set(),
        access_list_storage_keys=set(), transient_storage=F.st.TransientStorage(), blob_versioned_hashes=(),
        authorizations=(), index_in_block=Uint(0), tx_hash=Bytes32(b"\x11" * 32))
    message = F.vm.Message(
        block_env=env, tx_env=tx_env, caller=F.Address(ORIGIN), target=F.Address(PARENT),
        current_target=F.Address(PARENT), gas=Uint(200_000), value=U256(0), data=Bytes(b""),
        code_address=F.Address(PARENT), code=Bytes(PARENT_CODE), depth=Uint(0), should_transfer_value=True,
        is_static=False, accessed_addresses=set(), accessed_storage_keys=set(), disable_precompiles=False,
        parent_evm=None)
    interp = sys.modules[f"ethereum.forks.{F.name}.vm.interpreter"]
    run.R.reset(rule, set(), set())
    out = interp.process_message_call(message)
    return out, run.R.frames


def demo():
    F = run.fork("osaka")
    for rule, want_tx_ok, want_child_ok in (("control", True, True), ("A", True, False), ("B", True, True)):
        out, frames = run_once(F, rule)
        tx_ok = out.error is None
        child = next(f for f in frames if f["depth"] == 1)
        child_ok = child["error"] is None
        assert tx_ok == want_tx_ok, f"{rule}: tx ok={tx_ok}, want {want_tx_ok}"
        assert child_ok == want_child_ok, f"{rule}: child ok={child_ok}, want {want_child_ok}"
        assert (len(out.logs) == 1) == want_tx_ok, f"{rule}: {len(out.logs)} logs, tx_ok={tx_ok}"
        if rule == "A":
            assert child["error"] == "Revert", f"A: child error was {child['error']}, not Revert"
            # only the child's own PUSH20 (pushing the beneficiary) cost gas; SELFDESTRUCT itself,
            # reverting before it reads the stack or charges gas, added nothing (not its 5000+).
            gap = child["gas_in"] - child["gas_left"]
            assert gap == 3, f"A: child frame spent {gap} gas before reverting, want 3 (just the PUSH20)"
            assert int(out.gas_left) > 200_000 - CHILD_GAS // 2, \
                "A: far too little gas left -- looks like the child's gas was burned, not returned"
        print(f"{rule}: tx_ok={tx_ok} child_ok={child_ok} logs={len(out.logs)} gas_left={int(out.gas_left)}")
    print("OK")


if __name__ == "__main__":
    demo()
