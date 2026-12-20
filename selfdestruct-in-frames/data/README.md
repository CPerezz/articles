# Data for "Who still needs SELFDESTRUCT?"

Every number in the post comes from a file in this folder. The window is mainnet blocks 24,031,780 to 26,649,505
(2025-12-17 10:37 UTC to 2026-12-17 10:37 UTC). Sources: ethPandaOps' Xatu ClickHouse tables (read through the `panda`
CLI), an archive node (reth 2.10.1) for code, traces and simulations, and EELS (ethereum/execution-specs) for the
replays. Counts are over distinct rows: Xatu's tables repeat some rows.

## Tables

| File | What | Made by |
|---|---|---|
| `summary_stats.json` | Executions, transactions, senders, ETH, depth, beneficiary kinds, transaction types, by use group | `scripts/summary_stats.py` over the feature table (one row per execution, `packages/base/`) |
| `fam.tsv`, `fam_daily.tsv`, `txcount.tsv` | The five use groups of `joined.sql`; daily series; all transactions per month | `joined.sql` (Xatu) |
| `replay_matrix.tsv` | The replay test under each rule and route: outcome, test id, log file | `packages/replay-verification/run.sh`, patches in `packages/replay-verification/patches/` |
| `counterfactual_outcomes.tsv`, `counterfactual_results.jsonl` | 690 real transactions re-executed in EELS (Osaka) unchanged, with SELFDESTRUCT reverting (rule A) and as SENDALL (rule B) | `packages/counterfactual/harness/` |
| `payability_split.json`, `proposer_classes.tsv` | Every SELFDESTRUCT payment replayed as a value CALL from the same contract at the block before; every proposer fee recipient tested with a CALL from the builders' forwarder | `scripts/payability_split.py`, `packages/payability/` |
| `reuse_summary.json`, `recreation_by_operator.tsv`, `residue_yearly.tsv`, `rule_ce.tsv` | Addresses created, destroyed and created again; what SENDALL would leave; simulations of a second creation; counts for per-frame EIP-6780 and for never deleting the sender | `packages/reuse/` |
| `gas_ladder.tsv`, `gas_replacements.tsv` | Gas of four patterns today, under EIP-8037, with EIPs#12892's refill, with TCREATE (by hand), with a persistent contract, with a plain transfer | `packages/gas/` |
| `builder_contracts.tsv`, `builder_gas.tsv`, `builder_recipient_classes.tsv` | The three payment forwarders, their gas, and the 2,000 largest recipients by kind | `packages/builders/` |
| `eth_usd_kraken_daily.tsv` | ETH/USD daily close (Kraken) | Kraken public OHLC |
| `completeness.md` | Xatu's SELFDESTRUCT rows against the node's own traces on 9,454 blocks: no difference | `packages/base/complete.py` |

`derive.py` rebuilds every table above from the study's working folders (`STUDY=... uv run --with duckdb python
derive.py`); `sql/` holds the queries that cluster the uses.

## What is left out
- The flash-loan round trips (ETH pushed into contracts and taken back in the same transaction, 75,351 ETH gross)
  are counted in the totals and left out of the per-transaction results here; they are not demand for the opcode.
- Which operators let anyone start a sweep (15 of 56) is not listed: under SENDALL a stranger could use it to break
  their deposit addresses, so the operators should hear it first.
- Contracts that would behave differently under the revert because they tolerate a failed SELFDESTRUCT (such as
  builds of the older Solady versions the post mentions) are not listed, for the same reason.

## Pins
- EIP-8141 at ethereum/EIPs `c97a3d15` (with #12946); PRs #12898, #12951, #12823, #12892 as of 2026-12-17.
- EELS `forks/bogota` at `125048f8fdac4439621b294bb935c43d5dc1784f`; execution-specs#4199 at `953d0558b6`; the
  counterfactual harness on an Osaka EELS checkout at `7b8124a7`.
- consensus-specs `gloas` at `ce7e716e50f4337cd40038257d9517ed2bd9b950` for the ePBS payment path.
- The dormant-value census (ENS deeds) at block 26,438,999; everything else at block 26,649,505 or the block of
  each transaction.
