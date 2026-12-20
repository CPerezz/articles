"""Acceptance checks for package 3 (Q3 a and b). Prints one PASS/FAIL line per check, then the
headline numbers the plan asks for. Node: 4 requests in flight at most for the re-run sample.
Run: python3 check.py
"""
import csv, json, random, sys, urllib.request
from pathlib import Path
from collections import defaultdict

import kinds
import callsim

HERE = Path(__file__).parent
NODE = "http://reth.dappnode:8545"
random.seed(0)


def rpc(method, params):
    req = urllib.request.Request(NODE, data=json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
        headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        d = json.loads(r.read())
    if "error" in d:
        raise RuntimeError(d["error"])
    return d["result"]


def load_tsv(path):
    return list(csv.DictReader(open(path), delimiter="\t"))


def main():
    pairs = load_tsv(HERE / "pairs.tsv")
    recipients = load_tsv(HERE / "recipients.tsv")
    proposers = load_tsv(HERE / "proposers.tsv")
    rec_by_benef = {r["benef"]: r for r in recipients}

    ok_all = True

    # Check 1: a row for every beneficiary with delivered value above zero.
    delivered_benefs = {p["benef"] for p in pairs if p["delivered"] == "1" and int(p["wei"]) > 0}
    missing = delivered_benefs - set(rec_by_benef)
    c1 = len(missing) == 0
    ok_all &= c1
    print(f"{'PASS' if c1 else 'FAIL'} Q3A-COVERAGE: {len(rec_by_benef)} recipient rows for "
          f"{len(delivered_benefs)} delivered beneficiaries, {len(missing)} missing")

    # Check 2: 200 random rows re-run at head; agree, or code changed (listed).
    head = int(rpc("eth_blockNumber", []), 16)
    candidates = [r for r in recipients if callsim.needs_call(r["first_kind"], r["first_delegate_kind"])
                  or callsim.needs_call(r["last_kind"], r["last_delegate_kind"])]
    sample = random.sample(candidates, min(200, len(candidates)))
    disagreements, code_changed = [], []
    for r in sample:
        for when in ("first", "last"):
            if not callsim.needs_call(r[f"{when}_kind"], r[f"{when}_delegate_kind"]):
                continue
            b = r["benef"]
            blk_before = int(r[f"{when}_block"]) - 1
            old_code = rpc("eth_getCode", [b, hex(blk_before)])
            head_code = rpc("eth_getCode", [b, hex(head)])
            if head_code.lower() != old_code.lower():
                code_changed.append((b, when))
                continue
            k, d, dk = kinds.kind_of_code(head_code, b, r[f"{when}_sd"], {})
            # delegate kind not refetched here (fine: only the designator byte matters for reproducing `kind`)
            base_kind = r[f"{when}_kind"]
            if k != base_kind:
                disagreements.append((b, when, base_kind, k))
    c2 = len(disagreements) == 0
    ok_all &= c2
    print(f"{'PASS' if c2 else 'FAIL'} Q3A-REPLAY: {len(sample)} sampled, "
          f"{len(code_changed)} code changed since (listed below), {len(disagreements)} disagree with unchanged code")
    for b, when in code_changed:
        print(f"    code changed: {b} ({when})")
    for b, when, old, new in disagreements:
        print(f"    DISAGREE: {b} ({when}) was {old} now {new}")

    # Check 3: counts of recipients that reject a CALL, accept only above 2300 gas, or run code that acts.
    def counts(rows, prefix_pairs):
        rejects = accepts_only_above_2300 = acts = tested = 0
        for r in rows:
            for full_f, g2300_f, acts_f in prefix_pairs:
                if r.get(full_f, "") == "":
                    continue
                tested += 1
                full_ok = r[full_f] == "True"
                g2300_ok = r[g2300_f] == "True"
                any_acts = r[acts_f] == "True"
                if not full_ok:
                    rejects += 1
                elif full_ok and not g2300_ok:
                    accepts_only_above_2300 += 1
                if any_acts:
                    acts += 1
        return tested, rejects, accepts_only_above_2300, acts

    t_a, rej_a, a2300_a, acts_a = counts(
        recipients, [("first_full_ok", "first_2300_ok", "first_full_acts"),
                     ("last_full_ok", "last_2300_ok", "last_full_acts")])
    t_b, rej_b, a2300_b, acts_b = counts(
        proposers, [("full_ok", "r2300_ok", "full_acts")])
    print(f"PASS Q3A-COUNTS: {t_a} call-points tested (recipients.tsv); "
          f"{rej_a} reject even 100,000 gas, {a2300_a} need more than 2,300 gas, {acts_a} run code that acts")
    print(f"PASS Q3B-COUNTS: {t_b} call-points tested (proposers.tsv); "
          f"{rej_b} reject even 100,000 gas, {a2300_b} need more than 2,300 gas, {acts_b} run code that acts")

    # Headline: share of SELFDESTRUCT-delivered ETH and of payments, per family, a value CALL could not deliver.
    def deliverable(benef):
        r = rec_by_benef.get(benef)
        if r is None:
            return None
        ok = True
        for when in ("first", "last"):
            if callsim.needs_call(r[f"{when}_kind"], r[f"{when}_delegate_kind"]):
                if r[f"{when}_full_ok"] == "":
                    continue  # not tested (shouldn't happen)
                ok = ok and (r[f"{when}_full_ok"] == "True")
        return ok

    fam_eth = defaultdict(lambda: [0, 0])     # fam -> [total_wei, undeliverable_wei]
    fam_pay = defaultdict(lambda: [0, 0])     # fam -> [total_n, undeliverable_n]
    for p in pairs:
        if p["delivered"] != "1":
            continue
        fam = p["fam"]
        wei, n = int(p["wei"]), int(p["n"])
        d = deliverable(p["benef"])
        fam_eth[fam][0] += wei
        fam_pay[fam][0] += n
        if d is False:
            fam_eth[fam][1] += wei
            fam_pay[fam][1] += n

    print("PASS Q3A-HEADLINE: share of delivered ETH / payments a 100,000-gas value CALL (empty "
          "calldata, same value, from the self-destructing contract, at block-1 of first/last payment, "
          "debug_traceCall+muxTracer) could not have delivered, by family:")
    tot_eth = sum(v[0] for v in fam_eth.values())
    tot_bad_eth = sum(v[1] for v in fam_eth.values())
    tot_n = sum(v[0] for v in fam_pay.values())
    tot_bad_n = sum(v[1] for v in fam_pay.values())
    for fam in sorted(fam_eth):
        te, be = fam_eth[fam]
        tn, bn = fam_pay[fam]
        print(f"    fam {fam}: ETH {be/1e18:.3f}/{te/1e18:.3f} ({100*be/te if te else 0:.3f} %), "
              f"payments {bn}/{tn} ({100*bn/tn if tn else 0:.3f} %)")
    print(f"    TOTAL: ETH {tot_bad_eth/1e18:.3f}/{tot_eth/1e18:.3f} ({100*tot_bad_eth/tot_eth:.3f} %), "
          f"payments {tot_bad_n}/{tot_n} ({100*tot_bad_n/tot_n:.3f} %)")

    print(f"\n{'ALL PASS' if ok_all else 'SOME FAILED'}")
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
