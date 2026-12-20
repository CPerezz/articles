"""Named case: XEN Torrent proxies whose mints are not yet claimed.

A Torrent clone (EIP-1167, delegatecalls to the shared logic at 0x0a252663dbcc0b073063d6420a40319e438cfa59, which
holds SELFDESTRUCT) that has not yet called `claimMintReward` (and so not yet self-destructed) is exactly the
census's "constant delegate" route: still alive, still holding its pending mint in XEN's own
`userMints(address)` mapping (0x06450dee7fd2fb8e39061434babcfc05599a6fb8, XENCrypto.sol). Reading every clone's
mint is 34M eth_calls; this samples instead, computes each sampled clone's pending reward with XEN's own published
formula (`getGrossReward`/`_calculateMintReward`, XENCrypto.sol on GitHub), and reports the sample's spread with
the population total as an estimate, not a per-address figure.

    docker exec sddormant /work/.venv/bin/python /sd/xen.py
"""
import sys

sys.path.insert(0, "/work")
from scan.conf import db  # noqa: E402
from scan import rpc  # noqa: E402

XEN = "0x06450dee7fd2fb8e39061434babcfc05599a6fb8"
SECONDS_IN_DAY = 86400
TERM_AMPLIFIER = 15
TERM_AMPLIFIER_THRESHOLD = 5000
MAX_TERM_START = 100 * SECONDS_IN_DAY
MAX_TERM_END = 1000 * SECONDS_IN_DAY
WITHDRAWAL_WINDOW_DAYS = 7
MAX_PENALTY_PCT = 99


def penalty(secs_late: int) -> int:
    days_late = secs_late // SECONDS_IN_DAY
    if days_late > WITHDRAWAL_WINDOW_DAYS - 1:
        return MAX_PENALTY_PCT
    return min((1 << (days_late + 3)) // WITHDRAWAL_WINDOW_DAYS - 1, MAX_PENALTY_PCT)


def gross_reward(rank_delta: int, amplifier: int, term: int, eaa: int) -> int:
    import math
    log2 = math.log2(max(rank_delta, 1))
    return int(log2 * amplifier * term * eaa / 1000)


def main():
    c = db(4, 3)
    sample = c.sql("SELECT address FROM '/sd/out/sd_addresses.parquet' WHERE via='constant delegate' USING SAMPLE 300").fetchall()
    addrs = [r[0] for r in sample]
    global_rank = int(rpc.call("eth_call", [{"to": XEN, "data": "0x1c244082"}, "latest"])[2:], 16)
    now = int(rpc.call("eth_getBlockByNumber", ["latest", False])["timestamp"], 16)

    results = []
    for a in addrs:
        arg = "0x" + "00" * 12 + a.hex()
        raw = rpc.call("eth_call", [{"to": XEN, "data": "0xdf282331" + arg[2:]}, "latest"])
        data = bytes.fromhex(raw[2:])
        if len(data) < 192:
            continue
        term, maturity_ts, rank, amplifier, eaa_rate = (int.from_bytes(data[32 * i:32 * i + 32], "big") for i in range(1, 6))
        if rank == 0:
            results.append({"address": "0x" + a.hex(), "state": "no active mint (never claimed, or already claimed+destructed)"})
            continue
        mature = now > maturity_ts
        if not mature:
            results.append({"address": "0x" + a.hex(), "state": "not mature yet", "maturity_ts": maturity_ts, "term_days": term})
            continue
        secs_late = now - maturity_ts
        pen = penalty(secs_late)
        rank_delta = max(global_rank - rank, 2)
        reward = gross_reward(rank_delta, amplifier, term, 1000 + eaa_rate)
        net = reward * (100 - pen) // 100
        results.append({"address": "0x" + a.hex(), "state": "mature, unclaimed", "xen_if_claimed_now": net / 1e18, "days_late": secs_late // SECONDS_IN_DAY})

    import json
    by_state = {}
    for r in results:
        by_state.setdefault(r["state"], []).append(r)
    mature = by_state.get("mature, unclaimed", [])
    avg_xen = sum(r["xen_if_claimed_now"] for r in mature) / len(mature) if mature else 0
    population = c.sql("SELECT count(DISTINCT address) FROM '/sd/out/sd_addresses.parquet' WHERE via='constant delegate'").fetchall()[0][0]
    summary = {
        "method": "sample of 300 live XEN Torrent clones (census's 'constant delegate' route), each read from "
                  "XEN's own userMints(address) mapping at the live head block; pending reward computed with "
                  "XENCrypto.sol's published getGrossReward/_calculateMintReward formula",
        "global_rank_at_read": global_rank, "block_timestamp": now,
        "population_live_clones": population,
        "sample_size": len(results), "sample_by_state": {k: len(v) for k, v in by_state.items()},
        "sample_mature_unclaimed_avg_xen": avg_xen,
        "estimated_total_pending_xen_if_all_were_mature": avg_xen * population,
        "note": "most sampled clones are 'not mature yet' (Torrent terms commonly run weeks to months); the "
                "population total above extrapolates the *mature* sample's average reward across every live clone "
                "as an upper-bound-style estimate, not a claim that all 34M are mature now. No XEN/USD feed is in "
                "this census's 49 tracked tokens; price it from a market quote when reporting in USD.",
    }
    (__import__("pathlib").Path("/sd/out/xen_pending.json")).write_text(json.dumps({"summary": summary, "sample": results}, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
