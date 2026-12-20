"""Merge the per-chunk beneficiary aggregates (contract1 in 3 block-range chunks, contract2+3 together)
into one row per beneficiary. Run: python3 merge_benef.py > benef_raw.tsv"""
import csv
from collections import defaultdict

agg = defaultdict(lambda: [0, 0, None, None])  # benef -> [n, sumv_wei, first_block, last_block]


def upd(benef, n, sumv, fb, lb):
    row = agg[benef]
    row[0] += n
    row[1] += sumv
    row[2] = fb if row[2] is None else min(row[2], fb)
    row[3] = lb if row[3] is None else max(row[3], lb)


def stitched_lines(path):
    """panda's table writer wraps a long cell at a fixed column width; rejoin any
    continuation line (does not start with '0x' or a known header) onto the previous one."""
    out = []
    with open(path) as f:
        for line in f:
            line = line.rstrip("\n")
            if out and line and not line.startswith(("0x", "benef", "contract")):
                out[-1] += line
            else:
                out.append(line)
    return out


for path in ("benef_c1_parts.tsv", "benef_c23.tsv"):
    lines = stitched_lines(path)
    header = lines[0].split("\t")
    for line in lines[1:]:
        if not line or line.split("\t")[0] in ("benef", "contract"):
            continue
        row = dict(zip(header, line.split("\t")))
        upd(row["benef"], int(row["n"]), int(row["sumv"]), int(row["fb"]), int(row["lb"]))

print("benef\tn_sd\teth\tfirst_block\tlast_block")
for benef, (n, sumv, fb, lb) in sorted(agg.items(), key=lambda kv: -kv[1][1]):
    print(f"{benef}\t{n}\t{sumv / 1e18:.6f}\t{fb}\t{lb}")
