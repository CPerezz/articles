"""Q3 a, step 3: replace the SELFDESTRUCT by a value CALL, simulated at the block before payment.

For each beneficiary row of recipients.tsv whose first/last kind is a contract, a precompile, or a
7702 delegation to a contract: debug_traceCall (muxTracer = callTracer withLog + prestateTracer
diffMode) with from=the self-destructing contract (balance override), to=beneficiary, value=the
payment, empty data, at gas 21000+2300 and 21000+100000 (so the callee gets exactly that much, as a
CALL would forward) at block-1. Updates recipients.tsv's *_full_* and *_2300_* columns in place.
Node: batches of BATCH traceCalls per POST, one POST in flight (shared archive node).
Run: python3 callsim.py
"""
import csv, json, urllib.request, sys
from pathlib import Path

HERE = Path(__file__).parent
NODE = "http://reth.dappnode:8545"
BATCH = 20
GAS_LEVELS = [("2300", 2300), ("full", 100000)]


def needs_call(kind, dkind):
    return kind in ("contract", "self+contract", "precompile") or \
        (kind in ("7702", "self+7702") and dkind == "contract")


def build_call(sd, benef, value_wei, block):
    return {"from": sd, "to": benef, "value": hex(value_wei), "data": "0x"}, hex(block)


def traceCall_params(sd, benef, value_wei, block_before, gas):
    call, blk = build_call(sd, benef, value_wei, block_before)
    call["gas"] = hex(21000 + gas)
    return [call, blk, {"tracer": "muxTracer",
                         "tracerConfig": {"callTracer": {"withLog": True}, "prestateTracer": {"diffMode": True}},
                         "stateOverrides": {sd: {"balance": hex(value_wei)}}}]


def run_batch(tasks):
    """tasks: list of (key, params). Returns {key: result_or_error}."""
    import time
    body = [{"jsonrpc": "2.0", "id": i, "method": "debug_traceCall", "params": p}
            for i, (_, p) in enumerate(tasks)]
    req = urllib.request.Request(NODE, data=json.dumps(body).encode(),
                                  headers={"content-type": "application/json"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                resp = json.loads(r.read())
            break
        except Exception:
            if attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))
    by_id = {d["id"]: d for d in resp}
    out = {}
    for i, (key, _) in enumerate(tasks):
        d = by_id[i]
        out[key] = d.get("result") if "error" not in d else {"__error__": d["error"]}
    return out


def summarize(result, sd, benef):
    if result is None or "__error__" in result:
        return False, 0, False, str(result.get("__error__") if result else "no result")[:120]
    c = result.get("callTracer", {})
    p = result.get("prestateTracer", {})
    ok = "error" not in c
    gas_used = int(c.get("gasUsed", "0x0"), 16)
    logs = c.get("logs") or []
    other = {}
    for addr, info in (p.get("post") or {}).items():
        a = addr.lower()
        if a == sd.lower():
            extra = {k: v for k, v in info.items() if k not in ("balance", "nonce")}
        elif a == benef.lower():
            extra = {k: v for k, v in info.items() if k != "balance"}
        else:
            extra = info
        if extra:
            other[addr] = extra
    acts = bool(logs) or bool(other)
    note = c.get("error", "") if not ok else ""
    return ok, gas_used, acts, note


COLS = None  # filled from file header


def main():
    global COLS
    path = HERE / "recipients.tsv"
    rows = list(csv.DictReader(open(path), delimiter="\t"), )
    COLS = list(rows[0].keys())

    tasks = []
    for idx, r in enumerate(rows):
        for when in ("first", "last"):
            kind, dkind = r[f"{when}_kind"], r[f"{when}_delegate_kind"]
            if not needs_call(kind, dkind):
                continue
            if r[f"{when}_full_ok"] != "":
                continue  # already done (resumable)
            sd, benef = r[f"{when}_sd"], r["benef"]
            wei = int(r[f"{when}_wei"])
            block_before = int(r[f"{when}_block"]) - 1
            for label, gas in GAS_LEVELS:
                key = (idx, when, label)
                tasks.append((key, traceCall_params(sd, benef, wei, block_before, gas)))

    print(len(tasks), "trace calls needed", file=sys.stderr)
    results = {}
    for i in range(0, len(tasks), BATCH):
        chunk = tasks[i:i + BATCH]
        try:
            results.update(run_batch(chunk))
        except Exception as e:
            print("batch failed, retrying individually:", e, file=sys.stderr)
            for key, p in chunk:
                try:
                    results.update(run_batch([(key, p)]))
                except Exception as e2:
                    results[key] = {"__error__": str(e2)}
        if (i // BATCH) % 50 == 0:
            print(i, "/", len(tasks), file=sys.stderr)
            # checkpoint to disk periodically
            flush(rows, results)
    flush(rows, results)
    print("done", len(results), "results")


def flush(rows, results):
    for idx, r in enumerate(rows):
        for when in ("first", "last"):
            kind, dkind = r[f"{when}_kind"], r[f"{when}_delegate_kind"]
            if not needs_call(kind, dkind):
                continue
            sd, benef = r[f"{when}_sd"], r["benef"]
            for label, gas in GAS_LEVELS:
                key = (idx, when, label)
                if key not in results:
                    continue
                ok, gas_used, acts, note = summarize(results[key], sd, benef)
                r[f"{when}_{label}_ok"] = ok
                r[f"{when}_{label}_gas"] = gas_used
                r[f"{when}_{label}_acts"] = acts
                if note and not r.get("notes"):
                    r["notes"] = f"{when}/{label}: {note}"
    with open(HERE / "recipients.tsv", "w", newline="") as f:
        w = csv.DictWriter(f, COLS, delimiter="\t", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    main()
