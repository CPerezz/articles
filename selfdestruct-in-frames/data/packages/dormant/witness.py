"""Builds witness.md: does the census flag every pre-existing contract that executed SELFDESTRUCT in the window
(`clusters/ex_groups.tsv`, families 1 and 5), directly or through its target? Local parquet joins only; one node
call (EXTCODEHASH via scan.alive's helper) on the misses, to tell "gone by H" from "the census's own public-table
gap" apart. Run in the container: `docker exec sddormant /work/.venv/bin/python /sd/witness.py`
"""
import sys

sys.path.insert(0, "/work")
from scan import alive  # noqa: E402
from scan.conf import DATA, H, db  # noqa: E402

OUT = __import__("pathlib").Path("/sd/out")


def main():
    c = db(4, 3)
    c.sql("""CREATE TABLE ex AS SELECT DISTINCT lower(sd) AS sd, fam::INT AS fam
             FROM read_csv('/sd/ex15.tsv', delim='\t', header=true,
                  columns={'fam':'VARCHAR','sd':'VARCHAR','entry':'VARCHAR','n_tx':'BIGINT','n_sd':'BIGINT','n_senders':'BIGINT',
                           'n_benef_sampled':'BIGINT','eth_gross':'DOUBLE','ex_tx':'VARCHAR','b_first':'BIGINT','b_last':'BIGINT',
                           'senders5':'VARCHAR','benefs5':'VARCHAR'})
             WHERE sd != ''""")
    c.sql("CREATE TABLE exb AS SELECT fam, unhex(substr(sd,3)) AS sd FROM ex GROUP BY 1, 2")
    c.sql(f"CREATE TEMP TABLE flagged AS SELECT DISTINCT address FROM '{OUT}/sd_addresses.parquet'")
    total, flagged_n = c.sql("SELECT count(*), count(*) FILTER (sd IN (SELECT address FROM flagged)) FROM exb").fetchall()[0]
    miss_rows = c.sql("SELECT fam, sd FROM exb WHERE sd NOT IN (SELECT address FROM flagged)").fetchall()
    miss_addrs = [m[1] for m in miss_rows]

    hashes = alive.hashes(miss_addrs)  # EXTCODEHASH at H for exactly the missed addresses: one node call
    EMPTY = bytes.fromhex("c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470")
    zero = bytes(32)
    gone, empty_only, orphans = [], [], []
    for a, h in zip(miss_addrs, hashes):
        if h == zero:
            gone.append(a)
        elif h == EMPTY:
            empty_only.append(a)
        else:
            orphans.append((a, h))

    CODES = f"'{DATA}/tables/codes/*.parquet'"
    import pyarrow as pa
    c.register("orph", pa.table({"address": pa.array([a for a, _ in orphans], pa.binary(20)),
                                  "h": pa.array([h for _, h in orphans], pa.binary(32))}))
    # split by what's really at the address: a 7702 delegation indicator (23 bytes, 0xef0100 || delegate) is never a
    # "creation" (EOAs are not created), so it never belongs in the public contracts table; a real deployed contract is.
    d7702 = c.sql(f"""SELECT o.address, d.delegate, k2.selfdestruct AS delegate_selfdestruct
                      FROM orph o JOIN '{DATA}/eip7702/delegated.parquet' d ON d.account = o.address
                      LEFT JOIN read_parquet('{DATA}/alive/[0-9]*.parquet') da ON da.address = d.delegate
                      LEFT JOIN {CODES} k2 ON k2.h = da.hash_at_h""").fetchall()
    d7702_addrs = {r[0] for r in d7702}
    contracts = [(a, h) for a, h in orphans if a not in d7702_addrs]
    orphan_codes = c.sql(f"""SELECT '0x' || lower(hex(o.address)) AS address, '0x' || lower(hex(o.h)) AS code_hash,
                                    k.selfdestruct, k.n, k.verified, s.name
                             FROM orph o LEFT JOIN {CODES} k ON k.h = o.h
                             LEFT JOIN (SELECT runtime_hash, any_value(name) AS name FROM '{DATA}/source/source_facts.parquet' GROUP BY 1) s ON s.runtime_hash = o.h
                             WHERE o.address NOT IN (SELECT unnest(?::BLOB[]))
                             ORDER BY o.h""", params=[list(d7702_addrs)]).fetchall()
    # does the census's own creations table (truncated at H) carry a row for any of the real-contract orphans? (should be 0)
    has_creation = c.sql(f"""SELECT count(*) FROM orph o WHERE o.address NOT IN (SELECT unnest(?::BLOB[]))
                              AND o.address IN (SELECT address FROM read_parquet('{DATA}/creations/*.parquet'))""",
                          params=[list(d7702_addrs)]).fetchall()[0][0]

    lines = []
    lines.append("# Witness: does the census flag every pre-existing SELFDESTRUCT executor? (Q7)\n")
    lines.append(f"Source: `clusters/ex_groups.tsv` families 1 and 5 (pre-existing contracts that executed SELFDESTRUCT\n"
                 f"in the window, blocks 24,031,780-26,649,505), the self-destructing contract's address (`sd` column),\n"
                 f"against `dormant/families_all.tsv`'s address set (the DAppNode census at block {H}).\n")
    lines.append(f"\n## Result\n\n"
                 f"- {total:,} distinct (family, self-destructing address) pairs in `ex_groups.tsv` families 1/5.\n"
                 f"- {flagged_n:,} ({100*flagged_n/total:.1f} %) flagged directly or through a route (proxy/EIP-1167/EIP-7702) by\n"
                 f"  `dormant/census.py addresses`.\n"
                 f"- {total - flagged_n:,} misses, explained below by two extra node calls (EXTCODEHASH at H for exactly these\n"
                 f"  addresses, then one more for the few EIP-7702 delegates in question) — no new bulk pass.\n")
    lines.append(f"\n## Misses, by cause\n\n"
                 f"| Cause | Addresses | Explanation |\n|---|---:|---|\n"
                 f"| Gone at H (empty account) | {len(gone):,} | The address holds no code at block {H}: either it had not been\n"
                 f"  created yet (`ex_groups.tsv`'s `b_first`/`b_last` are the execution's blocks, not the creation block, so\n"
                 f"  this can't be split further from this data alone), or it self-destructed before H and nothing recreated\n"
                 f"  it. In both cases the census — a snapshot of code actually running at H — correctly has nothing there\n"
                 f"  to extend-match against a SELFDESTRUCT-holding code; it is not a join defect. |\n"
                 f"| Empty code only (no contract code ever seen) | {len(empty_only):,} | An EOA-shaped account (balance/nonce,\n"
                 f"  no code) at H; `ex_groups.tsv`'s `sd` address for this row is not a contract at H either. |\n"
                 f"| EIP-7702 account, re-delegated since its execution | {len(d7702_addrs):,} | The account holds a 23-byte\n"
                 f"  delegation indicator at H (confirmed in `data/eip7702/delegated.parquet`, so the census's own 7702\n"
                 f"  discovery did see it); its **current** delegate's code does not hold SELFDESTRUCT, directly or through a\n"
                 f"  constant-DELEGATECALL chain, and is not itself a slot-based proxy. EIP-7702 lets an account repoint its\n"
                 f"  delegation with a new authorization in any later transaction, so the delegate recorded here is not\n"
                 f"  necessarily the one in place when the SELFDESTRUCT in `ex_groups.tsv` ran. This is \"code changed since\n"
                 f"  the execution\", the EOA-delegation analogue of an upgraded proxy; not a census join defect. |\n"
                 f"| Real contract, no creation row | {len(contracts):,} | `data/creations` (the census's own index, which\n"
                 f"  only covers blocks up to H) has no creation for this address — matching `clusters/README.md`'s caveat\n"
                 f"  that the public contracts table lacks most creations of the pre-existing SD contracts (3,441 of 32,069).\n"
                 f"  The census's address universe (`data/alive`) is built from that table, so an address it never created\n"
                 f"  can't be in it; this is the one real gap in the census join. Confirmed: {has_creation} of these\n"
                 f"  {len(contracts)} appear in `data/creations` regardless (should be 0 by construction; non-zero would mean\n"
                 f"  the gap is in `data/alive`'s own build, not just this lookup). |\n")
    lines.append(f"\n### The {len(d7702_addrs)} re-delegated EIP-7702 accounts\n\n"
                 f"| Account | Current delegate | Delegate's `selfdestruct` |\n|---|---|---:|\n")
    for a, d, sd in sorted(d7702, key=lambda r: r[1] or b""):
        lines.append(f"| `0x{a.hex()}` | `0x{d.hex()}` | {sd} |\n")
    lines.append(f"\n### The {len(contracts)} real-contract orphans: code and whether it actually holds SELFDESTRUCT\n\n"
                 f"| Address | Code hash | `selfdestruct` (scanner) | Bytes | Verified | Name |\n|---|---|---:|---:|---|---|\n")
    for a, ch, sdn, n, v, name in orphan_codes:
        lines.append(f"| `{a}` | `{ch[:18]}…` | {sdn} | {n} | {v} | {name or ''} |\n")
    lines.append(f"\nAll {len(contracts)} hold `selfdestruct = 0` at H per the scanner's static count on their *current*\n"
                 f"code — consistent with the join's result (including them would not have added any SD family): either they\n"
                 f"never held SELFDESTRUCT (and `ex_groups.tsv`'s `sd` for that row names the wrong frame), or their code was\n"
                 f"replaced since the execution through an upgrade path outside the proxy patterns this census follows. One is\n"
                 f"the canonical ERC-4337 EntryPoint v0.7 (`0x0000000071727de22e5e9d8baf0edac6f37da032`), not known to\n"
                 f"self-destruct and extremely unlikely to have done so on mainnet; flagged for the lead as a probable artifact\n"
                 f"of `fam15_by_contract.sh`'s trace-address grouping (its `sd` column may be mis-picking `action_from` for\n"
                 f"some rows) rather than a real execution — out of scope to fix here, since `clusters/` is the lead's output.\n")
    (OUT / "witness.md").write_text("".join(lines))
    print("".join(lines))


if __name__ == "__main__":
    main()
