#!/usr/bin/env python3
"""Which SELFDESTRUCT payments could a plain value CALL have delivered? Split by family, with the flash-loan round
trips (data/round_trips.tsv: the beneficiary kept less than half) set apart.

    python3 analysis/payability_split.py      # writes analysis/payability_split.json

Reads payability/pairs.tsv (one row per beneficiary x paying contract x family, delivered payments only) and
payability/recipients.tsv (the CALL test at the block before each beneficiary's first and last payment, from the
paying contract, with the same value, at 2,300 and 100,000 gas). A beneficiary counts as "a CALL fails" when the
100,000-gas CALL failed at its first or its last payment; "needs more than 2,300 gas" when the full-gas CALL worked
and the 2,300-gas one failed. Beneficiaries without code accept any CALL and were not simulated.
"""
import collections
import csv
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
P = os.path.dirname(HERE)


def tsv(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


rec = {r["benef"]: r for r in tsv(os.path.join(P, "payability", "recipients.tsv"))}
rt = {(r["beneficiary"], r["sd_contract"]) for r in tsv(os.path.join(P, "data", "round_trips.tsv"))}
rt_benef = {b for b, _ in rt}


def verdict(r):
    kinds = {r["first_kind"], r["last_kind"]}
    if kinds <= {"zero", "no code", "self+no code", ""}:
        return "no code"
    full = [r[k] for k in ("first_full_ok", "last_full_ok") if r[k] != ""]
    low = [r[k] for k in ("first_2300_ok", "last_2300_ok") if r[k] != ""]
    if any(v.lower() in ("false", "0") for v in full):
        return "call fails"
    if any(v.lower() in ("false", "0") for v in low):
        return "needs >2300 gas"
    if full:
        return "call works"
    return "not tested"


out = collections.defaultdict(lambda: collections.Counter())
for p in tsv(os.path.join(P, "payability", "pairs.tsv")):
    if p["delivered"] != "1":
        continue
    fam = p["fam"]
    r = rec.get(p["benef"])
    v = verdict(r) if r else "missing"
    tag = "round trip" if p["benef"] in rt_benef else "real"
    key = f"{fam}|{tag}|{v}"
    out[key]["payments"] += int(p["n"])
    out[key]["eth"] += int(p["wei"]) / 1e18
    out[key]["pairs"] += 1

res = {"by_family_tag_verdict": {k: dict(v) for k, v in sorted(out.items())}}
tot = collections.Counter()
for k, v in out.items():
    fam, tag, verd = k.split("|")
    tot[(tag, verd, "payments")] += v["payments"]
    tot[(tag, verd, "eth")] += v["eth"]
res["totals"] = {f"{a}|{b}|{c}": round(x, 4) for (a, b, c), x in sorted(tot.items())}
real_pay = sum(v for (t, _, c), v in tot.items() if t == "real" and c == "payments")
real_eth = sum(v for (t, _, c), v in tot.items() if t == "real" and c == "eth")
fail_pay = tot[("real", "call fails", "payments")]
fail_eth = tot[("real", "call fails", "eth")]
res["real_payments_call_fails_share"] = fail_pay / real_pay
res["real_eth_call_fails_share"] = fail_eth / real_eth
res["real_payments"] = real_pay
res["real_eth"] = real_eth
with open(os.path.join(HERE, "payability_split.json"), "w") as fh:
    json.dump(res, fh, indent=1)
print(json.dumps(res, indent=1))
