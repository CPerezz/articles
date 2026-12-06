#!/usr/bin/env python3
"""After dupcensus.py: duplicates by how they were created, and the initcode that creation transactions carried."""
import json, duckdb
con = duckdb.connect("/work/dup.duckdb", read_only=True)
con.execute("SET memory_limit='3GB'; SET threads=4; SET temp_directory='/work/tmp'")
out = {}
# every confirmed creation, marked duplicate unless it is in the first block of a code first deployed in the window
con.execute("""CREATE TEMP TABLE rows AS
    SELECT w.block, w.size, w.init_size, w.top_level, f.old, (f.first_block = w.block) AS in_first_block, w.runtime_hash
    FROM winc w JOIN first f USING (runtime_hash)""")
tot = con.execute("SELECT count(*), sum(top_level::INT), sum(init_size), sum(CASE WHEN top_level THEN init_size ELSE 0 END) FROM rows").fetchone()
out["all_creations"] = dict(zip(("n", "top_level", "init_bytes", "top_level_init_bytes"), map(int, tot)))
# unambiguous duplicates: every row outside its code's first block (for old codes: every row)
d = con.execute("""SELECT count(*), sum(top_level::INT), sum(init_size), sum(CASE WHEN top_level THEN init_size ELSE 0 END),
                          sum(CASE WHEN top_level THEN size ELSE 0 END), sum(CASE WHEN top_level AND size > 1000 THEN 1 ELSE 0 END)
                   FROM rows WHERE old OR NOT in_first_block""").fetchone()
out["duplicates_outside_first_block"] = dict(zip(("n", "top_level", "init_bytes", "top_level_init_bytes", "top_level_code_bytes", "top_level_over_1000"), map(int, d)))
# rows in the first block of a new code: one of them is the first deployment, the others are duplicates
fb = con.execute("""SELECT count(*), count(DISTINCT runtime_hash), sum(init_size), sum(CASE WHEN top_level THEN init_size ELSE 0 END),
                           sum(top_level::INT)
                    FROM rows WHERE NOT old AND in_first_block""").fetchone()
out["rows_in_first_block_of_new_codes"] = dict(zip(("n", "codes", "init_bytes", "top_level_init_bytes", "top_level"), map(int, fb)))
# bounds for the duplicates inside first blocks: drop per code its smallest / its largest top-level initcode
lo, hi = con.execute("""SELECT sum(top_sum - top_max), sum(top_sum - top_min_or_zero) FROM (
        SELECT runtime_hash, sum(CASE WHEN top_level THEN init_size ELSE 0 END) AS top_sum,
               max(CASE WHEN top_level THEN init_size ELSE 0 END) AS top_max,
               CASE WHEN bool_and(top_level) THEN min(init_size) ELSE 0 END AS top_min_or_zero
        FROM rows WHERE NOT old AND in_first_block GROUP BY 1)""").fetchone()
out["first_block_duplicate_top_level_init_bytes_bounds"] = [int(lo), int(hi)]
out["by_size_class_and_origin"] = [dict(zip(("cls", "n", "top_level", "code_bytes"), (r[0], int(r[1]), int(r[2]), int(r[3]))))
    for r in con.execute("""SELECT CASE WHEN size = 45 THEN '45' WHEN size <= 1000 THEN 'small' ELSE 'over_1000' END, count(*), sum(top_level::INT), sum(size)
                            FROM rows WHERE old OR NOT in_first_block GROUP BY 1 ORDER BY 1""").fetchall()]
# blocks: how many hold more than N duplicates; share of all duplicates in the busiest 1 % of blocks
out["blocks"] = dict(zip(("with_100_or_more_duplicates", "blocks"), con.execute("SELECT sum((n_dup >= 100)::INT), count(*) FROM blk2").fetchone()))
top1 = con.execute("SELECT sum(n_dup) FROM (SELECT n_dup FROM blk2 ORDER BY n_dup DESC LIMIT 26280)").fetchone()[0]
out["duplicates_in_busiest_1pct_of_blocks"] = int(top1)
top5 = con.execute("SELECT sum(n_dup) FROM (SELECT n_dup FROM blk2 ORDER BY n_dup DESC LIMIT 131400)").fetchone()[0]
out["duplicates_in_busiest_5pct_of_blocks"] = int(top5)
out["bal_saved_in_busiest_1pct_by_saving"] = float(con.execute("SELECT sum(bal_saved) FROM (SELECT bal_saved FROM blk2 ORDER BY bal_saved DESC LIMIT 26280)").fetchone()[0])
out["codes_copied_100_times_or_more"] = con.execute("SELECT count(*) FROM (SELECT runtime_hash FROM bhd GROUP BY 1 HAVING sum(n_dup) >= 100)").fetchone()[0]
out["codes_copied_1000_times_or_more"] = con.execute("SELECT count(*) FROM (SELECT runtime_hash FROM bhd GROUP BY 1 HAVING sum(n_dup) >= 1000)").fetchone()[0]
out["top10_codes_share_of_duplicates"] = float(con.execute("SELECT sum(d) FROM (SELECT sum(n_dup) d FROM bhd GROUP BY runtime_hash ORDER BY 1 DESC LIMIT 10)").fetchone()[0])
print(json.dumps(out, indent=1, default=int))
