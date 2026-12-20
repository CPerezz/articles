"""Q3 b: every proposer fee recipient of the window = family-1 (builder payment) beneficiaries from
recipients.tsv, union the coinbase of every block that has no family-1 SELFDESTRUCT payment. Same
kind classification as kinds.py, same CALL test as callsim.py but at a fixed value (the window's
median family-1 payment) and a fixed `from` (the push-model's own sender,
0xfeeeeee44046c3f61a8cc081e0918ef0de0a7ffc), at block-1 of one of the recipient's own blocks (its
first builder-payment block if it has one, else the latest block where it was coinbase with no
builder payment).
Run: python3 proposers.py
"""
import csv, subprocess, sys, json
from pathlib import Path
from collections import Counter

import kinds
import callsim

HERE = Path(__file__).parent
LO, HI, STEP = 24031780, 26649505, 100000
BUILDER = "0xfeeeeee44046c3f61a8cc081e0918ef0de0a7ffc"
MEDIAN_WEI = 2717860810000046  # quantileExact(0.5) over 1,659,751 family-1 payments, whole window

SQL = """
WITH s AS (SELECT DISTINCT block_number, transaction_hash, action_from FROM canonical_execution_traces
    WHERE meta_network_name='mainnet' AND block_number BETWEEN {lo} AND {hi} AND action_type='suicide' AND action_value>0),
tx AS (SELECT DISTINCT transaction_hash, from_address FROM canonical_execution_transaction
    WHERE meta_network_name='mainnet' AND block_number BETWEEN {lo} AND {hi} AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s)),
b AS (SELECT DISTINCT block_number, lower(ifNull(author,'')) author FROM canonical_execution_block
    WHERE meta_network_name='mainnet' AND block_number BETWEEN {lo} AND {hi}),
bf AS (SELECT b.block_number blk, b.author author,
    max(ifNull(startsWith(s.action_from,'0xfeeeeee') OR lower(tx.from_address)=b.author, 0)) has_payment
  FROM b LEFT JOIN s ON b.block_number=s.block_number LEFT JOIN tx ON s.transaction_hash=tx.transaction_hash
  GROUP BY b.block_number, b.author)
SELECT author, countIf(has_payment=0) n_no_payment, maxIf(blk, has_payment=0) max_no_payment_blk, count() n_blocks
FROM bf GROUP BY author
"""


def _fetch_one(lo):
    hi = min(lo + STEP - 1, HI)
    out = HERE / f"parts/authors_{lo}.tsv"
    if not out.exists():
        p = subprocess.run(["panda", "clickhouse", "query", "clickhouse-raw", SQL.format(lo=lo, hi=hi)],
                           capture_output=True, text=True)
        if p.returncode != 0 or not p.stdout.startswith("author"):
            raise SystemExit(f"range {lo} failed: {p.stderr[-300:]}")
        out.write_text(p.stdout)
    return out


def fetch_no_payment_authors():
    from concurrent.futures import ThreadPoolExecutor
    agg = {}
    with ThreadPoolExecutor(2) as ex:
        outs = list(ex.map(_fetch_one, range(LO, HI + 1, STEP)))
    for out in outs:
        for r in csv.DictReader(out.open(), delimiter="\t"):
            a = agg.setdefault(r["author"], {"n_no_payment": 0, "max_no_payment_blk": 0, "n_blocks": 0})
            a["n_no_payment"] += int(r["n_no_payment"])
            a["n_blocks"] += int(r["n_blocks"])
            if r["max_no_payment_blk"] and int(r["max_no_payment_blk"]) > a["max_no_payment_blk"]:
                a["max_no_payment_blk"] = int(r["max_no_payment_blk"])
    return agg


def load_fam1_beneficiaries():
    out = {}
    for r in csv.DictReader(open(HERE / "recipients.tsv"), delimiter="\t"):
        if "1" in r["fams"].split(","):
            out[r["benef"]] = int(r["first_block"])
    return out


COLS = ["author", "role", "ref_block", "n_no_payment_blocks", "n_blocks_as_coinbase",
        "kind", "delegate", "delegate_kind",
        "full_ok", "full_gas", "full_acts", "r2300_ok", "r2300_gas", "r2300_acts", "notes"]


def main():
    (HERE / "parts").mkdir(exist_ok=True)
    no_pay = fetch_no_payment_authors()
    fam1 = load_fam1_beneficiaries()
    print(len(no_pay), "distinct coinbases in window;", len(fam1), "fam-1 beneficiaries", file=sys.stderr)

    recipients = {}  # author -> dict
    for a, info in no_pay.items():
        if info["n_no_payment"] == 0:
            continue
        recipients[a] = {"author": a, "role": "coinbase_no_payment", "ref_block": info["max_no_payment_blk"],
                          "n_no_payment_blocks": info["n_no_payment"], "n_blocks_as_coinbase": info["n_blocks"]}
    for b, fb in fam1.items():
        if b in recipients:
            recipients[b]["role"] = "both"
        else:
            nb = no_pay.get(b, {"n_no_payment": 0, "n_blocks": 0})
            recipients[b] = {"author": b, "role": "fam1_beneficiary", "ref_block": fb,
                              "n_no_payment_blocks": nb["n_no_payment"], "n_blocks_as_coinbase": nb["n_blocks"]}

    print(len(recipients), "union proposer fee recipients", file=sys.stderr)

    # classify kind at ref_block-1
    pairs = [(a, r["ref_block"] - 1) for a, r in recipients.items()]
    codes = kinds.batch_get_code(pairs)
    need_delegate = set()
    for a, r in recipients.items():
        c = codes.get((a, r["ref_block"] - 1), "0x")
        if c.lower().startswith("0xef0100") and len(c) == 2 + 2 * 23:
            need_delegate.add(("0x" + c[8:48], r["ref_block"] - 1))
    delegate_codes = kinds.batch_get_code(list(need_delegate)) if need_delegate else {}

    for a, r in recipients.items():
        blk = r["ref_block"] - 1
        code = codes.get((a, blk), "0x")
        dcodes = {addr: delegate_codes.get((addr, b2), "0x") for (addr, b2) in need_delegate if b2 == blk}
        k, d, dk = kinds.kind_of_code(code, a, BUILDER, dcodes)
        r.update(kind=k, delegate=d, delegate_kind=dk)
        for c in COLS:
            r.setdefault(c, "")

    # CALL test for every recipient whose kind needs it
    tasks = []
    for a, r in recipients.items():
        if not callsim.needs_call(r["kind"], r["delegate_kind"]):
            continue
        blk = r["ref_block"] - 1
        for label, gas in callsim.GAS_LEVELS:
            tasks.append(((a, label), callsim.traceCall_params(BUILDER, a, MEDIAN_WEI, blk, gas)))
    print(len(tasks), "trace calls", file=sys.stderr)
    results = {}
    BATCH = 20
    for i in range(0, len(tasks), BATCH):
        chunk = tasks[i:i + BATCH]
        try:
            results.update(callsim.run_batch(chunk))
        except Exception as e:
            for key, p in chunk:
                try:
                    results.update(callsim.run_batch([(key, p)]))
                except Exception as e2:
                    results[key] = {"__error__": str(e2)}
        if (i // BATCH) % 100 == 0:
            print(i, "/", len(tasks), file=sys.stderr)

    for a, r in recipients.items():
        for label, field in (("2300", "r2300"), ("full", "full")):
            key = (a, label)
            if key not in results:
                continue
            ok, gas_used, acts, note = callsim.summarize(results[key], BUILDER, a)
            r[f"{field}_ok"] = ok
            r[f"{field}_gas"] = gas_used
            r[f"{field}_acts"] = acts
            if note and not r.get("notes"):
                r["notes"] = f"{label}: {note}"

    with open(HERE / "proposers.tsv", "w", newline="") as f:
        w = csv.DictWriter(f, COLS, delimiter="\t", extrasaction="ignore")
        w.writeheader()
        for a in sorted(recipients):
            w.writerow(recipients[a])
    print(Counter(r["role"] for r in recipients.values()))
    print(Counter(r["kind"] for r in recipients.values()))


if __name__ == "__main__":
    main()
