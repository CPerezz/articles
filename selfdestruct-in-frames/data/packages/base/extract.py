#!/usr/bin/env python3
"""Per-chunk extraction from Xatu (panda) of every SELFDESTRUCT execution of the window and its ancestor path.

    python3 extract.py [chunk ...]     # chunks are 50k-block groups 480..532; default all; skips done ones

Writes raw/s_<g>.tsv (one row per execution, joined.sql's family logic) and raw/p_<g>.tsv (path per execution).
Two panda queries in flight at most. Counts over DISTINCT trace rows, as joined.sql. 50k blocks keeps the
heaviest chunk (XEN-dense, ~260k suicide rows) under 90s; the 100k chunk 254 measured 173s.
"""
import concurrent.futures as cf
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "raw")
FIRST, LAST = 24031780, 26649505
T = "canonical_execution_traces"


def rng(g):
    return max(FIRST, g * 50000), min(LAST, g * 50000 + 49999)


def w(a, b):
    return f"meta_network_name='mainnet' AND block_number BETWEEN {a} AND {b}"


def sql_s(a, b):
    W = w(a, b)
    return f"""
WITH s AS (SELECT DISTINCT block_number, transaction_index, transaction_hash, internal_index, ifNull(trace_address,'') ta, action_from, action_to, action_value FROM {T} WHERE {W} AND action_type='suicide'),
c AS (SELECT transaction_hash, result_address, argMin(action_from, internal_index) creator, argMin(ifNull(trace_address,''), internal_index) cta,
        argMin(toString(cityHash64(ifNull(action_init,''))), internal_index) ih, uniqExact(internal_index) ncre
      FROM {T} WHERE {W} AND action_type='create' AND result_address IS NOT NULL AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s) GROUP BY transaction_hash, result_address),
tx AS (SELECT DISTINCT transaction_hash, from_address, ifNull(to_address,'') to_address, success, transaction_type, 1 present FROM canonical_execution_transaction WHERE {W} AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s)),
b AS (SELECT DISTINCT block_number, lower(ifNull(author,'')) author, toDate(block_date_time) d FROM canonical_execution_block WHERE {W})
SELECT s.block_number blk, s.transaction_index txi, s.transaction_hash tx, s.internal_index ii, s.ta ta, s.action_from contract, s.action_to benef, toString(s.action_value) wei,
  multiIf(startsWith(s.action_from,'0xfeeeeee') OR lower(tx.from_address)=b.author, 1, tx.to_address='0x0a252663dbcc0b073063d6420a40319e438cfa59', 2,
          (c.result_address != '') AND tx.to_address='', 3, (c.result_address != ''), 4, 5) fam,
  tx.from_address sender, tx.to_address entry, tx.transaction_type ttype, tx.success ok, tx.present tx_present,
  (c.result_address != '') created, c.creator creator, c.cta cta, c.ih ih, c.ncre ncre, b.d d, b.author author
FROM s GLOBAL LEFT JOIN c ON s.transaction_hash=c.transaction_hash AND s.action_from=c.result_address
GLOBAL LEFT JOIN tx ON s.transaction_hash=tx.transaction_hash
GLOBAL LEFT JOIN b ON s.block_number=b.block_number"""


def sql_p(a, b):
    """Ancestor frames of each execution plus the executing frame itself, top call first (rank 0 = the root call or
    create the transaction makes directly). Callee token: SELF when the frame's callee is the self-destructing
    contract (collapses XEN's many proxy addresses, each sharing the executing contract's own address, to one
    token; their code identity, added separately, is what the path signature then groups them by); for a
    create frame, the callee is the address it creates (own result_address); else the call's `to`. The three
    `0xfeeeeee...` builder-payment helpers (`wiki/selfdestruct-usage-mainnet-2026.md`) take a raw packed payload
    (a timestamp, a recipient address) at calldata bytes 0-3, not a dispatch selector: blanked here so this family's
    path signature groups by shape instead of fragmenting one per payload."""
    W = w(a, b)
    FEEE = "'0xfeeeeee44046c3f61a8cc081e0918ef0de0a7ffc','0xfeeeeee0e9c10f0484111144ba82788e0b550d91','0xfeeeeeeaea9b3ce71ce8a252aaa11d2dc439cc69'"
    return f"""
WITH s AS (SELECT DISTINCT transaction_hash, internal_index, ifNull(trace_address,'') ta, action_from contract FROM {T} WHERE {W} AND action_type='suicide'),
sp AS (SELECT transaction_hash, internal_index, contract,
        arrayJoin(arrayMap(i -> arrayStringConcat(arraySlice(splitByChar('_', ta), 1, i), '_'), range(length(splitByChar('_', ta))))) p FROM s),
f AS (SELECT transaction_hash, ifNull(trace_address,'') ta, any(action_type) at, any(action_call_type) ct,
        any(if(action_type='create', result_address, ifNull(action_to,''))) callee,
        any(if(ifNull(action_to,'') IN ({FEEE}), '', lower(substring(ifNull(action_input,''),1,10)))) sel,
        max(ifNull(error,'') != '') err
      FROM {T} WHERE {W} AND action_type IN ('call','create') AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s) GROUP BY transaction_hash, ta),
j AS (SELECT sp.transaction_hash tx, sp.internal_index ii, length(splitByChar('_', sp.p)) rank, f.at at, f.err err,
        concat(if(f.at='create', 'create', f.ct), ':', if(f.callee=sp.contract, 'SELF', f.callee), ':', if(f.at='create', '', f.sel)) tok
      FROM sp GLOBAL INNER JOIN f ON sp.transaction_hash=f.transaction_hash AND sp.p=f.ta)
SELECT tx, ii, count() nframes, max(err) reverted, argMax(at, rank) exec_at,
  arrayStringConcat(arrayMap(x -> x.2, arraySort(groupArray((rank, tok)))), '>') path
FROM j GROUP BY tx, ii"""


def run(name, sql):
    out = os.path.join(RAW, name)
    if os.path.exists(out):
        return name, 0.0
    t = time.time()
    for k in range(4):
        r = subprocess.run(["panda", "clickhouse", "query", "clickhouse-raw", sql], capture_output=True, text=True, timeout=300)
        # panda sometimes exits 0 with a JSON {"error": ...} body (a proxy/stream error) instead of TSV: treat as failed.
        if r.returncode == 0 and not r.stdout.lstrip().startswith('{"error"'):
            break
        time.sleep(5)
    else:
        raise RuntimeError(name + ": " + (r.stderr or r.stdout)[-1500:])
    lines = [l for l in r.stdout.splitlines(True) if not l.startswith("Update available")]
    with open(out + ".tmp", "w") as f:
        f.writelines(lines)
    os.rename(out + ".tmp", out)
    return name, time.time() - t


def main():
    os.makedirs(RAW, exist_ok=True)
    gs = [int(x) for x in sys.argv[1:]] or list(range(FIRST // 50000, LAST // 50000 + 1))
    jobs = []
    for g in gs:
        a, b = rng(g)
        jobs += [(f"s_{g}.tsv", sql_s(a, b)), (f"p_{g}.tsv", sql_p(a, b))]
    with cf.ThreadPoolExecutor(2) as ex:
        for fut in cf.as_completed([ex.submit(run, n, q) for n, q in jobs]):
            n, dt = fut.result()
            print(f"{n} {dt:.0f}s", flush=True)


if __name__ == "__main__":
    main()
