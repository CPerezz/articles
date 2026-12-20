"""Named case: ENS old-registrar deeds.

`data/creations` (the census's own index) misses almost all Deed contracts the old ENS registrar
(0x6090a6e47849629b7245dfa1ca21d94cd15878ef) created internally (checked directly: 3 known deed addresses from a
web search are absent from it) -- the same public-table gap `witness.md` found at a much bigger scale here, so this
reads EXTCODEHASH and BALANCE straight from the node for the registrar's own creation list (429,608 addresses, from
`canonical_execution_traces` via panda, blocks < H), instead of going through the census's address/value join.

    docker exec sddormant /work/.venv/bin/python /sd/ens.py addresses   # -> /sd/out/ens_sorted.parquet
    docker exec sddormant /work/.venv/bin/python /sd/ens.py balances    # -> /sd/out/ens_hash, /sd/out/ens_eth
    docker exec sddormant /work/.venv/bin/python /sd/ens.py value       # -> /sd/out/ens_deeds.json
"""
import json
import sys

sys.path.insert(0, "/work")
import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

from scan import alive  # noqa: E402
from scan.conf import DATA, H, db  # noqa: E402

OUT = __import__("pathlib").Path("/sd/out")
SORTED = OUT / "ens_sorted.parquet"


def addresses():
    lines = (OUT / ".." / "ens_deeds_sorted.txt").resolve().read_text().splitlines()
    addrs = sorted({bytes.fromhex(a[2:]) for a in lines if a.startswith("0x") and len(a) == 42})
    t = pa.table({"address": pa.array(addrs, pa.binary(20))})
    pq.write_table(t, SORTED, row_group_size=1_000_000, compression="zstd")
    print(len(addrs), "deed addresses")


def balances():
    # 1 worker: census.py's token pass is using the shared 4-request budget at the same time
    alive.run(SORTED, OUT / "ens_hash", 1, column="hash_at_h")
    eth_helper = alive.HELPER.replace("601c3f", "601c31")
    alive.run(SORTED, OUT / "ens_eth", 1, helper=eth_helper, column="wei")


def value():
    c = db(4, 3)
    CODES = f"'{DATA}/tables/codes/*.parquet'"
    LOW16 = "('0x' || substr(hex({}), 33, 32))::UHUGEINT::DOUBLE"
    c.sql(f"""CREATE TABLE deeds AS
        SELECT h.address, h.hash_at_h, e.wei
        FROM read_parquet('{OUT}/ens_hash/*.parquet') h JOIN read_parquet('{OUT}/ens_eth/*.parquet') e USING (address)""")
    zero32 = "from_hex('" + "00" * 32 + "')"
    empty = "'\\xc5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470'::BLOB"
    by_state = c.sql(f"""SELECT CASE WHEN hash_at_h = {zero32} THEN 'self-destructed, gone'
                                     WHEN hash_at_h = {empty} THEN 'empty code (should not happen for a Deed)'
                                     ELSE 'still a live Deed' END AS state,
                                count(*), sum({LOW16.format('wei')} / 1e18)
                         FROM deeds GROUP BY 1""").fetchall()
    live = c.sql(f"""SELECT k.n, k.selfdestruct, k.verified, s.name, count(*), sum({LOW16.format('d.wei')} / 1e18)
                      FROM deeds d JOIN {CODES} k ON k.h = d.hash_at_h
                      LEFT JOIN (SELECT runtime_hash, any_value(name) AS name FROM '{DATA}/source/source_facts.parquet' GROUP BY 1) s ON s.runtime_hash = d.hash_at_h
                      WHERE d.hash_at_h NOT IN ({zero32}, {empty}) GROUP BY ALL ORDER BY 6 DESC""").fetchall()
    summary = {"registrar": "0x6090a6e47849629b7245dfa1ca21d94cd15878ef", "deeds_created_before_H": c.sql("SELECT count(*) FROM deeds").fetchall()[0][0],
               "by_state": [{"state": s, "count": n, "eth": e} for s, n, e in by_state],
               "live_deed_codes": [{"bytes": n, "selfdestruct_ops": sd, "verified": v, "name": name, "addresses": cnt, "eth": e} for n, sd, v, name, cnt, e in live]}
    (OUT / "ens_deeds.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    {"addresses": addresses, "balances": balances, "value": value}[sys.argv[1]]()
