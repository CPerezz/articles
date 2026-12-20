# Completeness check (Q1, reduced scope)

Script: `complete.py` (raw per-block results in `holes.json`). Compares the node's
`debug_traceBlockByNumber` (callTracer) multiset of SELFDESTRUCTs — `(tx_hash, contract, beneficiary, wei)` — against
`base/exec.parquet`'s rows for the same blocks, over the window (blocks 24,031,780 to 26,649,505).

## Blocks checked: 9,454

- **2,000 blocks** picked uniformly at random from the window (seed `20261218`, see `complete.py`).
- **Every block of one random day**: blocks 24,186,242 to 24,193,397 (7,156 blocks, 2026-01-xx by the
  window's calendar), picked by drawing one random block inside the window and taking its calendar day's full
  block range from `canonical_execution_block`.
- **310 candidate hole blocks**: every block of the window's overlap with the documented fine-hole stretch
  (blocks 24,031,780 to 24,695,890, `wiki/xatu-public-tables-holes.md`) that has zero rows in
  `canonical_execution_transaction` (found with one panda query: an anti-join of the window's blocks against
  that table's distinct `block_number`s). A block with zero transaction rows and no `canonical_execution_traces`
  rows either is a candidate the known fine holes would produce; the node settles each one.

## Result: 0 differences

Every one of the 9,454 blocks' SELFDESTRUCT multiset from the node agreed exactly with `exec.parquet`'s rows for
that block: same transactions, same self-destructing contracts, same beneficiaries, same values, down to the
wei. None of the 310 candidate-hole blocks actually held a SELFDESTRUCT the extraction missed (the published
fine holes recorded in `wiki/xatu-public-tables-holes.md` affect `canonical_execution_contracts`,
`canonical_execution_transaction` and `canonical_execution_nonce_diffs`, not `canonical_execution_traces`, which is
what this study reads; this result confirms that for the window's SELFDESTRUCT traces specifically).

## What this does and does not establish

- **Covers**: the 9,454 blocks above, chosen to catch a uniformly scattered loss (random sample), a loss
  confined to one stretch of time (the full day), and the specific stretch where other tables are known to
  lose rows (candidate holes). All three came back clean.
- **Does not cover**: the remaining ~2,632,000 blocks of the window outside this sample. A hole confined to a
  narrow stretch elsewhere in the window, not flagged by the candidate-hole test (which only looked at the
  24,031,780–24,695,890 overlap), would not be caught by a 2,000-block uniform sample unless it were wide
  enough (a run of ~1,300 consecutive blocks has roughly 50% odds of hitting at least one random sample point;
  anything much narrower likely slips through, per the plan's own caveat on sampling).
- **Pitfall noted in the plan, applied**: parity traces (what `canonical_execution_traces` and this study's
  extraction read) keep the SELFDESTRUCTs of reverted sub-calls; `callTracer` reports them under a frame carrying
  `error`. The comparison here walks every `SELFDESTRUCT`-typed call frame regardless of its ancestors' error
  state, matching the traces table's own behaviour (confirmed by the 0-difference result: a mismatch from this
  effect would have shown up as a count difference, and none did).

## Re-derived totals (acceptance check)

The window's total re-derived from `exec.parquet` equals 5,471,675 executions in 2,057,941 transactions, matching
`data/year_total.tsv` and `data/tx_summary.tsv` (checked by `check.py`).
