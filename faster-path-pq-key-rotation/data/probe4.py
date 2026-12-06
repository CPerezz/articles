#!/usr/bin/env python3
"""After dupcensus.py: what the unconfirmed creation rows are, and how many confirmed rows share block and address.

An unconfirmed row is a creation the export lists with code that the node's trace of the block does not show as an
account written and present afterwards. If the same address has a confirmed creation later, the row was an attempt
that was undone (a reverted transaction, or a creation destroyed in its own transaction) and then made again."""
import json, duckdb
con = duckdb.connect("/work/dup.duckdb", read_only=True)
con.execute("SET memory_limit='2GB'; SET threads=2")
out = {}
con.execute("CREATE TEMP TABLE unc AS SELECT w.* FROM win w ANTI JOIN conf c ON c.block = w.block AND c.address = w.address")
out["unconfirmed_rows"], out["unconfirmed_addresses"] = con.execute("SELECT count(*), count(DISTINCT address) FROM unc").fetchone()
con.execute("""CREATE TEMP TABLE later AS
    SELECT u.block, u.address, u.runtime_hash, min(c.block) AS next_block,
           bool_or(c.runtime_hash = u.runtime_hash) AS same_code
    FROM unc u JOIN winc c ON c.address = u.address AND c.block > u.block GROUP BY 1, 2, 3""")
r = con.execute("SELECT count(*), sum(same_code::INT), median(next_block - block), max(next_block - block) FROM later").fetchone()
out["with_a_later_confirmed_creation_at_the_address"] = {"rows": r[0], "of_them_same_code": r[1],
                                                           "blocks_until_it_median": float(r[2]) if r[2] is not None else None,
                                                           "blocks_until_it_max": r[3]}
out["with_an_earlier_confirmed_creation_only"] = con.execute("""SELECT count(*) FROM (
    SELECT DISTINCT u.block, u.address FROM unc u JOIN winc c ON c.address = u.address AND c.block < u.block
    ANTI JOIN later l ON l.block = u.block AND l.address = u.address)""").fetchone()[0]
out["with_no_confirmed_creation_at_the_address_in_the_window"] = con.execute("""SELECT count(*) FROM (
    SELECT DISTINCT u.block, u.address FROM unc u ANTI JOIN winc c ON c.address = u.address)""").fetchone()[0]
# would the unconfirmed rows have been copies? (their code is known elsewhere on chain)
out["unconfirmed_rows_whose_code_is_also_confirmed_somewhere"] = con.execute("""SELECT count(*) FROM unc u
    WHERE u.runtime_hash IN (SELECT runtime_hash FROM first)""").fetchone()[0]
# confirmed rows that share block and address with another confirmed row (created, destroyed and created again in one block)
n, extra = con.execute("SELECT count(*), count(*) - count(DISTINCT (block, address)) FROM winc").fetchone()
out["confirmed_rows"] = n
out["confirmed_rows_sharing_block_and_address_with_another"] = extra
out["same_for_all_rows_with_code"] = con.execute("SELECT count(*) - count(DISTINCT (block, address)) FROM win").fetchone()[0]
print(json.dumps(out, indent=1))
