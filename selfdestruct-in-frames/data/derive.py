#!/usr/bin/env python3
"""Builds the small tables in this folder from the study's working folders.

    STUDY=/path/to/study PRIVATE_EXCLUDE=/path/to/list uv run --with duckdb python derive.py

STUDY holds the packages listed in README.md (base/, counterfactual/, payability/, reuse/, gas/, builders/,
replay-verification/, analysis/). PRIVATE_EXCLUDE, if set, names a file of identifiers (one per line) that no
public file may carry: rows and scripts that hold one are left out. The flash-loan round trips
(data/round_trips.tsv of the study) are left out of the replay results in any case. Stdlib and DuckDB.
Window: mainnet blocks 24,031,780 to 26,649,505 (2025-12-17 to 2026-12-17).
"""
import collections
import csv
import json
import os
import shutil
import sys

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
STUDY = os.environ.get("STUDY")
if not STUDY:
    sys.exit("set STUDY to the study's folder")
FIRST, LAST = 24031780, 26649505


def tsv(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def write_tsv(name, cols, rows):
    with open(os.path.join(HERE, name), "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(cols)
        w.writerows(rows)
    print("wrote", name)


def copy(src, name):
    shutil.copyfile(os.path.join(STUDY, src), os.path.join(HERE, name))
    print("wrote", name)


# headline statistics of the base feature table, and the payability split (scripts in scripts/)
copy("analysis/summary_stats.json", "summary_stats.json")
copy("analysis/payability_split.json", "payability_split.json")
copy("replay-verification/matrix.tsv", "replay_matrix.tsv")
copy("gas/ladder.tsv", "gas_ladder.tsv")
copy("gas/replacements.tsv", "gas_replacements.tsv")
copy("builders/classes.tsv", "builder_recipient_classes.tsv")
copy("builders/gas.tsv", "builder_gas.tsv")
copy("builders/contracts.tsv", "builder_contracts.tsv")
for f in ("fam_daily.tsv", "txcount.tsv", "fam.tsv", "eth_usd_kraken_daily.tsv", "joined.sql"):
    copy(os.path.join("data", f), f)

# every proposer fee recipient of the window, by whether a value CALL from the forwarder reaches it
cls = collections.Counter()
for r in tsv(os.path.join(STUDY, "payability", "proposers.tsv")):
    if r["kind"] in ("zero", "no code"):
        v = "no code"
    elif r["full_ok"].lower() in ("false", "0"):
        v = "rejects a CALL"
    elif r["r2300_ok"].lower() in ("false", "0"):
        v = "needs more than 2,300 gas"
    elif r["full_ok"]:
        v = "accepts 2,300 gas"
    else:
        v = "not tested: " + r["kind"]
    cls[v] += 1
write_tsv("proposer_classes.tsv", ["class", "fee_recipients"], sorted(cls.items(), key=lambda kv: -kv[1]))

# rule A and B on real transactions: outcome counts by kind of row. The flash-loan round trips are left out of the
# public results (the study's private notes cover them); "top" rows are the year's largest transfers.
_rt = tsv(os.path.join(STUDY, "data", "round_trips.tsv"))
round_trips = {r["transaction_hash"] for r in _rt}
EXCLUDE = set()
if os.environ.get("PRIVATE_EXCLUDE"):
    EXCLUDE = {ln.strip().lower() for ln in open(os.environ["PRIVATE_EXCLUDE"]) if ln.strip() and not ln.startswith("#")}
keep, counts = [], collections.Counter()
for line in open(os.path.join(STUDY, "counterfactual", "results.jsonl")):
    r = json.loads(line)
    kind = r["cluster"].split("-")[0]
    if kind == "round" or r["hash"] in round_trips or any(a in line.lower() for a in EXCLUDE):
        continue
    if kind in ("sample", "top"):
        kind = r["cluster"]
    elif kind in ("ip", "op", "ex"):
        kind = f"{kind}-fam{r['cluster'].split('-')[1]}"
    else:
        kind = f"seed-fam{kind}"
    counts[(kind, r["outcome_A"], r["outcome_B"], r["control_match"])] += 1
    keep.append(line)
write_tsv("counterfactual_outcomes.tsv", ["rows", "outcome_A", "outcome_B", "control_match", "transactions"],
          [list(k) + [v] for k, v in sorted(counts.items())])
with open(os.path.join(HERE, "counterfactual_results.jsonl"), "w") as fh:
    fh.writelines(keep)
print("wrote counterfactual_results.jsonl", len(keep))

# address reuse and what rules B and D would leave behind
sql = f"""
SELECT count(*) deletions, count(DISTINCT addr) addresses, count(*) FILTER (WHERE rn >= 2) recreations,
       count(DISTINCT addr) FILTER (WHERE rn >= 2) recreated_addresses, count(DISTINCT factory) FILTER (WHERE rn >= 2) factories,
       sum(v) FILTER (WHERE rn >= 2) / 1e18 eth_out_by_recreations,
       quantile_cont(b - prev_b, 0.5) FILTER (WHERE rn >= 2) median_blocks_since_previous_sweep,
       quantile_cont(b - prev_b, 0.9) FILTER (WHERE rn >= 2) p90_blocks_since_previous_sweep
FROM '{os.path.join(STUDY, "reuse", "sweeps.parquet")}' WHERE b BETWEEN {FIRST} AND {LAST}"""
con = duckdb.connect()
con.sql("SET memory_limit='3GB'")
cur = con.sql(sql)
reuse = dict(zip(cur.columns, cur.fetchall()[0]))
res = tsv(os.path.join(STUDY, "reuse", "residue.tsv"))
reuse["residue_accounts"] = sum(int(r["n_accounts"]) for r in res)
reuse["residue_accounts_without_code"] = sum(int(r["n_accounts"]) for r in res if r["code_empty"] == "1")
reuse["residue_slot_writes"] = sum(int(r["n_slot_writes"]) for r in res)
sec = tsv(os.path.join(STUDY, "reuse", "second-creation.tsv"))
reuse["second_creation_operators"] = len(sec)
reuse["second_creation_reverts"] = sum(1 for r in sec if r["sim_status"] == "0x0")
tp = tsv(os.path.join(STUDY, "reuse", "third-party.tsv"))
reuse["third_party_operators"] = len(tp)
reuse["third_party_anyone_can_trigger"] = sum(1 for r in tp if r["sim_status"] == "0x1")
ce = tsv(os.path.join(STUDY, "reuse", "rule_ce.tsv"))
reuse["rule_ce"] = ce
with open(os.path.join(HERE, "reuse_summary.json"), "w") as fh:
    json.dump(reuse, fh, indent=1)
print("wrote reuse_summary.json")

# re-creation per operator, without the column that says whose sweep a stranger can start (the study keeps it)
rec = tsv(os.path.join(STUDY, "reuse", "recreation.tsv"))
cols = [c for c in rec[0] if not c.startswith(("third_party", "anyone_can"))]
write_tsv("recreation_by_operator.tsv", cols, [[r[c] for c in cols] for r in rec])
copy("reuse/residue_yearly.tsv", "residue_yearly.tsv")
copy("reuse/rule_ce.tsv", "rule_ce.tsv")
copy("base/holes.md", "completeness.md")

# the scripts behind every table, by package; a file that holds an excluded identifier or a round-trip
# transaction is left out
SENSITIVE = tuple(EXCLUDE | {h.lower() for h in round_trips})
SCRIPTS = {
    "base": ["extract.py", "codeid.py", "init_sample.py", "existing_codeid.py", "benef_kind.py", "build.py",
             "cluster.py", "monthly.py", "complete.py", "check.py"],
    "replay-verification": ["run.sh", "matrix.tsv", "patches/rule-A-pr4199-hook-and-test.patch",
                            "patches/rule-B.patch", "patches/rule-C.patch", "patches/rule-Cplus.patch",
                            "patches/rule-E.patch", "patches/rule-T-base-hook-and-test.patch"],
    "counterfactual": ["harness/run.py", "harness/trace.py", "harness/test_frame_revert.py", "harness/check.sh",
                       "harness/README.md"],
    "payability": ["extract.py", "kinds.py", "callsim.py", "proposers.py", "check.py"],
    "reuse": ["extract.py", "build.py", "balances.py", "residue.py", "second_creation.py", "rule_ce.py",
              "build_recreation.py", "check.py"],
    "gas": ["eels_run.py", "pr12892_repro.py", "check.py", "README.md", "ladder.tsv", "replacements.tsv"],
    "builders": ["disasm.py", "disasm.txt", "classify.py", "merge_benef.py", "median_query.py", "classes.py",
                 "spec_quotes.txt"],
    "dormant": ["census.py", "ens.py", "witness.py", "xen.py"],
}
skipped = []
for pkg, files in SCRIPTS.items():
    for f in files:
        src = os.path.join(STUDY, pkg, f)
        if not os.path.exists(src):
            skipped.append(f"{pkg}/{f} (missing)")
            continue
        body = open(src, encoding="utf-8", errors="replace").read()
        if any(s in body.lower() for s in SENSITIVE):
            skipped.append(f"{pkg}/{f} (names a private lead)")
            continue
        dst = os.path.join(HERE, "packages", pkg, f)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
print("copied package scripts; skipped:", skipped or "none")
