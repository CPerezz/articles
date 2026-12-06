#!/usr/bin/env python3
"""Duplicate code deployments on mainnet over one year, and what an EIP-7928 block access list carries for them.

Runs on the DAppNode, in one capped container (see run.sh), on data that is already there:
  /scan/data/creations   one row per contract creation of the chain (Xatu export corrected from the reth archive,
                         `node.parquet` = creations the export lacks), built by ~/dev/eip-8151-scan
  /hc/chunks, /hc/db     the hot/cold study: every state item each block touched, traced on the reth archive
Nothing is fetched from the network except a spot check of 200 creations against the node (one request at a time).

A creation counts when it left code and the node's own trace of its block shows its account written and existing.
A creation is a duplicate when the same runtime code (keccak) was deployed earlier, at any block since genesis.

    python dupcensus.py            # every step; the three long ones are skipped when their table exists
"""
import glob
import json
import os
import sys
import time
import urllib.request

import duckdb

LO, HI = 23_811_000, 26_438_999  # 2,628,000 blocks = 365 days of 12 s slots, ending at the creations table's pin
SCAN, HC, OUT = "/scan/data/creations", "/hc", "/work"
RPC = "http://reth.dappnode:8545"

# Gas rules. Today: EIP-170/3860 code deposit. EIP-8037: state gas per byte plus the hash cost.
DEPOSIT_TODAY = 200
CPSB = 1530
ADOPT_COLD, ADOPT_WARM = 12_200, 9_300   # EIP-8298: pending code hash set, cold or warm source
NEW_ACCOUNT_8037 = 120 * CPSB            # STATE_BYTES_PER_NEW_ACCOUNT x CPSB, paid by a copy and by an adoption alike
KIB64 = 65_536

# The raw (RLP, uncompressed) size of a block access list is estimated per block from what the node's traces touched.
# The bytes per item are calibrated on the EIP's own analysis of blocks 26,095,544..26,096,543
# (assets/eip-7928/bal_size_analysis_60m_2026_10.md): each component's average there, over our count of its items
# in the same blocks. A second published sample, blocks 23,991,474..23,992,473 (bal_size_analysis_60m.md), is the
# check: the model was not fitted to it.
EIP_BLOCKS = (26_095_544, 26_096_543)
EIP_KIB = {"slot_write": 65.1, "slot_read": 39.5, "account": 12.6 + 4.0, "per_tx": 9.5 + 2.1, "code": 2.8, "bal": 136.6}
EIP_COUNTS = {"accounts": 766, "storage_writes": 986, "storage_reads": 1201, "txs": 305}
EIP_CHECK_BLOCKS = (23_991_474, 23_992_473)
EIP_CHECK_BAL_KIB = 110.8
HASH_ENTRY = 37  # [index, b"", code_hash] of EIP-8298, against [index, code]: 3 + 1 + 33


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def connect():
    os.makedirs(f"{OUT}/tmp", exist_ok=True)
    con = duckdb.connect(f"{OUT}/dup.duckdb")
    con.execute("SET memory_limit='5GB'; SET threads=6; SET temp_directory='/work/tmp'; "
                "SET max_temp_directory_size='40GB'; SET preserve_insertion_order=false")
    return con


def has(con, table):
    return con.execute("SELECT count(*) FROM information_schema.tables WHERE table_name = ?", [table]).fetchone()[0] > 0


COLS = ("CAST(block_number AS UINTEGER) AS block, address, runtime_hash, CAST(n_code_bytes AS UINTEGER) AS size, "
        "CAST(n_init_code_bytes AS UINTEGER) AS init_size, (factory = deployer) AS top_level")
LEFT_CODE = "NOT code_null AND n_code_bytes > 0"


def step_before(con):
    """Every runtime code deployed before the window, with its first block."""
    if has(con, "before"):
        return
    log("before: all creations below", LO)
    con.execute(f"""CREATE TABLE before AS
        SELECT runtime_hash, min(block) AS first_block FROM (
            SELECT runtime_hash, CAST(block_number AS UINTEGER) AS block FROM read_parquet('{SCAN}/[0-9]*.parquet')
            WHERE {LEFT_CODE} AND block_number < {LO}
            UNION ALL
            SELECT runtime_hash, CAST(block_number AS UINTEGER) FROM read_parquet('{SCAN}/node.parquet')
            WHERE {LEFT_CODE} AND block_number < {LO})
        GROUP BY 1""")
    log("before:", con.execute("SELECT count(*) FROM before").fetchone()[0], "distinct codes")


def step_win(con):
    """Every creation of the window that left code."""
    if has(con, "win"):
        return
    files = [f"{SCAN}/{b}.parquet" for b in range(LO, HI + 1, 1000)]
    missing = [f for f in files if not os.path.exists(f)]
    assert not missing, missing[:3]
    con.execute(f"""CREATE TABLE win AS
        SELECT {COLS} FROM read_parquet(?) WHERE {LEFT_CODE} AND block_number BETWEEN {LO} AND {HI}
        UNION ALL
        SELECT {COLS} FROM read_parquet('{SCAN}/node.parquet') WHERE {LEFT_CODE} AND block_number BETWEEN {LO} AND {HI}""",
                [files])
    n, twice = con.execute("SELECT count(*), count(*) - count(DISTINCT (block, address)) FROM win").fetchone()
    log("win:", n, "creations that left code;", twice, "rows share block and address with another")


def step_conf(con):
    """Which of them the node's trace of the block confirms: the account is written and exists afterwards."""
    if has(con, "conf_done"):
        return
    con.execute("CREATE TABLE IF NOT EXISTS conf (block UINTEGER, address BLOB)")
    con.execute("CREATE TABLE IF NOT EXISTS conf_groups (lo UINTEGER)")
    done = {r[0] for r in con.execute("SELECT lo FROM conf_groups").fetchall()}
    chunks = list(range(LO, HI + 1, 1000))
    for i in range(0, len(chunks), 40):
        group = chunks[i:i + 40]
        if group[0] in done:
            continue
        touch = [f"{HC}/chunks/c{b:09d}/touch.parquet" for b in group]
        con.execute("BEGIN")
        con.execute("""INSERT INTO conf
            SELECT DISTINCT w.block, w.address FROM win w
            JOIN (SELECT block, addr FROM read_parquet(?) WHERE flags & 1 = 0 AND flags & 18 = 18) t
              ON t.block = w.block AND t.addr = w.address
            WHERE w.block BETWEEN ? AND ?""", [touch, group[0], group[-1] + 999])
        con.execute("INSERT INTO conf_groups VALUES (?)", [group[0]])
        con.execute("COMMIT")
        if i % 400 == 0:
            log("conf: chunk group", i // 40 + 1, "of", (len(chunks) + 39) // 40)
    con.execute("CREATE TABLE conf_done AS SELECT 1 AS ok")
    log("conf:", con.execute("SELECT count(*) FROM conf").fetchone()[0], "creations confirmed by the node's traces")


def step_tables(con):
    """Per (block, code) and per block."""
    log("tables")
    con.execute("CREATE OR REPLACE TABLE winc AS SELECT w.* FROM win w SEMI JOIN conf c ON c.block = w.block AND c.address = w.address")
    con.execute("""CREATE OR REPLACE TABLE bh AS
        SELECT block, runtime_hash, any_value(size) AS size, count(*) AS n, sum(init_size) AS init_sum,
               min(init_size) AS init_min, sum(top_level::INT) AS n_top
        FROM winc GROUP BY 1, 2""")
    # first deployment of each code: before the window, or its first confirmed block inside it
    con.execute("""CREATE OR REPLACE TABLE first AS
        SELECT w.runtime_hash, least(coalesce(b.first_block, 4294967295), w.first_in) AS first_block,
               b.first_block IS NOT NULL AS old
        FROM (SELECT runtime_hash, min(block) AS first_in FROM bh GROUP BY 1) w LEFT JOIN before b USING (runtime_hash)""")
    con.execute("""CREATE OR REPLACE TABLE bhd AS
        SELECT bh.*, f.old, bh.n - (f.first_block = bh.block)::INT AS n_dup
        FROM bh JOIN first f USING (runtime_hash)""")
    con.execute(f"""CREATE OR REPLACE TABLE blk AS
        SELECT s.block, b.timestamp, b.gas_used, b.gas_limit, b.base_fee, b.n_tx,
               s.n_acct, s.n_slot - s.written_slot AS slot_reads, s.written_slot AS slot_writes,
               coalesce(p.n_cre, 0) AS n_cre, coalesce(p.n_dup, 0) AS n_dup,
               coalesce(p.code_bytes, 0) AS code_bytes, coalesce(p.dup_bytes, 0) AS dup_bytes,
               coalesce(p.dup_init_bytes, 0) AS dup_init_bytes, coalesce(p.dup_top_init_bytes, 0) AS dup_top_init_bytes
        FROM read_parquet('{HC}/db/block_summary.parquet') s
        JOIN read_parquet('{HC}/db/blocks.parquet') b USING (block)
        LEFT JOIN (SELECT block, sum(n) AS n_cre, sum(n_dup) AS n_dup, sum(n * size) AS code_bytes,
                          sum(n_dup * size) AS dup_bytes,
                          sum(CASE WHEN n_dup = n THEN init_sum ELSE init_sum - init_min END) AS dup_init_bytes,
                          sum((CASE WHEN n_dup = n THEN 1 ELSE (n - 1)::DOUBLE / n END) * n_top::DOUBLE / n * init_sum::DOUBLE) AS dup_top_init_bytes
                   FROM bhd GROUP BY 1) p USING (block)
        WHERE s.block BETWEEN {LO} AND {HI}""")
    a, b = EIP_BLOCKS
    acct, wr, rd, tx, code = con.execute(f"SELECT avg(n_acct), avg(slot_writes), avg(slot_reads), avg(n_tx), avg(code_bytes + 3 * n_cre) FROM blk WHERE block BETWEEN {a} AND {b}").fetchone()
    k = 1024
    m = {"slot_write": EIP_KIB["slot_write"] * k / wr, "slot_read": EIP_KIB["slot_read"] * k / rd,
         "account": EIP_KIB["account"] * k / acct, "per_tx": EIP_KIB["per_tx"] * k / tx}
    # what is left of the EIP's average total: list overhead, and code changes that are no creation (EIP-7702)
    m["overhead"] = (EIP_KIB["bal"] - sum(EIP_KIB[x] for x in m)) * k - code
    con.execute("CREATE OR REPLACE TABLE model AS SELECT * FROM (VALUES (?, ?, ?, ?, ?)) t(slot_write, slot_read, account, per_tx, overhead)",
                [m["slot_write"], m["slot_read"], m["account"], m["per_tx"], m["overhead"]])
    con.execute(f"""CREATE OR REPLACE TABLE blk2 AS
        SELECT *, {m['slot_write']}::DOUBLE * slot_writes + {m['slot_read']}::DOUBLE * slot_reads
                  + {m['account']}::DOUBLE * n_acct + {m['per_tx']}::DOUBLE * n_tx + {m['overhead']}::DOUBLE
                  + code_bytes + 3 * n_cre AS bal_est,
               greatest(dup_bytes - {HASH_ENTRY - 3} * n_dup, 0) AS bal_saved
        FROM blk""")


def q(con, sql, *args):
    return con.execute(sql, list(args)).fetchone()


QS = [0.10, 0.25, 0.50, 0.75, 0.90, 0.95, 0.99, 0.999]


def pct(con, expr, where="true"):
    vals = con.execute(f"SELECT quantile_cont({expr}, {QS}), max({expr}), avg({expr}) FROM blk2 WHERE {where}").fetchone()
    return {**{f"p{str(round(x * 100, 1)).rstrip('0').rstrip('.')}": float(v) for x, v in zip(QS, vals[0])},
            "max": float(vals[1]), "mean": float(vals[2])}


def weighted_pct(rows):
    """Percentiles of a value over items, from (value, count) rows sorted by value."""
    total = sum(n for _, n in rows)
    out, acc, it = {}, 0, iter(QS)
    want = next(it)
    for v, n in rows:
        acc += n
        while want is not None and acc >= want * total:
            out[f"p{str(round(want * 100, 1)).rstrip('0').rstrip('.')}"] = v
            want = next(it, None)
    out["max"] = rows[-1][0]
    out["mean"] = sum(v * n for v, n in rows) / total
    return out


def rpc(method, params):
    req = urllib.request.Request(RPC, json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)["result"]


def keccak_hex(code_hex):
    """keccak256 of a 0x string, upper-case hex; through the node when no local implementation is installed."""
    try:
        from Crypto.Hash import keccak
        return keccak.new(digest_bits=256, data=bytes.fromhex(code_hex[2:])).hexdigest().upper()
    except ImportError:
        return rpc("web3_sha3", [code_hex])[2:].upper()


def step_spot(con, res):
    """200 confirmed creations of the window against the node: the code at that block has the size and the hash."""
    n = con.execute("SELECT count(*) FROM winc").fetchone()[0]
    rows = con.execute("SELECT block, hex(address), hex(runtime_hash), size FROM winc USING SAMPLE reservoir(200 ROWS) REPEATABLE (8298)").fetchall()
    size_ok = hash_ok = hashed = 0
    for block, addr, h, size in rows:
        code = rpc("eth_getCode", ["0x" + addr.lower(), hex(block)])
        size_ok += (len(code) - 2) // 2 == size
        try:
            hash_ok += keccak_hex(code) == h
            hashed += 1
        except Exception:  # no keccak here and none on the node: the size check stands alone
            pass
    res["spot_check"] = {"sampled": len(rows), "size_matches": size_ok, "hashed": hashed, "hash_matches": hash_ok,
                         "population": n}
    log("spot check: size", size_ok, "hash", hash_ok, "of", hashed, "hashed,", len(rows), "sampled")


def classify(code):
    c = code[2:].lower()
    if len(c) == 90 and c.startswith("363d3d373d3d3d363d73") and c.endswith("5af43d82803e903d91602b57fd5bf3"):
        return "ERC-1167 minimal proxy"
    if c.startswith("ef0100"):
        return "EIP-7702 delegation"
    if len(c) <= 200 and "5af4" in c:
        return "small DELEGATECALL proxy"
    return ""


def step_stats(con):
    res = {"window": {"first_block": LO, "last_block": HI}}
    t0, t1 = q(con, "SELECT min(timestamp), max(timestamp) FROM blk2")
    res["window"].update(first_ts=int(t0), last_ts=int(t1), days=round((t1 - t0) / 86400, 1),
                         blocks=q(con, "SELECT count(*) FROM blk2")[0])
    # --- creations -------------------------------------------------------------------------------------------
    n_win = q(con, "SELECT count(*) FROM win")[0]
    n, codes, old_codes, size_sum = q(con, "SELECT sum(n), count(DISTINCT runtime_hash), count(DISTINCT CASE WHEN old THEN runtime_hash END), sum(n * size) FROM bhd")
    n_dup, dup_bytes, dup_codes = q(con, "SELECT sum(n_dup), sum(n_dup * size), count(DISTINCT CASE WHEN n_dup > 0 THEN runtime_hash END) FROM bhd")
    dup_of_old = q(con, "SELECT sum(n_dup) FROM bhd WHERE old")[0]
    res["creations"] = {
        "rows_that_left_code": int(n_win), "confirmed_by_node_traces": int(n), "not_confirmed": int(n_win - n),
        "distinct_codes": int(codes), "codes_first_deployed_in_window": int(codes - old_codes),
        "codes_already_deployed_before_window": int(old_codes),
        "duplicates": int(n_dup), "duplicate_share": n_dup / n, "duplicates_of_codes_older_than_window": int(dup_of_old),
        "codes_that_were_duplicated": int(dup_codes),
        "code_bytes": int(size_sum), "duplicate_code_bytes": int(dup_bytes), "duplicate_byte_share": dup_bytes / size_sum,
    }
    hist = con.execute("SELECT size, sum(n_dup) FROM bhd WHERE n_dup > 0 GROUP BY 1 ORDER BY 1").fetchall()
    res["duplicate_size_bytes"] = weighted_pct([(int(s), int(c)) for s, c in hist])
    allh = con.execute("SELECT size, sum(n - n_dup) FROM bhd GROUP BY 1 HAVING sum(n - n_dup) > 0 ORDER BY 1").fetchall()
    res["first_deployment_size_bytes"] = weighted_pct([(int(s), int(c)) for s, c in allh])
    classes = [(1, 100), (101, 1000), (1001, 5000), (5001, 10000), (10001, 24576), (24577, 10 ** 9)]
    res["duplicate_size_classes"] = [
        dict(zip(("from", "to", "duplicates", "bytes"),
                 (a, b, *map(int, q(con, "SELECT coalesce(sum(n_dup), 0), coalesce(sum(n_dup * size), 0) FROM bhd WHERE size BETWEEN ? AND ?", a, b)))))
        for a, b in classes]
    # --- gas ---------------------------------------------------------------------------------------------------
    words = q(con, "SELECT sum(n_dup::DOUBLE * ceil(size / 32::DOUBLE)) FROM bhd")[0]
    gas_year, eth_fee = q(con, "SELECT sum(gas_used), sum(gas_used::DOUBLE * base_fee) / 1e18 FROM blk2")
    eth_today = q(con, f"SELECT sum({DEPOSIT_TODAY} * dup_bytes::DOUBLE * base_fee) / 1e18 FROM blk2")[0]
    eth_64 = q(con, f"SELECT sum(n_dup::DOUBLE * base_fee) / 1e18 FROM blk2")[0]
    g = {
        "deposit_today": DEPOSIT_TODAY * dup_bytes,
        "deposit_today_eth_at_base_fee": float(eth_today),
        "deposit_8037": CPSB * dup_bytes + 6 * words,
        "deposit_8037_eth_at_base_fee": float(eth_today) * CPSB / DEPOSIT_TODAY,
        "adoption_cold": ADOPT_COLD * n_dup, "adoption_warm": ADOPT_WARM * n_dup,
        "adoption_cold_eth_at_base_fee": float(eth_64) * ADOPT_COLD,
        "if_64kib_today": DEPOSIT_TODAY * KIB64 * n_dup, "if_64kib_8037": (CPSB * KIB64 + 6 * KIB64 // 32) * n_dup,
        "if_64kib_8037_eth_at_base_fee": float(eth_64) * (CPSB * KIB64 + 6 * KIB64 // 32),
        "one_64kib_copy_8037": CPSB * KIB64 + 6 * KIB64 // 32,
        "all_gas_used_in_window": gas_year, "all_base_fee_eth_in_window": float(eth_fee),
        "duplicates_cheaper_by_adoption_under_8037": q(con, f"SELECT sum(n_dup) FROM bhd WHERE {CPSB} * size::BIGINT + 6 * ceil(size / 32::DOUBLE) > {ADOPT_COLD}")[0],
        "duplicates_cheaper_by_adoption_today": q(con, f"SELECT sum(n_dup) FROM bhd WHERE {DEPOSIT_TODAY} * size::BIGINT > {ADOPT_COLD}")[0],
    }
    res["gas"] = {k: (float(v) if isinstance(v, float) else int(v)) for k, v in g.items()}
    res["gas"]["avg_gas_limit"] = float(q(con, "SELECT avg(gas_limit) FROM blk2")[0])
    # --- initcode ----------------------------------------------------------------------------------------------
    di, dti = q(con, "SELECT sum(dup_init_bytes), sum(dup_top_init_bytes) FROM blk2")
    res["initcode"] = {"duplicate_initcode_bytes": int(di), "of_which_in_creation_transactions_estimate": int(dti)}
    # --- per block ---------------------------------------------------------------------------------------------
    res["per_block"] = {
        "blocks_with_a_creation": q(con, "SELECT avg((n_cre > 0)::INT) FROM blk2")[0],
        "blocks_with_a_duplicate": q(con, "SELECT avg((n_dup > 0)::INT) FROM blk2")[0],
        "creations": pct(con, "n_cre"), "duplicates": pct(con, "n_dup"),
        "code_bytes": pct(con, "code_bytes"), "duplicate_code_bytes": pct(con, "dup_bytes"),
        "duplicate_code_bytes_if_64kib": pct(con, f"n_dup * {KIB64}"),
    }
    # --- block access list -------------------------------------------------------------------------------------
    a, b = EIP_BLOCKS
    chk = con.execute(f"SELECT avg(n_acct), avg(slot_writes), avg(slot_reads), avg(n_tx), avg(code_bytes) / 1024, avg(bal_est) / 1024, count(*) FROM blk2 WHERE block BETWEEN {a} AND {b}").fetchone()
    c, d = EIP_CHECK_BLOCKS
    chk2 = con.execute(f"SELECT avg(bal_est) / 1024, avg(code_bytes) / 1024, count(*) FROM blk2 WHERE block BETWEEN {c} AND {d}").fetchone()
    model = dict(zip(("slot_write", "slot_read", "account", "per_tx", "overhead"), map(float, con.execute("SELECT * FROM model").fetchone())))
    tot_bal, tot_code, tot_saved = q(con, "SELECT sum(bal_est), sum(code_bytes), sum(bal_saved) FROM blk2")
    res["bal"] = {
        "model_bytes_per_item": model,
        "calibration_blocks": {"blocks": list(EIP_BLOCKS), "ours": dict(zip(("accounts", "slot_writes", "slot_reads", "txs", "code_kib", "bal_kib", "blocks"), map(float, chk))),
                               "eip_kib": EIP_KIB, "eip_counts": EIP_COUNTS},
        "check_blocks_not_fitted": {"blocks": list(EIP_CHECK_BLOCKS), "our_bal_kib": float(chk2[0]), "eip_bal_kib": EIP_CHECK_BAL_KIB,
                                    "our_code_kib": float(chk2[1]), "eip_code_kib": 2.1, "n": int(chk2[2])},
        "raw_bytes_per_block_estimate": pct(con, "bal_est"),
        "code_bytes_share_of_raw_bal": tot_code / tot_bal,
        "saved_bytes_per_block": pct(con, "bal_saved"),
        "saved_share_per_block": pct(con, "bal_saved / bal_est"),
        "saved_share_per_block_among_blocks_with_a_duplicate": pct(con, "bal_saved / bal_est", "n_dup > 0"),
        "saved_share_overall": tot_saved / tot_bal,
        "raw_bal_bytes_in_window_estimate": float(tot_bal), "saved_bytes_in_window": float(tot_saved),
        "blocks_where_saved_share_over_10pct": q(con, "SELECT avg((bal_saved / bal_est > 0.10)::INT) FROM blk2")[0],
        "blocks_where_saved_share_over_25pct": q(con, "SELECT avg((bal_saved / bal_est > 0.25)::INT) FROM blk2")[0],
        "blocks_where_saved_share_over_50pct": q(con, "SELECT avg((bal_saved / bal_est > 0.50)::INT) FROM blk2")[0],
        "if_64kib": {"added_bytes_per_block": pct(con, f"n_dup * {KIB64}"),
                     "bal_multiple_per_block": pct(con, f"(bal_est - dup_bytes + n_dup * {KIB64}) / bal_est")},
    }
    # --- monthly -----------------------------------------------------------------------------------------------
    res["monthly"] = [dict(zip(("month", "creations", "duplicates", "duplicate_bytes", "code_bytes", "bal_est_bytes", "saved_bytes"), r))
                      for r in con.execute("""SELECT strftime(to_timestamp(timestamp), '%Y-%m'), sum(n_cre)::BIGINT, sum(n_dup)::BIGINT,
                          sum(dup_bytes)::BIGINT, sum(code_bytes)::BIGINT, sum(bal_est)::BIGINT, sum(bal_saved)::BIGINT
                          FROM blk2 GROUP BY 1 ORDER BY 1""").fetchall()]
    # --- most duplicated codes ---------------------------------------------------------------------------------
    top = {}
    for key, order in (("by_count", "sum(n_dup) DESC"), ("by_bytes", "sum(n_dup * size) DESC")):
        rows = con.execute(f"""SELECT hex(runtime_hash), any_value(size), sum(n_dup)::BIGINT, sum(n_dup * size)::BIGINT, bool_or(old)
            FROM bhd GROUP BY runtime_hash ORDER BY {order} LIMIT 25""").fetchall()
        out = []
        for h, size, nd, nb, old in rows:
            addr, block = con.execute("SELECT hex(address), block FROM winc WHERE runtime_hash = unhex(?) LIMIT 1", [h]).fetchone()
            try:
                code = rpc("eth_getCode", ["0x" + addr.lower(), hex(HI)])
            except Exception as e:  # the node is a courtesy here: the numbers do not depend on it
                code = "0x"
            out.append({"code_hash": "0x" + h.lower(), "size": int(size), "duplicates": int(nd), "bytes": int(nb),
                        "deployed_before_window": bool(old), "example": "0x" + addr.lower(), "kind": classify(code),
                        "starts": code[:42]})
        top[key] = out
    res["top_duplicated_codes"] = top
    n1167 = q(con, "SELECT sum(n_dup) FROM bhd WHERE size = 45")[0]
    res["creations"]["duplicates_of_45_bytes"] = int(n1167 or 0)
    big_n, big_b = q(con, "SELECT sum(n_dup), sum(n_dup * size) FROM bhd WHERE size > 1000")
    res["creations"]["duplicates_over_1000_bytes"] = {"duplicates": int(big_n), "bytes": int(big_b)}
    res["gas"]["share_of_all_gas_today"] = res["gas"]["deposit_today"] / res["gas"]["all_gas_used_in_window"]
    res["gas"]["deposit_8037_over_all_gas"] = res["gas"]["deposit_8037"] / res["gas"]["all_gas_used_in_window"]
    res["gas"]["if_64kib_8037_over_all_gas"] = res["gas"]["if_64kib_8037"] / res["gas"]["all_gas_used_in_window"]
    res["gas"]["proxy_45_bytes"] = {"deposit_today": 45 * DEPOSIT_TODAY, "deposit_8037": 45 * CPSB + 12, "adoption": ADOPT_COLD,
                                    "new_account_8037": NEW_ACCOUNT_8037}
    step_spot(con, res)
    with open(f"{OUT}/results.json", "w") as fh:
        json.dump(res, fh, indent=1)
    con.execute(f"COPY (SELECT block, n_tx, n_cre, n_dup, code_bytes, dup_bytes, bal_est, bal_saved FROM blk2 WHERE n_cre > 0) TO '{OUT}/blocks_with_creations.parquet' (FORMAT parquet, COMPRESSION zstd)")
    con.execute(f"COPY (SELECT size, sum(n_dup)::BIGINT AS duplicates, sum(n - n_dup)::BIGINT AS firsts FROM bhd GROUP BY 1 ORDER BY 1) TO '{OUT}/size_hist.csv' (HEADER)")
    log("DONE results.json")


def main():
    con = connect()
    step_before(con)
    step_win(con)
    step_conf(con)
    step_tables(con)
    step_stats(con)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log("ERROR", repr(e))
        raise
