"""Q3 a, step 1: every (beneficiary, self-destructing contract) pair paid by SELFDESTRUCT with value > 0.

Source: Xatu canonical_execution_traces (mainnet), blocks 24,031,780 to 26,649,505, one query per 100k blocks,
2 in flight. Family as data/joined.sql. `delivered` = the transaction succeeded and no frame on the path to the
suicide row (its ancestors by trace_address prefix) has an error, i.e. the ETH really moved.
Out: pairs.tsv (one row per beneficiary, contract, family, delivered).
Run: python3 extract.py
"""
import subprocess, sys, csv, collections
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LO, HI, STEP = 24031780, 26649505, 100000
HERE = Path(__file__).parent
T = "canonical_execution_traces"
F = "meta_network_name='mainnet' AND block_number BETWEEN {lo} AND {hi}"

SQL = f"""
WITH s AS (SELECT DISTINCT block_number, transaction_hash, internal_index, action_from, ifNull(action_to,'') action_to,
             action_value, ifNull(trace_address,'') ta FROM {T} WHERE {F} AND action_type='suicide' AND action_value>0),
c AS (SELECT DISTINCT transaction_hash, result_address FROM {T} WHERE {F} AND action_type='create' AND result_address IS NOT NULL
        AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s)),
tx AS (SELECT DISTINCT transaction_hash, from_address, ifNull(to_address,'') to_address, success FROM canonical_execution_transaction
        WHERE {F} AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s)),
b AS (SELECT DISTINCT block_number, lower(ifNull(author,'')) author FROM canonical_execution_block WHERE {F}),
e AS (SELECT transaction_hash, groupArray(ta) errs FROM (SELECT DISTINCT transaction_hash, ifNull(trace_address,'') ta FROM {T}
        WHERE {F} AND error IS NOT NULL AND error!='' AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s)) GROUP BY transaction_hash),
j AS (SELECT s.block_number blk, s.transaction_hash h, lower(s.action_from) sd, lower(s.action_to) benef, s.action_value v,
  multiIf(startsWith(s.action_from,'0xfeeeeee') OR lower(tx.from_address)=b.author, 1,
          tx.to_address='0x0a252663dbcc0b073063d6420a40319e438cfa59', 2,
          (c.result_address != '') AND tx.to_address='', 3, (c.result_address != ''), 4, 5) fam,
  (tx.success=1 AND NOT arrayExists(x -> x='' OR startsWith(concat(s.ta,'_'), concat(x,'_')), e.errs)) delivered
  FROM s GLOBAL LEFT JOIN c ON s.transaction_hash=c.transaction_hash AND s.action_from=c.result_address
  GLOBAL LEFT JOIN tx ON s.transaction_hash=tx.transaction_hash
  GLOBAL LEFT JOIN b ON s.block_number=b.block_number
  GLOBAL LEFT JOIN e ON s.transaction_hash=e.transaction_hash)
SELECT benef, sd, fam, delivered, count() n, toString(sum(v)) wei, min(blk) first_block, max(blk) last_block,
  argMin(h, blk) first_tx, argMax(h, blk) last_tx, toString(argMin(v, blk)) first_wei, toString(argMax(v, blk)) last_wei
FROM j GROUP BY benef, sd, fam, delivered
"""


def run(lo):
    hi = min(lo + STEP - 1, HI)
    out = HERE / f"parts/pairs_{lo}.tsv"
    if out.exists():
        return out
    for attempt in range(3):
        p = subprocess.run(["panda", "clickhouse", "query", "clickhouse-raw", SQL.format(lo=lo, hi=hi)],
                           capture_output=True, text=True)
        if p.returncode == 0 and p.stdout.startswith("benef"):
            out.write_text(p.stdout)
            return out
        print(lo, "retry", attempt, p.stderr[-300:], file=sys.stderr)
    raise SystemExit(f"range {lo} failed")


if __name__ == "__main__":
    (HERE / "parts").mkdir(exist_ok=True)
    with ThreadPoolExecutor(2) as ex:
        parts = list(ex.map(run, range(LO, HI + 1, STEP)))
    # merge: a pair can span ranges
    agg = {}
    for p in parts:
        for r in csv.DictReader(p.open(), delimiter="\t"):
            k = (r["benef"], r["sd"], r["fam"], r["delivered"])
            r = {**r, "n": int(r["n"]), "wei": int(r["wei"]), "first_block": int(r["first_block"]), "last_block": int(r["last_block"])}
            a = agg.get(k)
            if a is None:
                agg[k] = r
                continue
            a["n"] += r["n"]; a["wei"] += r["wei"]
            if r["first_block"] < a["first_block"]:
                a.update(first_block=r["first_block"], first_tx=r["first_tx"], first_wei=r["first_wei"])
            if r["last_block"] > a["last_block"]:
                a.update(last_block=r["last_block"], last_tx=r["last_tx"], last_wei=r["last_wei"])
    cols = ["benef", "sd", "fam", "delivered", "n", "wei", "first_block", "last_block", "first_tx", "last_tx", "first_wei", "last_wei"]
    with open(HERE / "pairs.tsv", "w") as f:
        w = csv.DictWriter(f, cols, delimiter="\t", extrasaction="ignore")
        w.writeheader()
        for k in sorted(agg):
            w.writerow(agg[k])
    tot = collections.Counter()
    for a in agg.values():
        tot[(a["fam"], a["delivered"])] += a["n"]
    print(len(agg), "pairs;", len({k[0] for k in agg}), "beneficiaries;", dict(tot))
