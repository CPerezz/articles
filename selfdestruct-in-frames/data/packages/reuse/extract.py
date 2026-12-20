"""Create-and-destroy pairs (a contract created and SELFDESTRUCTed in one transaction), Cancun (19,426,587) to
26,649,505, from Xatu traces through panda. One JSON per block range in pairs/; at most 2 queries in flight.
Usage: uv run python extract.py [STEP]"""
import concurrent.futures as cf
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "clusters"))
from sdlib import Q  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
CANCUN, LAST = 19426587, 26649505
OUT = os.path.join(HERE, "pairs")

SQL = """
WITH s AS (SELECT DISTINCT block_number, transaction_index, transaction_hash, internal_index, action_from, action_to,
    toString(action_value) v, ifNull(trace_address,'') ta, ifNull(error,'') serr FROM T WHERE {W} AND action_type='suicide'),
c AS (SELECT transaction_hash, result_address, min(internal_index) ci, any(action_from) factory, any(ifNull(trace_address,'')) cta,
    any(trace_address IS NULL) ctop, toString(any(cityHash64(substring(ifNull(action_init,''),1,402)))) iph,
    any(intDiv(length(ifNull(result_code,'0x'))-2,2)) clen, toString(any(cityHash64(ifNull(result_code,'')))) ch
    FROM T WHERE {W} AND action_type='create' AND result_address IS NOT NULL
    AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s) GROUP BY transaction_hash, result_address),
top AS (SELECT transaction_hash, any(action_from) sender, any(ifNull(action_to,'')) entry, any(ifNull(error,'')) terr
    FROM T WHERE {W} AND trace_address IS NULL AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM c) GROUP BY transaction_hash),
er AS (SELECT transaction_hash, groupUniqArray(ifNull(trace_address,'')) errs FROM T WHERE {W} AND ifNull(error,'')!=''
    AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM c) GROUP BY transaction_hash)
SELECT s.block_number b, s.transaction_index ti, s.transaction_hash tx, s.internal_index si, s.action_from addr, s.action_to benef, s.v v,
  s.ta ta, s.serr serr, c.ci ci, c.factory factory, c.cta cta, c.ctop ctop, c.iph iph, c.clen clen, c.ch ch,
  top.sender sender, top.entry entry, top.terr terr, er.errs errs
FROM s GLOBAL INNER JOIN c ON s.transaction_hash=c.transaction_hash AND s.action_from=c.result_address
GLOBAL LEFT JOIN top ON s.transaction_hash=top.transaction_hash
GLOBAL LEFT JOIN er ON s.transaction_hash=er.transaction_hash
"""


def run(a, b):
    path = os.path.join(OUT, f"{a}.json")
    if os.path.exists(path):
        return a, "cached"
    W = f"meta_network_name='mainnet' AND block_number BETWEEN {a} AND {b}"
    try:
        d = Q(SQL.replace("{W}", W).replace(" T ", " canonical_execution_traces "))
    except RuntimeError as e:
        if b - a < 20000:
            raise
        m = (a + b) // 2  # too slow (HTTP 524): split
        run(a, m)
        run(m + 1, b)
        parts = [json.load(open(os.path.join(OUT, f"{x}.json"))) for x in (a, m + 1)]
        d = {"columns": parts[0]["columns"], "rows": parts[0]["rows"] + parts[1]["rows"]}
        for x in (a, m + 1):
            os.remove(os.path.join(OUT, f"{x}.json"))
        print(f"split {a}-{b}: {str(e)[:80]}", flush=True)
    d["range"] = [a, b]
    json.dump(d, open(path + ".tmp", "w"))
    os.replace(path + ".tmp", path)
    return a, len(d["rows"])


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    step = int(sys.argv[1]) if len(sys.argv) > 1 else 250000
    rngs = [(a, min(a + step - 1, LAST)) for a in range(CANCUN, LAST + 1, step)]
    with cf.ThreadPoolExecutor(2) as ex:
        for a, n in ex.map(lambda r: run(*r), rngs):
            print(a, n, flush=True)
