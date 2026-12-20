"""Join recipients.tsv (RPC classification, top 2000 by ETH) with benef_raw.tsv (eth, n_sd per beneficiary)
and report ETH and payment-count shares per class, against the full window's totals.
Run: python3 classes.py > classes.tsv"""
import csv

TOTAL_ETH = 46970.38971249279  # benef_raw.tsv, all 34,999 beneficiaries, cross-checked against data/feee.tsv
TOTAL_N = 1659766

benef = {}
with open("benef_raw.tsv") as f:
    for row in csv.DictReader(f, delimiter="\t"):
        benef[row["benef"]] = (float(row["eth"]), int(row["n_sd"]))

agg = {}  # class -> [eth, n, count_of_recipients]
with open("recipients.tsv") as f:
    for row in csv.DictReader(f, delimiter="\t"):
        eth, n = benef[row["benef"]]
        c = agg.setdefault(row["class"], [0.0, 0, 0])
        c[0] += eth
        c[1] += n
        c[2] += 1

print("class\trecipients\teth\tn_payments\tpct_of_total_eth\tpct_of_total_payments")
cov_eth = cov_n = 0.0
for c, (eth, n, cnt) in sorted(agg.items(), key=lambda kv: -kv[1][0]):
    cov_eth += eth
    cov_n += n
    print(f"{c}\t{cnt}\t{eth:.3f}\t{n}\t{eth / TOTAL_ETH * 100:.3f}\t{n / TOTAL_N * 100:.3f}")
print(f"# sample = top 2000 of 34,999 beneficiaries by ETH, covering {cov_eth / TOTAL_ETH * 100:.1f}% of "
      f"{TOTAL_ETH:.1f} ETH and {cov_n / TOTAL_N * 100:.1f}% of {TOTAL_N} payments (benef_raw.tsv)")
