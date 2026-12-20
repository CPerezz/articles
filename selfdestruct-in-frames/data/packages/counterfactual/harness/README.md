# Counterfactual SELFDESTRUCT replay

Re-executes a real mainnet transaction on its exact pre-state three times — control (today's mainnet rules),
A (EIP-8141 #12946: SELFDESTRUCT reverts the current frame, any depth, before the stack is read or gas is
charged), B (SENDALL: move the whole balance to the beneficiary and halt with today's gas, never delete) —
and reports what changes.

Treats every (legacy) transaction as if its call tree ran inside a frame transaction: see
`../REPORT.md` "Limits" for what that does and does not establish.

## Setup

One-time: an EELS checkout with its own venv. From this repo's `plan/context.md`, EELS already has a
mainnet-aligned branch; this harness pins `upstream/mainnet` in its own `ovnfs` checkout so it never moves
under you:

```sh
cd ~/dev/execution-specs && git fetch upstream mainnet
# (done once, already at ~/checkouts/cf-eels, pinned to the commit in any result's `pins.eels`)
cd ~/checkouts/cf-eels && uv sync --no-dev
```

Everything below assumes `CF_EELS=~/checkouts/cf-eels` (the default) and runs with that venv's Python.

## Run one hash

```sh
~/checkouts/cf-eels/.venv/bin/python run.py 0x62c83f3dc189b46745dcd6459630222c1f50b13ddce4de5e979d467ec6ff4573
```

Prints one JSON object to stdout: `hash`, `block`, `fork`, `pins` (block, EELS commit, RPC endpoint),
`control_match`, `outcome_A`, `outcome_B`, `details`.

## Run a TSV of hashes

```sh
~/checkouts/cf-eels/.venv/bin/python run.py --tsv targets.tsv --out ../results.jsonl -j 4
```

`targets.tsv`: columns `tx_hash`, `cluster`, `reason` (header optional, extra columns ignored). `--out`
appends one JSON line per transaction and skips hashes already in that file, so a run can be stopped and
resumed. `-j` is clamped to 4 processes (the archive node allows at most 4 requests in flight; each worker
holds one). A transaction that raises (RPC error, unsupported transaction type, non-convergent missing
state) still produces a line, with `outcome_A`/`outcome_B` = `"error"` and the exception in `details.error`.

## The check

```sh
./check.sh
```

Runs control only on three seeds (an existing contract, a transaction with sixteen proxy SELFDESTRUCTs, a
contract created and destroyed by a factory) and exits 1 if any receipt or state diff differs from the
chain's own, or if a run that should hit SELFDESTRUCT didn't.

## What each outcome means

- **control_match**: `true` when the control run's status, gasUsed and logs equal the real receipt, and its
  state diff equals `debug_traceTransaction`'s `prestateTracer` (`diffMode: true`). `false` (with
  `details.control_mismatch` listing what differed) means the transaction is excluded; `outcome_A`/`outcome_B`
  are then `"excluded"` with the reason in `details.excluded`.
- **unchanged**: the rule produces the same status, logs and balances/storage/code as control (after
  removing each run's own gas fee from the sender and miner, so runs that spend different gas still compare
  on effect). `details` carries `selfdestructs` (how many SELFDESTRUCTs ran) and `gas_delta`.
- **tx_reverts**: control succeeded, the rule's whole transaction fails — no effect on state but the sender
  still pays gas and the nonce still increments. `details.gas_used`/`gas_delta` give what was spent before
  the revert; `details.failed_calls` lists every call frame that newly failed under the rule (control's own
  pre-existing failures are excluded).
- **diverges**: the transaction still succeeds but does something else. `details` adds: `logs_lost`/`logs_new`
  (events present under one run and not the other), `balances` (every address whose post-fee balance
  differs, with the delta: positive means it ends up with more under the rule than under control — it
  gains; negative — it loses), `storage` (changed slots), `only_in_control`/`only_in_rule` (accounts that
  exist under one run and not the other, each summarised by balance/nonce/code size/storage slots), and
  `token_deltas` (net ERC-20 Transfer amount per token and holder, rule minus control, decoded from the
  logs — so a swept balance that moves to a different holder under the rule shows there).
- **persists** (rule B only): identical to control except that some accounts control deletes are no longer
  deleted. `details.persisting` lists each one with its balance, nonce, code size and storage-slot count — a
  zero code size is common: when a contract's constructor itself calls SELFDESTRUCT, it halts before any
  `RETURN`, so the account never had runtime code to keep.

Every `details.<rule>` also carries `seconds` (EELS wall time for that run alone). A result whose state read
something the pre-state lacked carries `details.parent_block_reads`: the missing account/slot was fetched
at the parent block and the run repeated; this can read state from earlier transactions in the same block,
not necessarily the exact pre-transaction state (see `../REPORT.md`).

## Call-tree evidence and the synthetic test

`trace.py <hash> <rule>` prints the call tree for one transaction under one rule, with each frame's
gas in/out and, for the frame that ran SELFDESTRUCT, the gas at that exact point (unchanged under A:
proof it charges nothing before reverting) and the caller's own next few opcodes after the call
returns (its revert-handling code, not a gas-exhaustion halt). Heavier than the bulk path (it
disassembles and tracks gas per call), so it's reporting-only, never run over a whole TSV.

`test_frame_revert.py` is a no-RPC synthetic check: a parent contract calls a child that immediately
SELFDESTRUCTs, ignores the result, then logs and stops. It asserts control/A/B all classify this the
way `run.classify` expects, and specifically that under A the child's own frame spends only its
`PUSH20` (3 gas) before reverting and the overall transaction still succeeds with more gas left over
than control -- the unused gas returned to the caller, not burned. Part of `check.sh`.

## How it works

`run.py` fetches, per transaction: the raw transaction, header, receipt, and `prestateTracer` (plain and
`diffMode`) from the archive node — one request type at a time, cached per hash under `../cache/` so a rerun
costs no RPC. It builds an EELS `State` from the plain prestate, derives `BlockEnvironment` from the header,
decodes the raw transaction, then runs `ethereum.forks.<osaka-or-bpo>.fork.process_transaction` three times
(control / A / B) against independent copies of that state. `A` and `B` are two bodies substituted for
`vm.instructions.system.selfdestruct` at import time — control calls the fork's own, unpatched. State reads
and writes are intercepted to record any account or storage slot read that is in neither the known
pre-state nor already written in this run (and not an account created in this run, which EELS tracks itself
via `state.created_accounts`); if any run has such a read, every missing item is fetched at the parent
block and all three runs repeat, up to ten rounds.
