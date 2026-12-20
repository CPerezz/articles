"""Q5 (c): what SENDALL (rules B, D) would leave behind at a create-and-destroy address, per deletion cluster
(keyed by init-code hash `iph`, same key as clusters/ip_clusters.tsv).

Code bytes, nonce and balance come free from reuse/pairs.parquet (nonce is always 1: EIP-161/6780 bump the
creating account's nonce to 1 on CREATE, and nothing resets it without a deletion; balance is always 0, since
today's SELFDESTRUCT already moves every wei out in the same transaction a SENDALL rule would too). Storage
slots written is not in pairs.parquet (that query never touched storage_diffs, to keep it light): one GROUP BY
per quarter, server-side, re-deriving the same create/destroy pairs and joining canonical_execution_storage_diffs,
grouped by iph (no raw diff rows leave ClickHouse).
Usage: uv run --with duckdb python3 residue.py"""
import json
import os
import sys

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "clusters"))
from sdlib import Q  # noqa: E402

CANCUN, LAST = 19426587, 26649505
# toYear(block_date_time) boundaries (panda clickhouse query, canonical_execution_block, run once): a block
# falls in year Y when block_number is between YEAR_BOUNDS[Y][0] and YEAR_BOUNDS[Y][1] inclusive. One query per
# year keeps each chunk's GROUP BY labelled by year for free, and matches "slots added per year" directly.
YEAR_BOUNDS = {2024: (19426587, 21525890), 2025: (21525891, 24136052), 2026: (24136053, 26649505)}
SLOTS_SQL = """
WITH s AS (SELECT DISTINCT block_number, transaction_hash, internal_index, action_from FROM canonical_execution_traces
    WHERE meta_network_name='mainnet' AND block_number BETWEEN {lo} AND {hi} AND action_type='suicide'),
c AS (SELECT transaction_hash, result_address, any(toString(cityHash64(substring(ifNull(action_init,''),1,402)))) iph
    FROM canonical_execution_traces WHERE meta_network_name='mainnet' AND block_number BETWEEN {lo} AND {hi}
    AND action_type='create' AND result_address IS NOT NULL
    AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s) GROUP BY transaction_hash, result_address),
sd AS (SELECT DISTINCT transaction_hash, address, slot FROM canonical_execution_storage_diffs
    WHERE meta_network_name='mainnet' AND block_number BETWEEN {lo} AND {hi}
    AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s))
SELECT c.iph iph, count() n_slot_writes, uniqExact(sd.transaction_hash, sd.address) n_addr_with_storage
FROM s GLOBAL INNER JOIN c ON s.transaction_hash=c.transaction_hash AND s.action_from=c.result_address
GLOBAL INNER JOIN sd ON sd.transaction_hash=s.transaction_hash AND sd.address=s.action_from
GROUP BY iph
"""


def fetch_slots():
    """{year: {iph: [n_slot_writes, n_addr_with_storage]}}, one query per year, cached to disk."""
    out = os.path.join(HERE, "residue_slots.json")
    if os.path.exists(out):
        return json.load(open(out))
    by_year = {}
    for y, (lo, hi) in YEAR_BOUNDS.items():
        d = Q(SLOTS_SQL.format(lo=lo, hi=hi), timeout=240)
        agg = {}
        for iph, n, naddr in d["rows"]:
            a = agg.setdefault(iph, [0, 0])
            a[0] += int(n)
            a[1] += int(naddr)
        by_year[str(y)] = agg
        print(y, len(d["rows"]), flush=True)
    json.dump(by_year, open(out, "w"))
    return by_year


def main():
    by_year = fetch_slots()  # {year: {iph: [n_slot_writes, n_addr_with_storage]}}
    slots_total = {}
    for agg in by_year.values():
        for iph, (n, naddr) in agg.items():
            a = slots_total.setdefault(iph, [0, 0])
            a[0] += n
            a[1] += naddr
    con = duckdb.connect()
    con.execute(f"""
        CREATE TEMP TABLE clusters AS
        SELECT iph, count(DISTINCT addr) n_accounts, count() n_sweeps, min(clen) min_clen, max(clen) max_clen,
          avg(clen) avg_clen, count(DISTINCT ch) n_code_hashes, min(b) first_block, max(b) last_block,
          any_value(tx) example_tx, any_value(addr) example_addr
        FROM '{os.path.join(HERE, "pairs.parquet")}'
        GROUP BY iph
    """)
    rows = con.execute("SELECT * FROM clusters ORDER BY n_accounts DESC").fetchall()
    cols = [d[0] for d in con.execute("SELECT * FROM clusters LIMIT 0").description]
    with open(os.path.join(HERE, "residue.tsv"), "w") as f:
        f.write("\t".join(cols) + "\tn_slot_writes\tn_addr_with_storage\tcode_empty\n")
        for r in rows:
            iph = r[cols.index("iph")]
            n_slot, n_addr_sd = slots_total.get(iph, [0, 0])
            max_clen = r[cols.index("max_clen")]
            f.write("\t".join(str(x) for x in r) + f"\t{n_slot}\t{n_addr_sd}\t{int(max_clen == 0)}\n")

    # accounts, code bytes and slots added per year (today, rule T: every one of these is destroyed again in
    # the same transaction, so "added" also equals "destroyed" for this family; residue is what B/D keep instead)
    case = " ".join(f"WHEN b BETWEEN {lo} AND {hi} THEN {y}" for y, (lo, hi) in YEAR_BOUNDS.items())
    yearly = con.execute(f"""
        SELECT (CASE {case} END) yr, count(DISTINCT addr) n_accounts, sum(clen) code_bytes,
          count() n_sweeps
        FROM '{os.path.join(HERE, "pairs.parquet")}'
        GROUP BY yr ORDER BY yr
    """).fetchall()
    with open(os.path.join(HERE, "residue_yearly.tsv"), "w") as f:
        f.write("year\tn_accounts\tcode_bytes\tn_sweeps\tn_slot_writes\n")
        for yr, n_accounts, code_bytes, n_sweeps in yearly:
            n_slot_yr = sum(n for n, _ in by_year.get(str(yr), {}).values())
            f.write(f"{yr}\t{n_accounts}\t{code_bytes}\t{n_sweeps}\t{n_slot_yr}\n")
    print(f"{len(rows)} clusters written to residue.tsv, {len(yearly)} years written to residue_yearly.tsv")


if __name__ == "__main__":
    main()
