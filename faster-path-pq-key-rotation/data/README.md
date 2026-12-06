# A year of duplicate code deployments on mainnet: method and data

The numbers of the section "Cost 4: copies stay priced by the byte" and of Figures 16 to 18 come from this folder.

- **Window:** blocks 23,811,000 to 26,438,999, 2,628,000 blocks, 16 November 2025 to 18 November 2026.
- **Run:** 6 December 2026, on the machine that holds a reth archive node, in one container limited to 8 GiB and
  6 CPUs. About 70 seconds on tables that were already there.

## What is counted

- **A creation** is a contract creation that left code: a creation transaction, or a `CREATE` or `CREATE2` inside
  any transaction. The list of creations is the public Xatu table `canonical_execution_contracts` (ethPandaOps),
  with the creations that table lacks read from the archive node (`trace_block`).
- **Every counted creation is confirmed by the node's own trace of its block**: the block's state diff shows the
  account written and existing afterwards. 24,112,801 rows left code and 23,971,596 are confirmed. The 141,205
  left out (0.59 %) are creations undone inside their own transaction (reverted, or created and destroyed at
  once): in a sample of 150, none has code at the end of its block. They sit at 30,912 addresses that are used
  again and again, and for 82 % of them the same address holds a confirmed creation later in the window, nearly
  always of the same code (`probe4.json`). 88 % of them carry code that is confirmed elsewhere, so counting them
  would leave the share of copies at 95.4 %.
- 375 confirmed rows share block and address with another one (an account created, destroyed and created again
  in one block). Each row is counted as a creation, though only the last one stayed.
- **Spot check:** 200 confirmed creations, drawn at random, were read back with `eth_getCode` at their block. All
  200 have the listed size and keccak hash.
- **A duplicate (a copy)** is a creation whose runtime code, byte for byte, was deployed earlier, at any block
  since genesis. "Deployed earlier" is the exact claim: the list of earlier codes is not filtered by the traces,
  and it includes code whose holders were destroyed since. Two codes that differ in one byte (an immutable, a
  constructor argument compiled in) are two codes, so this is a lower bound on "the same contract again".
- **The two most copied codes** are ERC-1167 minimal proxies of `0x0de8bf93da2f7eecb3d9169422413a9bef4ef628`
  (verified source name `CoinTool_App`, a batch minter for XEN) and of
  `0x0a252663dbcc0b073063d6420a40319e438cfa59` (`XENTorrent`, the XENFT contract): 10,990,024 and 3,168,441
  copies, 62 % of all copies together. The article calls them "two XEN minting tools". Their addresses and counts
  are in `probe.json`; the names come from the contracts' verified sources.

## Gas

Only the gas that pays for the code's bytes:

| Rule | Per copy |
|---|---|
| The window's own rule | 200 gas per byte of code |
| EIP-8037 (scheduled for Glamsterdam) | 1,530 gas per byte, plus 6 per 32-byte word |
| EIP-8298 `SETCODEFROM` | 12,200 gas with a cold source, 9,300 with a warm one, whatever the size |

A new account costs the same under every rule and is in none of the totals: 183,600 gas under EIP-8037. With it,
the year's copies would cost 8.9 trillion gas as deployed and 4.5 trillion adopted, a halving where the code alone
falls 17 times. The ETH figures in `results.json` multiply by each block's base fee and leave tips out. The
"64 KiB" rows assume that every copy of the window was a contract of 65,536 bytes, EIP-7954's limit. Nobody would
deploy those at these prices: the rows show a ceiling, not a forecast.

## Block access lists

An EIP-7928 list records the whole runtime code of every contract created in its block
(`CodeChange = [index, code]`). EIP-8298 adds a form that records a code hash instead
(`[index, b"", code_hash]`, about 37 bytes). The bytes that form would save are the size of each copy minus 34,
to within three bytes per copy (the code's own length prefix is left out). Figure 18 gives this
saving, not the size of the copied code: over the year the copied code is 3.07 GB (0.89 % of the lists' bytes)
and the saving 2.30 GB (0.67 %).

The size of the whole list is an **estimate**, since mainnet has no access lists yet. For each block it adds up
what the block touched (accounts, storage slots read, storage slots written, transactions; from the node's
traces), times a number of bytes per item, plus the code of the block's creations. The bytes per item are
calibrated on EIP-7928's own analysis of blocks 26,095,544 to 26,096,543
([bal_size_analysis_60m_2026_10.md](https://github.com/ethereum/EIPs/blob/master/assets/eip-7928/bal_size_analysis_60m_2026_10.md)):
95.7 per written slot, 29.6 per read slot, 22.3 per account, 38.9 per transaction and 1,783 per block. As a
check that the model was not fitted to, the EIP's earlier sample (blocks 23,991,474 to 23,992,473): the model
gives 112.4 KiB per block and the EIP measured 110.8. The model counts a slot once per block where the EIP's
analysis counts writes per transaction, which is why its bytes per written slot look high. Only means over 1,000
blocks were compared, so the error on a single block's list is not measured and the far percentiles (p99.9, the
maximum) carry it.

All sizes are raw RLP bytes. Copies inside one block compress well in transit, so the saving on the wire is
smaller than the raw saving.

## Files

| File | What |
|---|---|
| `dupcensus.py` | the pass: creations of the window, confirmation against the traces, duplicates, gas, the list model, percentiles |
| `results.json` | every number it produced, with the 25 most copied codes by count and by bytes |
| `size_hist.csv` | per code size: copies and first deployments |
| `probe.py`, `probe.json` | what the unconfirmed creations are; the contracts behind the most copied proxies |
| `probe2.py`, `probe2.json` | copies made by creation transactions, and the initcode those carried |
| `probe3.py`, `probe3.json` | the 400 most copied 45-byte codes, read from the node: 99.98 % of their copies are ERC-1167 minimal proxies |
| `probe4.py`, `probe4.json` | the unconfirmed rows by address, and the confirmed rows that share block and address |

`dupcensus.py` expects two inputs under `/scan` and `/hc`: the creations table as parquet files of 1,000 blocks
(address, block, runtime code hash, code size, initcode size), and per-block state-access rows and block
summaries traced from an archive node. Neither is in this repository (about 3 GB and 500 GB).

## Limits

- The duplicate counts, bytes and gas are exact for the tables used. The access-list sizes are a calibrated
  estimate.
- EIP-7702 delegation indicators are code changes in a list too. They are not creations and are not counted as
  copies.
- The what-if totals keep the window's deployments as they were. At EIP-8037's price many of them would not have
  happened.
