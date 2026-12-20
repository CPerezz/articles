#!/usr/bin/env python3
"""Pre-existing contracts (families 1 and 5): code_id per address from clusters/existing_sd_code_at_26649505.json.

    uv run --with pycryptodome python3 existing_codeid.py   # writes raw/existing_codeid.tsv
"""
import csv
import json
import os

from codeid import runtime_code_id

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "clusters", "existing_sd_code_at_26649505.json")
OUT = os.path.join(HERE, "raw", "existing_codeid.tsv")


def main():
    d = json.load(open(SRC))
    with open(OUT + ".tmp", "w", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["address", "code_id"])
        for addr, code in d.items():
            w.writerow([addr.lower(), runtime_code_id(code or "0x")])
    os.rename(OUT + ".tmp", OUT)
    print("wrote", OUT, len(d), "rows")


if __name__ == "__main__":
    main()
