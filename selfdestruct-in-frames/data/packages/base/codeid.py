#!/usr/bin/env python3
"""Code identity for a SELFDESTRUCT execution.

Pre-existing contract (created=0): keccak256 of its deployed runtime code, looked up by address in
`clusters/existing_sd_code_at_26649505.json` (families 1 and 5) or, for XEN Torrent proxies (family 2), one
runtime code shared by every proxy (fetched once from the node, see `xen_sample()`).

Contract created in the same transaction (created=1): keccak256 of its init code, first 200 bytes — the same
prefix length `clusters/eph_by_initprefix.sh` already groups by ("constructor arguments sit at the end, so the
prefix identifies the program"; matches its own 557,742 creations down to 8,797 groups) — with every
PUSH1..PUSH32 immediate zeroed first so a hardcoded constant (an address, a salt) baked in by the compiler does
not also fragment one program into many clusters. Exact for any program that is itself ≤200 bytes before its
constructor arguments start (identical first 200 bytes ⇒ identical id, whatever follows); imprecise only when
the compiled program itself exceeds 200 bytes, same as the existing convention.
"""
from Crypto.Hash import keccak

TRUNC_BYTES = 200


def keccak256(b: bytes) -> str:
    h = keccak.new(digest_bits=256)
    h.update(b)
    return "0x" + h.hexdigest()


def zero_push_data(code: bytes) -> bytes:
    """Zeroes PUSH1..PUSH32 (0x60..0x7f) immediate bytes in place; every other byte is a one-byte opcode."""
    out = bytearray(code)
    i = 0
    n = len(out)
    while i < n:
        op = out[i]
        if 0x60 <= op <= 0x7F:
            k = op - 0x5F  # number of immediate bytes
            for j in range(i + 1, min(i + 1 + k, n)):
                out[j] = 0
            i += 1 + k
        else:
            i += 1
    return bytes(out)


def init_code_id(init_hex: str) -> str:
    """init_hex: '0x...' hex string of the create's full init code (or already truncated; truncating again is a no-op)."""
    raw = bytes.fromhex(init_hex[2:] if init_hex.startswith("0x") else init_hex)
    return keccak256(zero_push_data(raw[:TRUNC_BYTES]))


def runtime_code_id(code_hex: str) -> str:
    raw = bytes.fromhex(code_hex[2:] if code_hex.startswith("0x") else code_hex)
    return keccak256(raw)


def demo():
    # Same program, different embedded constant (PUSH20 address) -> same identity.
    a = "0x6000" + "73" + "11" * 20 + "00"
    b = "0x6000" + "73" + "22" * 20 + "00"
    assert init_code_id(a) == init_code_id(b)
    # Different program (an extra opcode, not just a PUSH immediate) -> different identity.
    c = "0x6000" + "73" + "11" * 20 + "0000"
    assert init_code_id(a) != init_code_id(c)
    # A program that fills the full 200-byte prefix, plus two different constructor-arg suffixes beyond it: same identity.
    body = "6000" + "73" + "11" * 20 + "00"
    body += "00" * (200 - len(bytes.fromhex(body)))
    assert len(bytes.fromhex(body)) == 200
    args1 = "0x" + body + "11" * 32
    args2 = "0x" + body + "22" * 64
    assert init_code_id(args1) == init_code_id(args2)
    # Known vector: keccak256("") (empty runtime code, as a self-destructed contract with no code would have).
    assert runtime_code_id("0x") == "0xc5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    print("codeid: all assertions passed")


if __name__ == "__main__":
    demo()
