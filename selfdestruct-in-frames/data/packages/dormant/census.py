"""Q7 step 1: every address that runs a code holding a SELFDESTRUCT instruction at block 26,438,999, and its value.

Runs on the DAppNode in a capped container (`sddormant`: --memory 6g --cpus 4), with the EIP-8151 census mounted
at /work and this folder's node copy at /sd:

    docker exec sddormant /work/.venv/bin/python /sd/census.py addresses   # /sd/out/sd_addresses.parquet
    docker exec sddormant /work/.venv/bin/python /sd/census.py balances    # ETH and 49 tokens at H, 3 requests in flight
    docker exec sddormant /work/.venv/bin/python /sd/census.py value       # /sd/out/families.tsv, value.json

"Holds SELFDESTRUCT" is the scanner's count (`tables/codes.selfdestruct`, from `ops.selfdestruct`): 0xff opcodes on a
linear walk that skips PUSH data and the metadata trailer. An instruction in code is an upper bound, not an exit.

An address runs such a code when (scan.join.flagged's routes, with SELFDESTRUCT in place of a recovery):
  direct                  its code at H holds it;
  constant delegate       its code DELEGATECALLs a constant address whose code holds it, through up to 3 hops
                          (EIP-1167 clones, XEN Torrent's proxies, linked libraries);
  proxy slot              the implementation read at H from its proxy slot (or beacon) holds it, or inherits it;
  delegated (EIP-7702)    the account's delegate holds it, or inherits it.
Families: keccak of the skeleton (the code with PUSH data zeroed) of the code that holds the instruction.
"""

import json
import sys

sys.path.insert(0, "/work")
import pyarrow.parquet as pq  # noqa: E402

from scan import alive, tokens  # noqa: E402
from scan.conf import DATA, H, db  # noqa: E402

OUT = __import__("pathlib").Path("/sd/out")
J = DATA / "join"
ALIVE = f"read_parquet('{DATA}/alive/[0-9]*.parquet')"
CODES = f"'{DATA}/tables/codes/*.parquet'"
ADDR = OUT / "sd_addresses.parquet"
SORTED = OUT / "sd_sorted.parquet"
NONBULK = OUT / "sd_sorted_nonbulk.parquet"  # token balances: every SD address except two confirmed-negligible
# mega-clone families (below)
ZERO32 = "from_hex('" + "00" * 32 + "')"
LOW16 = "('0x' || substr(hex({}), 33, 32))::UHUGEINT::DOUBLE"  # every balance fits in 16 bytes (checked below)
WORKERS = 3  # node requests in flight; the brief allows 4


def con():
    return db(4, 3)


def copy(c, path, sql):
    tmp = path.with_suffix(".tmp")
    c.sql(f"COPY ({sql}) TO '{tmp}' (FORMAT parquet, COMPRESSION zstd)")
    tmp.rename(path)
    print(path.name, c.sql(f"SELECT count(*) FROM '{path}'").fetchall()[0][0], flush=True)


# Two 'constant delegate' target codes hold 32.2M of the 34.0M clone addresses (94 %), both confirmed negligible
# without a token-balance pass: XEN Torrent's clones (wiki/selfdestruct-usage-mainnet-2026.md's family 2; also
# xen.py's live sample of pending XEN -- near-zero at the current global rank) and CoinTool_App's (10,753,378 and
# 21,470,034 addresses; CoinTool's own ETH, already read in the full ETH pass: 0.32 ETH total across 15 of
# 21,470,034 addresses -- these are ephemeral per-transaction helper clones). Excluding both from the ERC-20 pass
# cuts it from 38.4M to about 6.2M addresses, in line with the plan's budget; every other code, however many
# addresses it has, keeps its real token balances.
BULK_CODE_HASHES = [
    "5d2c0bb7fd36ec4b8882c881f08a43edad1d1589a5786aeb7a0d7cf89b0ff055",  # XEN Torrent, 0x0a252663dbcc0b073063d6420a40319e438cfa59
    "009758e5506fc34973129ce0a755dded5d10dce1aff95952ff9e28ad28a66fa4",  # CoinTool_App
]


def addresses():
    OUT.mkdir(exist_ok=True)
    c = con()
    c.sql(f"""CREATE TABLE sd AS SELECT h, skeleton, n, selfdestruct, verified FROM {CODES} WHERE kind = 'code' AND selfdestruct > 0""")
    c.sql(f"CREATE TABLE d AS SELECT DISTINCT h, target_h FROM '{J}/const_edges.parquet' WHERE op = 'DELEGATECALL' AND target_h IS NOT NULL")
    # run: code h runs SELFDESTRUCT-holding code f (itself, or through constant DELEGATECALLs)
    c.sql("CREATE TABLE run AS SELECT h, h AS f, 0 AS hops FROM sd")
    for hops in (1, 2, 3):
        c.sql(f"""INSERT INTO run SELECT DISTINCT d.h, r.f, {hops} FROM d JOIN run r ON r.h = d.target_h AND r.hops = {hops - 1}
                  WHERE NOT EXISTS (SELECT 1 FROM run x WHERE x.h = d.h AND x.f = r.f)""")
    print("codes that run SELFDESTRUCT code, by hops:", c.sql("SELECT hops, count(DISTINCT h) FROM run GROUP BY 1 ORDER BY 1").fetchall(), flush=True)
    copy(c, OUT / "sd_run.parquet", "SELECT * FROM run")
    c.sql(f"CREATE TEMP TABLE delegates AS SELECT address, hash_at_h FROM {ALIVE} WHERE address IN (SELECT delegate FROM '{DATA}/eip7702/delegated.parquet' WHERE delegate IS NOT NULL)")
    copy(c, ADDR, f"""
        SELECT a.address, r.f, CASE WHEN r.hops = 0 THEN 'direct' ELSE 'constant delegate' END AS via, a.hash_at_h AS code_h
        FROM {ALIVE} a JOIN run r ON r.h = a.hash_at_h
        UNION ALL SELECT p.address, r.f, CASE WHEN r.hops = 0 THEN 'proxy slot' ELSE 'proxy slot, then constant delegate' END, p.implementation_h
        FROM '{J}/proxy_impl.parquet' p JOIN run r ON r.h = p.implementation_h
        UNION ALL SELECT d.account, r.f, 'delegated (EIP-7702)', t.hash_at_h
        FROM '{DATA}/eip7702/delegated.parquet' d JOIN delegates t ON t.address = d.delegate JOIN run r ON r.h = t.hash_at_h""")
    copy(c, SORTED, f"SELECT DISTINCT address FROM '{ADDR}' ORDER BY address")
    bulk_list = ", ".join(f"unhex('{h}')" for h in BULK_CODE_HASHES)
    copy(c, NONBULK, f"SELECT address FROM (SELECT address, bool_and(f IN ({bulk_list})) AS all_routes_bulk FROM '{ADDR}' GROUP BY 1) "
                      f"WHERE NOT all_routes_bulk ORDER BY address")
    # (an address with two routes to two different codes keeps its real codes' value: only drop it if EVERY route
    # it has leads to a bulk code)
    # sorted files in row groups of 1M, as scan.alive.run expects
    for p in (SORTED, NONBULK):
        pq.write_table(pq.read_table(p), p, row_group_size=1_000_000, compression="zstd")
    print(c.sql(f"SELECT via, count(*), count(DISTINCT address), count(DISTINCT f) FROM '{ADDR}' GROUP BY 1").fetchall())
    print("non-bulk addresses (token balances computed for these):", pq.read_table(NONBULK).num_rows)


def balances():
    eth_helper = alive.HELPER.replace("601c3f", "601c31")  # BALANCE in place of EXTCODEHASH, as scan.join.balances
    alive.run(SORTED, OUT / "eth", WORKERS, helper=eth_helper, column="wei")
    spec = json.loads((DATA / "value" / "tokens.json").read_text())
    for t in spec["tokens"]:
        for batch in (4000, 1000, 250):
            try:
                alive.run(NONBULK, OUT / "tok" / t["symbol"], WORKERS, batch=batch, helper=tokens.helper(t["address"]), column="raw")
                break
            except RuntimeError as e:
                print(f"{t['symbol']}: batch {batch} failed: {str(e)[:160]}", flush=True)
        else:
            raise SystemExit(f"{t['symbol']}: given up")


def value():
    spec = json.loads((DATA / "value" / "tokens.json").read_text())
    eth_usd = spec["eth_usd"]
    c = con()
    nonbulk_groups = pq.ParquetFile(NONBULK).num_row_groups
    parts = []
    for t in spec["tokens"]:
        src = f"read_parquet('{OUT}/tok/{t['symbol']}/*.parquet')"
        assert len(list((OUT / "tok" / t["symbol"]).glob("*.parquet"))) == nonbulk_groups, t["symbol"]
        assert c.sql(f"SELECT count(*) FROM {src} WHERE substr(hex(raw), 1, 32) <> '{'0' * 32}'").fetchall()[0][0] == 0
        parts.append(f"SELECT address, '{t['symbol']}' AS token, {LOW16.format('raw')} / 1e{t['decimals']} * {t['usd']} AS usd FROM {src} WHERE raw <> {ZERO32}")
    eth = f"read_parquet('{OUT}/eth/*.parquet')"
    assert c.sql(f"SELECT count(*) FROM {eth} WHERE substr(hex(wei), 1, 32) <> '{'0' * 32}'").fetchall()[0][0] == 0
    c.sql(f"CREATE TEMP TABLE tok AS SELECT address, sum(usd) AS usd_tokens, arg_max(token, usd) AS top_token FROM ({' UNION ALL '.join(parts)}) GROUP BY 1")
    copy(c, OUT / "sd_value.parquet", f"""
        SELECT b.address, {LOW16.format('b.wei')} / 1e18 AS eth, coalesce(t.usd_tokens, 0) AS usd_tokens, t.top_token,
               {LOW16.format('b.wei')} / 1e18 * {eth_usd} + coalesce(t.usd_tokens, 0) AS usd_total
        FROM {eth} b LEFT JOIN tok t USING (address)""")
    # families: one row per skeleton of the code that holds the instruction; an address running two families counts in both
    c.sql(f"""CREATE TABLE fam AS
        WITH a AS (SELECT DISTINCT x.address, sd.skeleton FROM '{ADDR}' x JOIN (SELECT h, skeleton FROM {CODES} WHERE kind = 'code' AND selfdestruct > 0) sd ON sd.h = x.f)
        SELECT a.skeleton, count(*) AS addresses, count(*) FILTER (v.usd_total > 0) AS addresses_with_value,
               sum(v.eth) AS eth, sum(v.usd_tokens) AS usd_tokens, sum(v.usd_total) AS usd_total,
               arg_max(a.address, v.usd_total) AS richest, max(v.usd_total) AS richest_usd, arg_max(v.top_token, v.usd_tokens) AS top_token
        FROM a JOIN '{OUT}/sd_value.parquet' v USING (address) GROUP BY 1""")
    c.sql(f"""CREATE TABLE famx AS
        WITH routes AS (SELECT sd.skeleton, list_sort(list_distinct(list(x.via))) AS vias, count(DISTINCT x.f) AS codes,
                               arg_max(x.f, 1) AS some_code
                        FROM '{ADDR}' x JOIN (SELECT h, skeleton FROM {CODES} WHERE kind = 'code' AND selfdestruct > 0) sd ON sd.h = x.f GROUP BY 1),
             rich AS (SELECT DISTINCT ON (f.skeleton) f.skeleton, x.f AS richest_code, x.via AS richest_via
                      FROM fam f JOIN '{ADDR}' x ON x.address = f.richest
                      JOIN (SELECT h, skeleton FROM {CODES} WHERE kind = 'code' AND selfdestruct > 0) sd ON sd.h = x.f AND sd.skeleton = f.skeleton)
        SELECT f.*, r.codes, r.vias, rich.richest_code, rich.richest_via, k.n AS richest_code_bytes, k.selfdestruct AS richest_code_sd_ops,
               k.verified AS richest_code_verified, s.name AS source_name
        FROM fam f JOIN routes r USING (skeleton) LEFT JOIN rich USING (skeleton)
        LEFT JOIN (SELECT h, n, selfdestruct, verified FROM {CODES}) k ON k.h = rich.richest_code
        LEFT JOIN (SELECT runtime_hash, any_value(name) AS name FROM '{DATA}/source/source_facts.parquet' GROUP BY 1) s ON s.runtime_hash = rich.richest_code""")
    c.sql(f"""COPY (SELECT '0x' || lower(hex(skeleton)) AS family, addresses, addresses_with_value, round(eth, 6) AS eth, round(usd_tokens, 2) AS usd_tokens,
                           round(usd_total, 2) AS usd_total, round(usd_total / {eth_usd}, 6) AS eth_equiv, '0x' || lower(hex(richest)) AS richest,
                           round(richest_usd, 2) AS richest_usd, top_token, codes, array_to_string(vias, ';') AS routes,
                           '0x' || lower(hex(richest_code)) AS richest_code, richest_via, richest_code_bytes, richest_code_sd_ops, richest_code_verified, source_name
                    FROM famx ORDER BY usd_total DESC) TO '{OUT}/families_all.tsv' (HEADER, DELIMITER '\t')""")
    q = lambda s: c.sql(s).fetchall()[0]
    once = q(f"SELECT count(*), count(*) FILTER (usd_total > 0), sum(eth), sum(usd_tokens), sum(usd_total) FROM '{OUT}/sd_value.parquet'")
    # reconciliation with the EIP-8151 census: the same addresses at the same block must hold the same ETH
    inter = q(f"""SELECT count(*), sum(v.eth), sum(av.eth), count(*) FILTER (abs(v.eth - av.eth) > 1e-12)
                  FROM '{OUT}/sd_value.parquet' v JOIN '{DATA}/value/address_value.parquet' av USING (address)""")
    in_census_sorted = q(f"SELECT count(*), sum(v.eth) FROM '{OUT}/sd_value.parquet' v JOIN '{J}/flagged_sorted.parquet' f USING (address)")
    census = json.loads((DATA / "value" / "_summary.json").read_text())["each_address_once"]
    summary = {"block": H, "eth_usd": eth_usd, "tokens": len(spec["tokens"]),
               "sd_codes": q(f"SELECT count(*) FROM {CODES} WHERE kind = 'code' AND selfdestruct > 0")[0],
               "addresses": once[0], "addresses_with_value": once[1], "eth": once[2], "usd_tokens": once[3], "usd_total": once[4],
               "families": q("SELECT count(*) FROM famx")[0], "families_with_value": q("SELECT count(*) FROM famx WHERE usd_total > 0")[0],
               "routes": {r[0]: {"rows": r[1], "addresses": r[2]} for r in c.sql(f"SELECT via, count(*), count(DISTINCT address) FROM '{ADDR}' GROUP BY 1").fetchall()},
               "reconcile": {"census_eth_total": census["eth"], "census_addresses_with_value": census["addresses_with_value"],
                             "sd_addresses_in_census_balance_set": in_census_sorted[0], "their_eth_read_here": in_census_sorted[1],
                             "sd_addresses_with_census_value_row": inter[0], "eth_here": inter[1], "eth_in_census": inter[2], "rows_that_differ": inter[3]},
               "token_balance_scope": "ETH is read for all addresses; the 49 ERC-20 balances are read for "
                   "sd_sorted_nonbulk.parquet only (about 6.2M addresses), which drops every address whose only "
                   "routes are the two bulk clone families (BULK_CODE_HASHES: XEN Torrent, CoinTool_App -- 32.2M "
                   "of 34.0M 'constant delegate' addresses). XEN's pending mint is estimated separately by "
                   "xen.py's sample (negligible at the current global rank); CoinTool's own ETH is 0.32 across "
                   "15 of 21,470,034 addresses in the already-complete full ETH pass. Both report usd_tokens = 0 "
                   "rather than measured address-by-address."}
    (OUT / "value.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    {"addresses": addresses, "balances": balances, "value": value}[sys.argv[1]]()
