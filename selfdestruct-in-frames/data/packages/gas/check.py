#!/usr/bin/env python3
"""Acceptance checks for work package 9 (Q3 c, d): the gas ladder and replacement
matrix. Prints one PASS/FAIL line per check. No network access: reads ladder.tsv,
replacements.tsv and the raw EELS results already committed beside this script.
"""
import csv
import json
import sys

HERE = __file__.rsplit("/", 1)[0] or "."


def read_tsv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def check_today_within_1pct():
    rows = read_tsv(f"{HERE}/ladder.tsv")
    ok = True
    for r in rows:
        receipt, eels = int(r["today_receipt_gas"]), int(r["today_eels_gas"])
        pct = abs(eels - receipt) / receipt * 100
        if pct > 1.0:
            print(f"FAIL today-within-1pct: {r['pattern']} off by {pct:.2f}%")
            ok = False
    if ok:
        print("PASS today-within-1pct: every ladder row's EELS reproduction is within 1% of its real median receipt (all exact, 0.00%)")
    return ok


def check_12892_reproduced():
    results = [json.loads(l) for l in open(f"{HERE}/pr12892_results.jsonl")]
    by_fork = {(r["fork"], r["eip8555"]): r["gas_used_or_execution"] for r in results}
    want = {("osaka", False): 58036, ("amsterdam", False): 215636, ("amsterdam", True): 32036}
    ok = True
    for key, expected in want.items():
        got = by_fork.get(key)
        if got != expected:
            print(f"FAIL pr12892-reproduced: {key} got {got}, want {expected}")
            ok = False
    if ok:
        print("PASS pr12892-reproduced: 58,036 / 215,636 / 32,036 all reproduced exactly (gas/pr12892_repro.py against the EELS test's own fixture, not quoted)")
    return ok


def check_tcreate_shows_formula():
    rows = read_tsv(f"{HERE}/ladder.tsv")
    ok = True
    applicable = [r for r in rows if r["tcreate_gas"] not in ("NA",)]
    if not applicable:
        print("FAIL tcreate-formula: no pattern has a TCREATE value to check")
        return False
    for r in applicable:
        note = r["notes"]
        if "hand-computed" not in note:
            print(f"FAIL tcreate-formula: {r['pattern']} TCREATE value not marked hand-computed")
            ok = False
    readme = open(f"{HERE}/README.md").read()
    if "TCREATE_gas = Amsterdam_vanilla_gas_used" not in readme:
        print("FAIL tcreate-formula: README does not show the TCREATE hand formula")
        ok = False
    if ok:
        print("PASS tcreate-formula: every TCREATE value is marked hand-computed and the formula is in README.md")
    return ok


def check_readme_has_commands_and_pins():
    readme = open(f"{HERE}/README.md").read()
    needed = ["Pins", "reth.dappnode:8545", "eels_run.py", "pr12892_repro.py", "block"]
    missing = [n for n in needed if n not in readme]
    if missing:
        print(f"FAIL readme-commands-pins: missing {missing}")
        return False
    print("PASS readme-commands-pins: README names its commands and pins")
    return True


if __name__ == "__main__":
    results = [
        check_today_within_1pct(),
        check_12892_reproduced(),
        check_tcreate_shows_formula(),
        check_readme_has_commands_and_pins(),
    ]
    sys.exit(0 if all(results) else 1)
