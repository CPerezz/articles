"""Combine pairs/*.json into reuse/pairs.parquet (one row per create-and-destroy deletion), then derive
reuse/addresses.parquet (one row per deleted address) with its sweep sequence. DuckDB only, no grouping without
a limit (machine-limits rule): everything here is a GROUP BY over <1M rows, well under 8 GB.
Usage: uv run --with duckdb python3 build.py"""
import glob
import json
import os

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
CANCUN, LAST = 19426587, 26649505
WINDOW_LO, WINDOW_HI = 24031780, 26649505  # the first study's window, for the acceptance check


def load_pairs(con):
    rows = []
    cols = None
    for f in sorted(glob.glob(os.path.join(HERE, "pairs", "*.json"))):
        d = json.load(open(f))
        cols = d["columns"]
        rows.extend(d["rows"])
    idx = {c: i for i, c in enumerate(cols)}

    def col(name, cast=str):
        return [cast(r[idx[name]]) if r[idx[name]] is not None else None for r in rows]

    import pyarrow as pa
    tbl = pa.table({
        "b": [int(x) for x in col("b")], "ti": [int(x) for x in col("ti")], "tx": col("tx"),
        "si": [int(x) for x in col("si")], "addr": [x.lower() for x in col("addr")],
        "benef": [x.lower() if x else x for x in col("benef")], "v": col("v"),  # wei can exceed int64
        "ta": col("ta"), "serr": col("serr"), "ci": [int(x) for x in col("ci")],
        "factory": [x.lower() if x else x for x in col("factory")], "cta": col("cta"),
        "ctop": [x == "1" or x == "true" or x is True for x in col("ctop", lambda x: x)],
        "iph": col("iph"), "clen": [int(x) for x in col("clen")], "ch": col("ch"),
        "sender": [x.lower() if x else x for x in col("sender")],
        "entry": [x.lower() if x else x for x in col("entry")], "terr": col("terr"), "errs": col("errs"),
    })
    con.register("pairs_arrow", tbl)
    con.execute("""
        CREATE OR REPLACE TABLE raw_pairs AS
        SELECT DISTINCT b, ti, tx, si, addr, benef, CAST(v AS HUGEINT) v, ta, serr, ci, factory, cta, ctop,
          iph, clen, ch, sender, entry, terr, errs
        FROM pairs_arrow
    """)
    con.unregister("pairs_arrow")
    con.execute(f"COPY raw_pairs TO '{os.path.join(HERE, 'pairs.parquet')}' (FORMAT PARQUET)")
    n = con.execute("SELECT count() FROM raw_pairs").fetchone()[0]
    print("raw_pairs rows", n)


def window_check(con):
    """Reproduces the first study's created_vs_existing.tsv numbers for the window, with this script's own
    pair definition: n_pairs = DISTINCT(addr, tx), n_contracts = DISTINCT(addr); re-creations = n_pairs - n_contracts."""
    r = con.execute(f"""
        SELECT count(DISTINCT (addr, tx)) n_pairs, count(DISTINCT addr) n_contracts
        FROM raw_pairs WHERE b BETWEEN {WINDOW_LO} AND {WINDOW_HI}
    """).fetchone()
    n_pairs, n_contracts = r
    print(f"window: n_pairs={n_pairs} n_contracts={n_contracts} re-creations={n_pairs - n_contracts}")
    return n_pairs, n_contracts, n_pairs - n_contracts


def build_addresses(con):
    """One row per deleted address: its sweep sequence (creation+destroy events ordered by block), the
    operator (the most frequent factory across its sweeps), and what the 2nd-and-later sweeps moved out."""
    con.execute(f"""
        CREATE OR REPLACE TABLE sweeps AS
        SELECT addr, b, tx, v, factory, entry, sender, iph,
               row_number() OVER (PARTITION BY addr ORDER BY b, ti, si) rn,
               count() OVER (PARTITION BY addr) n_creations,
               lag(b) OVER (PARTITION BY addr ORDER BY b, ti, si) prev_b,
               lead(b) OVER (PARTITION BY addr ORDER BY b, ti, si) next_b
        FROM raw_pairs
    """)
    con.execute(f"""
        CREATE OR REPLACE TABLE addresses AS
        SELECT addr,
          min(b) first_block, max(b) last_block, max(n_creations) n_creations,
          mode(factory) operator,
          sum(v) FILTER (WHERE rn >= 2) wei_out_2nd_plus,
          median(b - prev_b) FILTER (WHERE prev_b IS NOT NULL) median_blocks_between
        FROM sweeps GROUP BY addr
    """)
    n = con.execute("SELECT count() FROM addresses").fetchone()[0]
    reused = con.execute("SELECT count() FROM addresses WHERE n_creations > 1").fetchone()[0]
    print(f"addresses: {n} distinct, {reused} reused (n_creations>1), range {CANCUN}-{LAST}")
    con.execute(f"COPY sweeps TO '{os.path.join(HERE, 'sweeps.parquet')}' (FORMAT PARQUET)")
    con.execute(f"COPY addresses TO '{os.path.join(HERE, 'addresses.parquet')}' (FORMAT PARQUET)")


if __name__ == "__main__":
    con = duckdb.connect(os.path.join(HERE, "reuse.duckdb"))
    con.execute("PRAGMA memory_limit='6GB'")
    load_pairs(con)
    window_check(con)
    build_addresses(con)
