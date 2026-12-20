"""Q3 a, step 2: beneficiary table with code kind at first and last payment block.

Reads pairs.tsv (from extract.py), collapses to one row per beneficiary (its overall first and
last delivered payment, whichever contract paid it), and classifies the account at block-1 of
each via eth_getCode on the archive node, batched. Writes recipients.tsv early so builders/ can
read the `kind` columns while callsim.py fills the CALL columns in later.
Run: python3 kinds.py
"""
import csv, json, urllib.request
from pathlib import Path

HERE = Path(__file__).parent
NODE = "http://reth.dappnode:8545"
PRECOMPILES = {i for i in range(1, 0x12)} | {0x100}
ZERO = "0x0000000000000000000000000000000000000000"
BATCH = 300


def _post(body, timeout):
    req = urllib.request.Request(NODE, data=json.dumps(body).encode(),
                                  headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def batch_get_code(pairs):
    """pairs: list of (addr, block). Returns {(addr, block): code}."""
    import time
    out = {}
    uniq = sorted(set(pairs))
    for i in range(0, len(uniq), BATCH):
        chunk = uniq[i:i + BATCH]
        body = [{"jsonrpc": "2.0", "id": j, "method": "eth_getCode", "params": [a, hex(blk)]}
                for j, (a, blk) in enumerate(chunk)]
        for attempt in range(4):
            try:
                resp = _post(body, 90)
                break
            except Exception as e:
                if attempt == 3:
                    raise
                time.sleep(2 * (attempt + 1))
        by_id = {d["id"]: d for d in resp}
        for j, (a, blk) in enumerate(chunk):
            d = by_id[j]
            if "error" in d:
                raise RuntimeError((a, blk, d["error"]))
            out[(a, blk)] = d["result"]
    return out


def kind_of_code(code, addr, sd, delegate_codes):
    addr = addr.lower()
    if addr == ZERO:
        return "zero", "", ""
    try:
        n = int(addr, 16)
    except ValueError:
        n = -1
    if n in PRECOMPILES:
        return "precompile", "", ""
    self_ = addr == sd.lower()
    tag = "self+" if self_ else ""
    if code in ("0x", ""):
        return tag + "no code" if self_ else "no code", "", ""
    if code.lower().startswith("0xef0100") and len(code) == 2 + 2 * 23:
        delegate = "0x" + code[8:48]
        dcode = delegate_codes.get(delegate, "0x")
        dkind = "no code" if dcode in ("0x", "") else "contract"
        return tag + "7702", delegate, dkind
    return tag + "contract", "", ""


def load_pairs():
    """One row per beneficiary: overall first and last delivered payment across all its sd contracts."""
    agg = {}
    for r in csv.DictReader(open(HERE / "pairs.tsv"), delimiter="\t"):
        if r["delivered"] != "1":
            continue
        b = r["benef"]
        a = agg.setdefault(b, {"n_contracts": 0, "n_payments": 0, "total_wei": 0,
                                "fams": set(), "first_block": None, "last_block": None})
        a["n_contracts"] += 1
        a["n_payments"] += int(r["n"])
        a["total_wei"] += int(r["wei"])
        a["fams"].add(r["fam"])
        fb, lb = int(r["first_block"]), int(r["last_block"])
        if a["first_block"] is None or fb < a["first_block"]:
            a.update(first_block=fb, first_sd=r["sd"], first_wei=int(r["first_wei"]), first_tx=r["first_tx"])
        if a["last_block"] is None or lb > a["last_block"]:
            a.update(last_block=lb, last_sd=r["sd"], last_wei=int(r["last_wei"]), last_tx=r["last_tx"])
    return agg


COLS = ["benef", "n_contracts", "n_payments", "total_wei", "fams",
        "first_block", "first_sd", "first_wei", "first_tx", "first_kind", "first_delegate", "first_delegate_kind",
        "last_block", "last_sd", "last_wei", "last_tx", "last_kind", "last_delegate", "last_delegate_kind",
        "first_full_ok", "first_full_gas", "first_full_acts",
        "first_2300_ok", "first_2300_gas", "first_2300_acts",
        "last_full_ok", "last_full_gas", "last_full_acts",
        "last_2300_ok", "last_2300_gas", "last_2300_acts", "notes"]


def classify_all(agg):
    primary = []
    for b, a in agg.items():
        primary.append((b, a["first_block"] - 1))
        primary.append((b, a["last_block"] - 1))
    codes = batch_get_code(primary)

    need_delegate = set()
    for b, a in agg.items():
        for when, blk in (("first", a["first_block"] - 1), ("last", a["last_block"] - 1)):
            c = codes.get((b, blk), "0x")
            if c.lower().startswith("0xef0100") and len(c) == 2 + 2 * 23:
                need_delegate.add(("0x" + c[8:48], blk))
    delegate_codes_by_block = batch_get_code(list(need_delegate)) if need_delegate else {}

    rows = {}
    for b, a in agg.items():
        fblk, lblk = a["first_block"] - 1, a["last_block"] - 1
        fcode = codes.get((b, fblk), "0x")
        lcode = codes.get((b, lblk), "0x")
        fdcodes = {addr: delegate_codes_by_block.get((addr, fblk), "0x")
                   for (addr, blk) in need_delegate if blk == fblk}
        ldcodes = {addr: delegate_codes_by_block.get((addr, lblk), "0x")
                   for (addr, blk) in need_delegate if blk == lblk}
        fk, fd, fdk = kind_of_code(fcode, b, a["first_sd"], fdcodes)
        lk, ld, ldk = kind_of_code(lcode, b, a["last_sd"], ldcodes)
        row = {**a, "benef": b, "fams": ",".join(sorted(a["fams"])),
               "first_kind": fk, "first_delegate": fd, "first_delegate_kind": fdk,
               "last_kind": lk, "last_delegate": ld, "last_delegate_kind": ldk}
        for c in COLS:
            row.setdefault(c, "")
        rows[b] = row
    return rows


if __name__ == "__main__":
    agg = load_pairs()
    print(len(agg), "beneficiaries")
    rows = classify_all(agg)
    out = HERE / "recipients.tsv"
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, COLS, delimiter="\t", extrasaction="ignore")
        w.writeheader()
        for b in sorted(rows):
            w.writerow(rows[b])
    from collections import Counter
    print(Counter(r["first_kind"] for r in rows.values()))
    print(Counter(r["last_kind"] for r in rows.values()))
    print("wrote", out)
