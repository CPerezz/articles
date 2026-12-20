# Gas ladder and replacement matrix (work package 9, Q3 c and d)

Four patterns, each a real mainnet transaction picked at its cluster's median real-receipt gas
(panda/Xatu, window `plan/context.md`'s blocks 24,031,780-26,649,505, or the narrower sub-ranges
noted per query below), replayed through EELS to see what it would cost under Amsterdam's
EIP-8037 state gas, with ethereum/EIPs#12892's refill, and hand-computed under EIP-8360's TCREATE;
plus two alternatives (a persistent forwarder, a plain CALL) measured on the live archive node.

## Patterns and their representative transactions

| Pattern | Representative tx | Block | Query |
|---|---|---|---|
| builder-push | `0x2e29c80bd6816c725fb83cc1a1bdf14dc34fd21223ea4dccbec027a0f3184856` | 26,649,502 | context.md probe 3 (median 29,022 gas, n=23,655, blocks 26,629,505-26,649,505) |
| coinsbuy-eth | `0x30817bfc0119d52958d186b7fbd97f0e2f8b21a3a69363fd9c9cc4606b1e87f8` | 26,634,596 | `q_sweeper.sql` minus the USDT-transfer subquery (n=22,468, median 72,826, blocks 26,149,505-26,649,505) |
| coinsbuy-usdt | `0x8fe3ce39e233151e349d99ccbfa1ad77e5883ea9080a1b6b969f78fc33bb1bf3` | 26,633,762 | `q_sweeper.sql` with the USDT-transfer subquery (n=35,536, median 97,919, same window) |
| oneshot-4recip | `0xfc59a7bf6f50a630db892d8ffca0b04b3386c2339b2e9b396a1b3a335204fc82` | 25,627,560 | `q_oneshot.sql` (n=14,919 of 146,078 for this init-code prefix, median/modal 80,233, blocks 24,031,780-26,649,505) |
| xen-claim | `0x8fb25aadaeb569f4f38ffdbdcf4cbeb49a7c09cfa0def88163529e3dbec66210` | 26,265,748 | `q_xen.sql` (n=11,074, median 10,503,408, blocks 26,149,505-26,649,505) |

The Sweeper factory `0xbccfef37a529c1e9244b5c63ddb6cc5ee74938bb` named in the assignment has only
8 transactions in the whole year window (all ETH-only, median 47,838 gas, `q_sweeper.sql`'s
`0xbccfef37…` branch) -- too low volume for a stable median, so the ladder uses Coinsbuy
(`0x7c5a71c9…`, 58,004-93,540 txs/window depending on range) for both the ETH and USDT rows.
A plain `grep -v '^--'` strips the leading SQL comment before piping a `.sql` file to panda
(`panda clickhouse query-raw clickhouse-raw "$(grep -v '^--' q_sweeper.sql)"`), since panda's CLI
parser treats a `--` line as an unknown flag.

## Pins

- Archive node: `http://reth.dappnode:8545` (reth 2.10.1, read at the block shown per row, or
  `latest`/the block's parent for the state-override probes -- noted per probe below).
- EELS worktrees (both made for this package, `git worktree add --detach`, never touch the main
  checkout's branch):
  - `~/dev/execution-specs-sdgas-wt` (`upstream/forks/amsterdam` at `168980009`, 2026-10-06):
    `src/ethereum/forks/amsterdam/fork.py` and `vm/interpreter.py` carry a small, env-gated port
    of PR #4555's refill (`EIP8555=1` turns it on; `0` or unset reproduces vanilla EIP-8037). The
    port is a straight copy of `milonite/execution-specs@368528516`'s `selfdestruct_state_gas_refill`
    (that branch itself is `forks/bogota`, not `forks/amsterdam`; `forks/bogota` here is at
    `c4307b98f4f2f4cac86deb77724c47e263bab867`, `milonite`'s refill commit is 259 commits ahead of
    it on `forks/bogota`, so it was ported rather than merged).
  - `~/dev/execution-specs-sdgas-wt2`/`-sdrefill-wt` not used in the end; the port above lives in
    the same worktree as the Amsterdam reproduction to keep one venv.
- Osaka fork of the same checkout (same `src/ethereum/forks/osaka`) is "today": the fork actually
  live on mainnet as of 2026-12-18 (Amsterdam activates 2027-01-26).

## Commands

```sh
# gas/receipts: real-receipt medians (panda; strip the leading SQL comment first)
panda clickhouse query-raw clickhouse-raw "$(grep -v '^--' gas/q_sweeper.sql)"
panda clickhouse query-raw clickhouse-raw "$(grep -v '^--' gas/q_oneshot.sql)"
panda clickhouse query-raw clickhouse-raw "$(grep -v '^--' gas/q_xen.sql)"

# gas/ladder "today" and "Amsterdam"/"refill" columns: replay a real tx through EELS
cd ~/dev/execution-specs-sdgas-wt
EELS_FORK=osaka                       uv run python3 gas/eels_run.py <tx_hash>   # today, capped at the real gas_limit
EELS_FORK=amsterdam UNCAPPED_GAS=1     uv run python3 gas/eels_run.py <tx_hash>   # Amsterdam, vanilla EIP-8037
EELS_FORK=amsterdam UNCAPPED_GAS=1 EIP8555=1 uv run python3 gas/eels_run.py <tx_hash>  # + the #12892 refill
# UNCAPPED_GAS replaces the real tx's gas_limit (sized for today's cost) with 30,000,000 and
# bypasses signature recovery (the new gas_limit invalidates the old ECDSA signature) so a
# repriced fork's real cost is visible instead of an artifact of today's gas estimate running out.

# gas/pr12892_results.jsonl: reproduce PR #12892's 58,036 / 215,636 / 32,036 from the EELS
# reference test's OWN fixture (not the PR's own numbers, not re-derived by hand)
cd ~/dev/execution-specs-sdgas-wt
uv run fill tests/amsterdam/eip8037_state_creation_gas_cost_increase/test_state_gas_selfdestruct.py \
  -k "no_storage and CREATE2" --fork Amsterdam -q   # generates the fixture JSON this reads
FX=fixtures/blockchain_tests/for_amsterdam/amsterdam/eip8037_state_creation_gas_cost_increase/state_gas_selfdestruct/create_selfdestruct_no_refund_account_and_storage.json
KEY='tests/amsterdam/eip8037_state_creation_gas_cost_increase/test_state_gas_selfdestruct.py::test_create_selfdestruct_no_refund_account_and_storage[fork_Amsterdam-create_opcode_CREATE2-blockchain_test-no_storage]'
EELS_FORK=osaka              uv run python3 gas/pr12892_repro.py "$FX" "$KEY"   # -> 58,036
EELS_FORK=amsterdam          uv run python3 gas/pr12892_repro.py "$FX" "$KEY"   # -> 215,636
EELS_FORK=amsterdam EIP8555=1 uv run python3 gas/pr12892_repro.py "$FX" "$KEY"   # -> 32,036

# gas/ladder "persistent forwarder"/"plain CALL": state-override probes on the archive node
# (debug_traceCall + stateOverrides; see gas/ladder.tsv's notes column for the exact override
# per pattern -- the forwarder's own init code placed as "code" at a chosen address, plus
# whatever balance/token-storage slot it reads, reused from the real transaction's own
# prestateTracer diff where a slot number is needed, e.g. USDT's balance mapping slot)
```

## TCREATE (EIP-8360), hand-computed

EIP-8360's own gas-accounting section (`pinned/eip-8360-master-c97a3d15.md`) prices `TCREATE`
against `CREATE2` as it runs once EIP-8037/EIP-8038 are live (its own constants, `CPSB=1530`,
`STATE_BYTES_PER_NEW_ACCOUNT=120`, are literally EIP-8037's): `TCREATE` pays the same execution
gas as `CREATE2` plus `BASE_OPCODE_COST` (100), and is never charged the state-gas account-creation
charge (`STATE_BYTES_PER_NEW_ACCOUNT*CPSB`=183,600) or the EIP-8037 code-deposit state gas for the
account it creates. For the four patterns here, every child self-destructs inside its own
constructor before ever depositing runtime code, so the code-deposit term is zero and the formula
reduces to:

```
TCREATE_gas = Amsterdam_vanilla_gas_used + BASE_OPCODE_COST(100) - state_gas_used
```

where `Amsterdam_vanilla_gas_used` and `state_gas_used` are the measured (not hand-computed)
`amsterdam_gas` column and the EELS run's own `block_state_gas_used`, both from `eels_results.jsonl`.
Per pattern (`NA` where there is no `CREATE*` in the flow at all: builder-push, xen-claim):

- coinsbuy-eth: 47,426 + 100 - 0 = **47,526** (sampled forwarder address was reused; Amsterdam
  already charges it nothing extra, so TCREATE's own +100 makes it marginally worse here)
- coinsbuy-usdt: 263,982 + 100 - 183,600 = **80,482**
- oneshot-4recip: 237,533 + 100 - 183,600 = **54,033**

## Acceptance

`python3 check.py` (no network access; reads `ladder.tsv`, `replacements.tsv`,
`pr12892_results.jsonl` and this file):

- **today-within-1pct**: every `today_eels_gas` exactly equals its `today_receipt_gas` (EELS
  replaying the real transaction's own prestate, as `osaka`, reproduces the real receipt exactly,
  not just within 1%).
- **pr12892-reproduced**: 58,036 / 215,636 / 32,036 reproduced exactly from the EELS test's own
  fixture (`gas/pr12892_repro.py`), not quoted from the PR body.
- **tcreate-formula**: every `tcreate_gas` value in `ladder.tsv` is marked "hand-computed" and the
  formula above appears in this file.
- **readme-commands-pins**: this file names its commands and pins.

## What is not fully explained

The xen-claim representative transaction reverts under vanilla Amsterdam (`EELS_FORK=amsterdam
UNCAPPED_GAS=1`) even with a 30,000,000 gas grant and a funded sender -- `state_gas_used=0`
throughout, so it is not a state-gas effect, and it reverts identically with or without the
`#12892` refill. Root cause not confirmed: XEN Torrent's claim loop likely forwards a small, fixed
gas stipend per reused-proxy call (consistent with the ~3,660,360 gas actually consumed before the
revert, well short of the 10,503,408 today's version needs for the same loop), and one of
Amsterdam's other bundled repricings (EIP-2780's lower intrinsic cost, or EIP-8038's access-cost
changes) plausibly pushes one of those fixed-stipend inner calls just out of budget partway
through. Flagged for the lead's own trace; out of this package's scope (a gas ladder, not a
rule-compliance audit).
