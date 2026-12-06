#!/usr/bin/env python3
"""Draws the article's figures as self-contained SVGs in the site's CRT palette.

    python3 make_figures.py          # writes figures/f01-one-key.svg ... and a PNG of each
    python3 make_figures.py f04      # only the figures whose name starts with f04

Stdlib only; the PNGs (twice the SVG's size, for sharp text on ethresear.ch) need `rsvg-convert` on the
PATH and are skipped with a note if it is missing; ImageMagick's `magick`, when present, shrinks them to a
palette.
Every label goes through text(), which refuses strings wider than the room they were given, and every
pill through chip(), which refuses to leave the canvas, so a wording change that would overflow fails
loudly here instead of quietly in the browser.

Colours carry meaning across all figures:
    amber   the old ECDSA key, and anything still open or pending
    green   the new key, and the set-key road
    purple  contract code, and the SETCODEFROM road
    blue    the protocol's own machinery: frames, verifiers, the default code
    red     lost or at risk

What the figures state was read from ethereum/EIPs#12803 at 58ba37823f (EIP-8141 with the set-key
operation) and from EIP-8298 as merged by ethereum/EIPs#12716. The numbers of figures 16 to 18 are read
from data/results.json, which data/dupcensus.py produced (data/README.md says how).
"""
import json
import math
import os
import shutil
import subprocess
import sys
from html import escape

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "figures")
with open(os.path.join(HERE, "data", "results.json"), encoding="utf-8") as _fh:
    CENSUS = json.load(_fh)  # a year of contract creations on mainnet

BG, PANEL, LINE = "#050805", "#0a120a", "#182818"
TEXT, MUTED = "#e2e6e2", "#aab0aa"
GREEN, KEY, PURPLE, BLUE, RED = "#33ff33", "#e8a83a", "#b491f0", "#6fb2e8", "#ff9a9f"
TINT = {GREEN: "#0f2a12", KEY: "#2a1f08", PURPLE: "#1f1530", BLUE: "#0b1d2c", RED: "#2a1214", MUTED: "#141a14",
        TEXT: "#141a14"}
FONT = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'DejaVu Sans Mono', monospace"
ADV = 0.62  # monospace advance per unit of font size, with a little slack over Menlo's 0.602
W = 1200
EDGE = 24   # nothing is drawn closer than this to the left or right edge


# --------------------------------------------------------------------------- #
# primitives
# --------------------------------------------------------------------------- #
OVERFLOW = []  # labels wider than their room; main() reports them all and fails
WRITTEN = []   # names of the figures written in this run


def tw(s, size):
    return len(s) * size * ADV


def text(x, y, s, size=22, fill=TEXT, anchor="start", bold=False, room=None, lh=1.3, spacing=None):
    """One or more lines of text. `room` is the width the lines must fit in."""
    lines = s if isinstance(s, (list, tuple)) else [s]
    out = []
    for i, ln in enumerate(lines):
        if room is not None and tw(ln, size) > room:
            OVERFLOW.append(f"{ln!r} at {size}px needs {tw(ln, size):.0f}px, has {room}")
        a = f'x="{x}" y="{y + i * size * lh:.1f}" font-size="{size}" fill="{fill}"'
        if anchor != "start":
            a += f' text-anchor="{anchor}"'
        if bold:
            a += ' font-weight="700"'
        if spacing:
            a += f' letter-spacing="{spacing}"'
        out.append(f"<text {a}>{escape(ln, quote=False)}</text>")
    return "".join(out)


def rect(x, y, w, h, stroke=LINE, fill=PANEL, sw=2, rx=10, dash=None):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="{sw}"{d}/>')


def line(x1, y1, x2, y2, color=LINE, sw=2, dash=None):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return (f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="{sw}" '
            f'stroke-linecap="round"{d}/>')


MARKERS = {c: f"ah{i}" for i, c in enumerate([GREEN, KEY, PURPLE, BLUE, RED, MUTED, TEXT])}


def path(d, color=GREEN, sw=3.2, dash=None, head=True):
    extra = f' stroke-dasharray="{dash}"' if dash else ""
    if head:
        extra += f' marker-end="url(#{MARKERS[color]})"'
    return (f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{sw}" '
            f'stroke-linecap="round" stroke-linejoin="round"{extra}/>')


def arrow(x1, y1, x2, y2, color=GREEN, sw=3.2, dash=None):
    return path(f"M{x1},{y1} L{x2},{y2}", color, sw, dash)


def chip(x, y, s, color=MUTED, size=22, anchor="start", dash=None, h=38, bold=False):
    """Rounded pill around one line of text; (x, y) is the left (or centre) of its middle line."""
    w = tw(s, size) + 26
    left = x - w / 2 if anchor == "middle" else (x - w if anchor == "end" else x)
    if left < EDGE or left + w > W - EDGE:
        OVERFLOW.append(f"pill {s!r} spans {left:.0f}..{left + w:.0f}, outside {EDGE}..{W - EDGE}")
    out = rect(left, y - h / 2, w, h, stroke=color, fill=TINT.get(color, PANEL), sw=2, rx=h / 2, dash=dash)
    out += text(left + w / 2, y + size * 0.36, s, size, color, "middle", bold=bold)
    return out


def chip_w(s, size=22):
    return tw(s, size) + 26


def tag(x, y, s, color, size=20, h=34, w=None):
    """A squarer, bold label: the mode of a frame, or the header of a column. (x, y): left, middle."""
    w = w or tw(s, size) + 22
    out = rect(x, y - h / 2, w, h, stroke=color, fill=TINT.get(color, PANEL), sw=2, rx=6)
    out += text(x + w / 2, y + size * 0.36, s, size, color, "middle", bold=True)
    return out


def tag_w(s, size=20):
    return tw(s, size) + 22


def mark(cx, cy, kind=True, r=16):
    """Circled tick (True), cross (False), amber dash ('half': at a cost) or grey dash ('none': not its subject)."""
    c = {True: GREEN, False: RED, "half": KEY, "none": MUTED}[kind]
    out = f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{TINT[c]}" stroke="{c}" stroke-width="2.5"/>'
    if kind is True:
        out += (f'<path d="M{cx - 8},{cy + 1} l5,6 l11,-13" fill="none" stroke="{c}" stroke-width="3.2" '
                f'stroke-linecap="round" stroke-linejoin="round"/>')
    elif kind is False:
        out += (f'<path d="M{cx - 6},{cy - 6} l12,12 M{cx + 6},{cy - 6} l-12,12" stroke="{c}" '
                f'stroke-width="3.2" stroke-linecap="round"/>')
    else:
        out += f'<path d="M{cx - 7},{cy} h14" stroke="{c}" stroke-width="3.2" stroke-linecap="round"/>'
    return out


def clock(cx, cy, color=KEY, r=14):
    """A small clock: later."""
    return (f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{TINT[color]}" stroke="{color}" stroke-width="2.5"/>'
            f'<path d="M{cx},{cy - 7} V{cy} l5,4" fill="none" stroke="{color}" stroke-width="2.8" '
            f'stroke-linecap="round" stroke-linejoin="round"/>')


def num(cx, cy, n, color=BLUE, r=17, size=20):
    """A numbered badge."""
    return (f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{TINT.get(color, PANEL)}" stroke="{color}" '
            f'stroke-width="2.5"/>' + text(cx, cy + size * 0.35, str(n), size, color, "middle", bold=True))


def key_icon(cx, cy, color=KEY, s=1.0, sw=None):
    """A key: a ring at (cx, cy), the shaft and two teeth to its right. 46*s wide."""
    sw = sw or max(2.6, 3.0 * s ** 0.5)
    r = 10 * s
    x0 = cx + r
    return (f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{color}" stroke-width="{sw}"/>'
            f'<path d="M{x0},{cy} h{26 * s} M{x0 + 14 * s},{cy} v{9 * s} M{x0 + 23 * s},{cy} v{9 * s}" '
            f'stroke="{color}" stroke-width="{sw}" stroke-linecap="round" fill="none"/>')


def code_icon(cx, cy, color=PURPLE, s=1.0, sw=None):
    """Angle brackets with a slash: contract code. About 44*s wide."""
    sw = sw or max(2.6, 3.0 * s ** 0.5)
    return (f'<path d="M{cx - 12 * s},{cy - 10 * s} l{-10 * s},{10 * s} l{10 * s},{10 * s} '
            f'M{cx + 12 * s},{cy - 10 * s} l{10 * s},{10 * s} l{-10 * s},{10 * s} '
            f'M{cx + 5 * s},{cy - 13 * s} l{-10 * s},{26 * s}" fill="none" stroke="{color}" '
            f'stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round"/>')


def gear_icon(cx, cy, color=BLUE, s=1.0):
    """A cog: the protocol's own code."""
    out = f'<circle cx="{cx}" cy="{cy}" r="{6 * s}" fill="none" stroke="{color}" stroke-width="{2.6 * s ** 0.5}"/>'
    out += f'<circle cx="{cx}" cy="{cy}" r="{12 * s}" fill="none" stroke="{color}" stroke-width="{2.6 * s ** 0.5}"/>'
    for i in range(8):
        a = i * math.pi / 4
        x1, y1 = cx + 12 * s * math.cos(a), cy + 12 * s * math.sin(a)
        x2, y2 = cx + 17 * s * math.cos(a), cy + 17 * s * math.sin(a)
        out += (f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{color}" '
                f'stroke-width="{4.2 * s ** 0.5}" stroke-linecap="round"/>')
    return out


def head(s):
    return text(30, 46, s, 22, GREEN, bold=True, spacing=2, room=W - 60 - len(s) * 2)


def panel(x, y, w, h, title, color=LINE, title_color=None, tsize=22):
    """A titled panel; the title sits inside, top left."""
    out = rect(x, y, w, h, stroke=color, sw=2.5)
    out += text(x + 20, y + 38, title, tsize, title_color or color, bold=True, room=w - 36)
    return out


def frame_row(x, y, w, h, idx, mode, color, target, desc, size=22):
    """One frame of a frame transaction, drawn as a row:  (idx) [MODE] → target / what it does."""
    out = rect(x, y, w, h, stroke=color, sw=2.5)
    out += num(x + 34, y + h / 2, idx, color)
    out += tag(x + 66, y + 30, mode, color, w=96)
    out += text(x + 176, y + 37, "→ " + target, size, color, room=w - 190)
    out += text(x + 66, y + 74, desc, size, TEXT, room=w - 80)
    return out


def frame_slab(x, y, w, h, idx, mode, color, target, lines, size=21):
    """One frame, drawn as a slab for a left-to-right strip."""
    out = rect(x, y, w, h, stroke=color, sw=2.5)
    out += tag(x + 16, y + 32, mode, color, w=96)
    if idx is not None:
        out += num(x + w - 32, y + 32, idx, color, r=15, size=18)
    out += text(x + 16, y + 80, "→ " + target, size, color, room=w - 28)
    out += text(x + 16, y + 112, lines, size, TEXT, room=w - 28)
    return out


def step_row(x, y, w, h, idx, color, title, desc, size=22):
    """One numbered step: a bold coloured title and a line saying what happens."""
    out = rect(x, y, w, h, stroke=color, sw=2.5)
    out += num(x + 34, y + h / 2, idx, color)
    out += text(x + 66, y + 39, title, size, color, bold=True, room=w - 80)
    out += text(x + 66, y + 74, desc, size, TEXT, room=w - 80)
    return out


def field(x, y, label, value, color, lw=120, size=22):
    """A row of an account card: a muted label and its value in a pill."""
    return text(x, y + size * 0.36, label, size, MUTED, room=lw) + chip(x + lw, y, value, color, size=size)


def two_heads(xa, xb, cw, a, a_sub, c, c_sub, split=False):
    """The two column heads of a comparison: SETCODEFROM in purple, set-key in green.
    With `split`, the second line continues the name instead of describing it."""
    out = ""
    for x, col, t, sub in ((xa, PURPLE, a, a_sub), (xb, GREEN, c, c_sub)):
        out += rect(x, 80, cw, 70, stroke=col, fill=TINT[col], sw=2.5)
        out += text(x + cw / 2, 110, t, 20 if split else 22, col, "middle", bold=True, room=cw - 16)
        out += text(x + cw / 2, 136, sub, 20 if split else 19, col if split else MUTED, "middle", bold=split,
                    room=cw - 16)
    return out


def svg(name, w, h, title, body):
    defs = "".join(
        f'<marker id="{mid}" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="4.2" markerHeight="4.2" '
        f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{c}"/></marker>'
        for c, mid in MARKERS.items())
    doc = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
           f'font-family="{FONT}"><title>{escape(title)}</title><defs>{defs}</defs>'
           f'<rect width="{w}" height="{h}" fill="{BG}"/>{"".join(body)}</svg>\n')
    with open(os.path.join(OUT, name + ".svg"), "w", encoding="utf-8") as fh:
        fh.write(doc)
    WRITTEN.append(name)
    print(f"  wrote figures/{name}.svg")


# --------------------------------------------------------------------------- #
# F1: one address, one key, three jobs
# --------------------------------------------------------------------------- #
def f01():
    H = 690
    b = [head("// today: one address, one key, three jobs")]
    # the account
    b.append(rect(30, 84, 400, 300, stroke=GREEN, sw=2.5))
    b.append(text(52, 126, "your account (an EOA)", 24, TEXT, bold=True, room=360))
    b.append(field(52, 170, "address", "0x71C7…976F", GREEN, lw=110))
    b.append(field(52, 222, "code", "none", MUTED, lw=110))
    b.append(line(52, 262, 408, 262, LINE, 2))
    b.append(text(52, 298, "what points at the address", 20, MUTED, room=360))
    b.append(text(52, 332, ["balances · approvals", "positions · names"], 21, TEXT, room=360, lh=1.4))
    # the key
    b.append(key_icon(520, 190, KEY, s=2.6))
    b.append(text(556, 262, "one secp256k1 key", 20, KEY, "middle", bold=True, room=250))
    b.append(text(556, 292, ["the address is", "derived from it"], 20, MUTED, "middle", room=250))
    b.append(path("M494,170 C470,170 462,170 444,170", KEY, 3, dash="6 7"))
    # three jobs
    rows = [("sends transactions", "of every type an EOA can send"),
            ("signs EIP-7702 delegations", "code then acts as the account"),
            ("signs messages", "contracts check with ecrecover")]
    for i, (t, s) in enumerate(rows):
        y = 84 + i * 104
        b.append(rect(730, y, 440, 88, stroke=KEY, sw=2.5))
        b.append(num(766, y + 44, i + 1, KEY))
        b.append(text(798, y + 38, t, 22, TEXT, bold=True, room=360))
        b.append(text(798, y + 68, s, 19, MUTED, room=364))
        b.append(path(f"M652,190 C690,190 690,{y + 44} 722,{y + 44}", KEY, 3))
    # the threat
    b.append(rect(30, 420, 1140, 112, stroke=RED, fill=TINT[RED], sw=2.5))
    b.append(text(56, 464, "a quantum computer can compute the key from the public key", 22, RED, bold=True, room=1090))
    b.append(text(56, 502, "whoever holds the key holds all three, and an EOA has no way to change its key",
                  22, TEXT, room=1090))
    # the job
    b.append(text(30, 584, "the job:", 22, MUTED, room=120))
    b.append(chip(150, 576, "keep the address and all that points at it", GREEN))
    b.append(chip(150, 632, "put another key in charge", GREEN))
    b.append(chip(150 + chip_w("put another key in charge") + 16, 632, "take the three jobs away from the old one",
                  KEY))
    svg("f01-one-key", W, H, "An EOA's address is welded to one secp256k1 key that does three jobs", b)


# --------------------------------------------------------------------------- #
# F2: two roads out of the same account
# --------------------------------------------------------------------------- #
def f02():
    H = 800
    b = [head("// two roads out, same address")]
    # the EOA
    b.append(rect(400, 78, 400, 132, stroke=KEY, sw=2.5))
    b.append(text(600, 118, "an EOA today", 24, TEXT, "middle", bold=True, room=360))
    b.append(chip(424, 166, "code: none", MUTED, size=20))
    b.append(key_icon(604, 166, KEY, s=1.15))
    b.append(text(664, 173, "ECDSA key", 20, KEY, room=130))
    # roads
    b.append(arrow(500, 210, 500, 294, PURPLE, 3.6))
    b.append(arrow(700, 210, 700, 294, GREEN, 3.6))
    # left: contract account
    x, y, w, h = 30, 304, 540, 350
    b.append(rect(x, y, w, h, stroke=PURPLE, sw=3))
    b.append(tag(x + 22, y, "SETCODEFROM · EIP-8298", PURPLE, h=36))
    b.append(code_icon(x + 46, y + 58, PURPLE, s=1.2))
    b.append(text(x + 86, y + 66, "a contract account", 24, PURPLE, bold=True, room=400))
    b.append(field(x + 24, y + 122, "code", "a wallet's code", PURPLE, lw=150))
    b.append(field(x + 24, y + 174, "checked by", "that code, in the EVM", PURPLE, lw=150))
    b.append(field(x + 24, y + 226, "key", "whatever the wallet says", PURPLE, lw=150))
    b.append(line(x + 24, y + 266, x + w - 24, y + 266, LINE, 2))
    b.append(text(x + 24, y + 304, "the account becomes a contract", 22, TEXT, bold=True, room=w - 48))
    b.append(text(x + 24, y + 332, "any rule that code can express", 20, MUTED, room=w - 48))
    # right: keyed account
    x2 = 630
    b.append(rect(x2, y, w, h, stroke=GREEN, sw=3))
    rt = "set-key in frames · EIP-8141"
    b.append(tag(x2 + w - 22 - tag_w(rt), y, rt, GREEN, h=36))
    b.append(key_icon(x2 + 34, y + 58, GREEN, s=1.2))
    b.append(text(x2 + 100, y + 66, "a keyed account", 24, GREEN, bold=True, room=400))
    b.append(field(x2 + 24, y + 122, "code", "a 23-byte pointer", BLUE, lw=150))
    b.append(field(x2 + 24, y + 174, "checked by", "the default code", BLUE, lw=150))
    b.append(field(x2 + 24, y + 226, "key", "one key ID, in storage", GREEN, lw=150))
    b.append(line(x2 + 24, y + 266, x2 + w - 24, y + 266, LINE, 2))
    b.append(text(x2 + 24, y + 304, "the account gets a new key", 22, TEXT, bold=True, room=w - 48))
    b.append(text(x2 + 24, y + 332, "its code points at the default code", 20, MUTED, room=w - 48))
    # the door
    b.append(path(f"M{x2 + 270},{y + h} V728 H300 V{y + h + 8}", KEY, 3, dash="7 8"))
    b.append(chip(600, 728, "a later fork: a keyed account takes code", KEY, anchor="middle"))
    b.append(text(600, 778, "the door between the two roads", 20, MUTED, "middle", room=500))
    svg("f02-two-roads", W, H, "SETCODEFROM turns the account into a contract; set-key gives it a new key", b)


# --------------------------------------------------------------------------- #
# F3: a frame transaction in one picture
# --------------------------------------------------------------------------- #
def f03():
    H = 760
    b = [head("// a frame transaction: proofs, then a yes, then the calls")]
    b.append(rect(30, 78, 1140, 250, stroke=LINE, sw=2.5, fill="#070c07"))
    b.append(text(50, 112, "one frame transaction (EIP-8141): its frames run in order", 20, MUTED, room=1000))
    xs = [50, 426, 802]
    wd = 348
    b.append(frame_slab(xs[0], 130, wd, 178, None, "PROOF", KEY, "a verifier",
                        ["checks a signature and", "records a claim:"]))
    b.append(text(xs[0] + 16, 296, "“this key signed this”", 21, KEY, room=wd - 28))
    b.append(frame_slab(xs[1], 130, wd, 178, None, "VERIFY", BLUE, "the account",
                        ["the account's turn to", "say yes: its code", "calls APPROVE"]))
    b.append(frame_slab(xs[2], 130, wd, 178, None, "SENDER", TEXT, "any contract",
                        ["the calls you wanted,", "made as the account"]))
    for x in (xs[0] + wd + 4, xs[1] + wd + 4):
        b.append(arrow(x, 219, x + 20, 219, MUTED, 3))
    # under PROOF: the verifiers
    b.append(path(f"M{xs[0] + 174},308 V372", KEY, 3, head=False, dash="5 7"))
    b.append(rect(30, 372, 520, 196, stroke=KEY, sw=2.5))
    b.append(text(50, 408, "protocol verifiers", 22, KEY, bold=True, room=480))
    b.append(text(50, 438, "signature checks built into clients", 20, MUTED, room=490))
    b.append(chip(50, 484, "secp256k1", KEY, size=20))
    b.append(chip(50 + chip_w("secp256k1", 20) + 12, 484, "P-256", KEY, size=20))
    b.append(chip(50, 534, "leanSPHINCS", GREEN, size=20, bold=True))
    b.append(text(50 + chip_w("leanSPHINCS", 20) + 14, 541, "post-quantum, hash-based", 20, GREEN, room=320))
    # under VERIFY: the default code
    b.append(path(f"M{xs[1] + 174},308 V372", BLUE, 3, head=False, dash="5 7"))
    b.append(rect(580, 372, 590, 196, stroke=BLUE, sw=2.5))
    b.append(gear_icon(614, 404, BLUE, s=0.9))
    b.append(text(644, 412, "no code in the account?", 22, BLUE, bold=True, room=500))
    b.append(text(600, 452, ["the protocol runs its default code:", "“is there a secp256k1 claim for this",
                             " address?  then APPROVE”"], 21, TEXT, room=560, lh=1.42))
    b.append(text(600, 552, "this is how an EOA sends a frame transaction", 19, MUTED, room=560))
    # the point
    b.append(rect(30, 604, 1140, 124, stroke=GREEN, fill=TINT[GREEN], sw=2.5))
    b.append(text(56, 648, "the default code never checks a signature itself", 22, GREEN, bold=True, room=1090))
    b.append(text(56, 686, "a verifier does, and the default code only asks: is there a claim by my key?", 21, TEXT,
                  room=1090))
    b.append(text(56, 714, "so changing the key means changing what that question compares against", 21, TEXT, room=1090))
    svg("f03-frame-transaction", W, H, "A frame transaction: PROOF frames, a VERIFY frame and SENDER frames", b)


# --------------------------------------------------------------------------- #
# F4: the default code is a list the protocol writes
# --------------------------------------------------------------------------- #
def f04():
    H = 788
    b = [head("// the default code: a list the protocol writes")]
    # the list
    b.append(rect(30, 78, 1140, 222, stroke=BLUE, sw=2.5))
    b.append(gear_icon(64, 112, BLUE, s=0.9))
    b.append(text(94, 120, "the default code, in full", 22, BLUE, bold=True, room=1050))
    b.append(text(50, 156, ["specified in EIP-8141 and built into every client",
                            "the owner writes none of it: they pick a key and a verifier, nothing more"], 19, MUTED,
                  room=1100, lh=1.4))
    x = 50
    for lab, col in (("one key approves", BLUE), ("set a new key", GREEN), ("accept NFTs", GREEN),
                     ("answer ERC-1271", GREEN), ("answer ERC-165", GREEN)):
        b.append(chip(x, 230, lab, col, size=20))
        x += chip_w(lab, 20) + 12
    b.append(text(50, 280, "blue: in EIP-8141 now · green: what set-key adds", 18, MUTED, room=1100))
    # the wish
    b.append(rect(30, 324, 1140, 110, stroke=KEY, sw=2.5, dash="8 7"))
    b.append(text(50, 362, "an owner wants a rule that is not on the list", 21, KEY, bold=True, room=1100))
    x = 50
    for lab in ("a daily limit", "a time lock", "recovery with a delay", "anything that reads state"):
        b.append(chip(x, 402, lab, KEY, size=20, dash="5 5"))
        x += chip_w(lab, 20) + 12
    # two ways to get it
    lanes = [(BLUE, "on the default code", "the protocol adds it", ["an EIP", "every client", "a hard fork"],
              "then the list is one entry longer, for every account on it"),
             (PURPLE, "with its own code", "the owner adds it", ["a contract", "the account runs it"],
              "no EIP, no fork, and only this account changes")]
    for i, (col, name, sub, steps, result) in enumerate(lanes):
        y = 458 + i * 140
        b.append(rect(30, y, 1140, 124, stroke=col, sw=2.5))
        b.append(text(50, y + 44, name, 21, col, bold=True, room=262))
        b.append(text(50, y + 74, sub, 19, MUTED, room=262))
        x = 330
        for k, s in enumerate(steps):
            w = tw(s, 20) + 44
            b.append(rect(x, y + 18, w, 50, stroke=col, fill=TINT[col], sw=2))
            b.append(text(x + w / 2, y + 50, s, 20, TEXT, "middle", room=w - 16))
            if k < len(steps) - 1:
                b.append(arrow(x + w + 6, y + 43, x + w + 34, y + 43, col, 3))
            x += w + 40
        b.append(text(330, y + 102, result, 20, TEXT, room=820))
    b.append(text(30, 762, "complexity for the protocol, constraints for the owner", 21, TEXT, bold=True, room=1140))
    svg("f04-default-code-list", W, H, "The default code is a closed list the protocol writes; adding to it takes a fork", b)


# --------------------------------------------------------------------------- #
# F5: the set-key transaction, frame by frame
# --------------------------------------------------------------------------- #
def f05():
    H = 928
    b = [head("// set-key in frames: one transaction, four frames")]
    x, w, h = 30, 730, 100
    rows = [(0, "PROOF", KEY, "secp256k1 verifier", "the old key signs the transaction"),
            (1, "PROOF", GREEN, "leanSPHINCS verifier", "the new key signs it too: proof you hold it"),
            (2, "VERIFY", BLUE, "your account", "default code: old key's claim found → APPROVE"),
            (3, "SENDER", BLUE, "your account: “set key”, key ID", "default code: key ID proven by frame 1 → set it")]
    ys = [84 + i * 116 for i in range(4)]
    for (i, mode, c, target, d), y in zip(rows, ys):
        b.append(frame_row(x, y, w, h, i, mode, c, target, d))
    for y in ys[:-1]:
        b.append(arrow(x + 34, y + h + 1, x + 34, y + 114, MUTED, 2.6))
    # the account, before and after
    ax, aw = 800, 370
    b.append(rect(ax, 84, aw, 196, stroke=KEY, sw=2.5))
    b.append(text(ax + 20, 122, "the account, before", 22, KEY, bold=True, room=aw - 36))
    b.append(field(ax + 20, 164, "code", "none", MUTED, lw=112, size=20))
    b.append(field(ax + 20, 210, "storage", "nothing", MUTED, lw=112, size=20))
    b.append(text(ax + 20, 261, "run by", 20, MUTED, room=112))
    b.append(key_icon(ax + 144, 254, KEY, s=1.0))
    b.append(text(ax + 192, 261, "the ECDSA key", 20, KEY, room=170))
    b.append(rect(ax, 332, aw, 232, stroke=GREEN, sw=3))
    b.append(text(ax + 20, 370, "the account, after", 22, GREEN, bold=True, room=aw - 36))
    b.append(field(ax + 20, 412, "code", "0xef0101‖0x…8141", BLUE, lw=112, size=20))
    b.append(field(ax + 20, 458, "storage", "key ID", GREEN, lw=112, size=20))
    b.append(text(ax + 20, 509, "run by", 20, MUTED, room=112))
    b.append(key_icon(ax + 144, 502, GREEN, s=1.0))
    b.append(text(ax + 192, 509, "the new key", 20, GREEN, room=160))
    b.append(text(ax + 20, 546, "same address, same balances", 19, MUTED, room=aw - 36))
    b.append(arrow(ax + aw / 2, 282, ax + aw / 2, 326, MUTED, 3))
    b.append(arrow(x + w + 2, ys[3] + 50, ax - 8, ys[3] + 50, GREEN, 3.2))
    # legend of what is written
    b.append(rect(30, 566, 730, 132, stroke=LINE, sw=2))
    b.append(text(50, 602, "key ID = keccak256(verifier ‖ key)", 21, GREEN, room=690))
    b.append(text(50, 634, ["“set key” is one byte, 0x01, followed by the key ID",
                            "the code: a 23-byte pointer to the default code",
                            "with it, the ECDSA key can no longer send or delegate"], 20, MUTED, room=700))
    # takeaways
    pts = [("one transaction, approved by the old key and signed by the new one", True),
           ("nothing deployed first: no wallet contract, no migration contract", True),
           ("a key ID nobody can sign for is refused: a typo cannot lock the account", True),
           ("the first set-key cannot be undone, and a lost key is a lost account", "half")]
    for i, (p, k) in enumerate(pts):
        yy = 744 + i * 46
        b.append(mark(48, yy, k, r=15))
        b.append(text(78, yy + 8, p, 22, TEXT if k is True else KEY, room=1090))
    svg("f05-set-key", W, H, "The set-key transaction: two proofs, the default code approves, the key is set", b)


# --------------------------------------------------------------------------- #
# F6: life as a keyed account
# --------------------------------------------------------------------------- #
def f06():
    H = 850
    b = [head("// afterwards: how a keyed account is used")]
    b.append(text(30, 98, "every transaction from now on", 22, TEXT, bold=True, room=600))
    xs, wd, hh = [30, 420, 810], 360, 190
    b.append(frame_slab(xs[0], 116, wd, hh, 0, "PROOF", GREEN, "leanSPHINCS verifier",
                        ["the new key signs", "the transaction"]))
    b.append(frame_slab(xs[1], 116, wd, hh, 1, "VERIFY", BLUE, "your account",
                        ["the default code reads", "the key ID, finds its", "claim → APPROVE"]))
    b.append(frame_slab(xs[2], 116, wd, hh, 2, "SENDER", TEXT, "any contract",
                        ["your calls, as before"]))
    for x in (xs[0] + wd + 3, xs[1] + wd + 3):
        b.append(arrow(x, 211, x + 22, 211, MUTED, 3))
    # changing the key
    px, py, pw, ph = 30, 336, 540, 330
    b.append(panel(px, py, pw, ph, "changing the key later", GREEN))
    steps = [("PROOF", GREEN, "the current key signs"), ("PROOF", GREEN, "the next key signs"),
             ("VERIFY", BLUE, "the default code approves"), ("SENDER", BLUE, "“set key”, the next key ID")]
    for i, (m, c, d) in enumerate(steps):
        yy = py + 84 + i * 46
        b.append(tag(px + 20, yy, m, c, size=18, h=30, w=84))
        b.append(text(px + 118, yy + 7, d, 20, TEXT, room=pw - 136))
    b.append(line(px + 20, py + 252, px + pw - 20, py + 252, LINE, 2))
    b.append(text(px + 20, py + 286, "one storage slot changes; the code stays", 20, MUTED, room=pw - 36))
    b.append(text(px + 20, py + 314, "any scheme that has a verifier will do", 20, MUTED, room=pw - 36))
    # calls from contracts
    cx, cw = 600, 570
    b.append(panel(cx, py, cw, ph, "when a contract calls the account", BLUE))
    b.append(gear_icon(cx + cw - 36, py + 32, BLUE, s=0.8))
    calls = [("onERC721Received", "accepts the token"), ("onERC1155Received", "accepts, one or many"),
             ("supportsInterface", "ERC-165, ERC-1155"), ("isValidSignature", "only with a proof")]
    for i, (f, a) in enumerate(calls):
        yy = py + 84 + i * 38
        b.append(text(cx + 20, yy, f, 20, BLUE, room=230))
        b.append(text(cx + 262, yy, "→ " + a, 20, TEXT, room=cw - 280))
    b.append(text(cx + 262, py + 84 + 3 * 38 + 28, "in a frame transaction", 20, TEXT, room=cw - 280))
    b.append(line(cx + 20, py + 252, cx + cw - 20, py + 252, LINE, 2))
    b.append(text(cx + 20, py + 286, "anything else returns nothing, like an EOA", 20, MUTED, room=cw - 36))
    b.append(text(cx + 20, py + 314, "no wallet contract: the client does this", 20, MUTED, room=cw - 36))
    # what others see
    b.append(rect(30, 696, 1140, 124, stroke=MUTED, sw=2.5))
    b.append(text(56, 736, "what other contracts see", 22, TEXT, bold=True, room=1090))
    b.append(text(56, 772, ["an account with code: 23 bytes shaped like an EIP-7702 delegation,",
                            "with the prefix 0xef0101 where a delegation has 0xef0100"], 21, MUTED, room=1090,
                  lh=1.4))
    svg("f06-keyed-account", W, H, "A keyed account: its transactions, a key change, and calls from contracts", b)


# --------------------------------------------------------------------------- #
# F7: the same job with SETCODEFROM
# --------------------------------------------------------------------------- #
def f07():
    H = 930
    b = [head("// SETCODEFROM: the account becomes a contract")]
    b.append(text(30, 104, "deployed beforehand:", 22, MUTED, room=300))
    b.append(chip(316, 96, "migration code", PURPLE))
    b.append(chip(316 + chip_w("migration code") + 14, 96, "wallet contract", PURPLE))
    b.append(text(316 + chip_w("migration code") + chip_w("wallet contract") + 34, 104, "written and audited", 20,
                  MUTED, room=300))
    b.append(text(30, 158, "one EIP-7702 transaction", 22, TEXT, bold=True, room=600))
    x, w, h = 30, 730, 100
    rows = [(KEY, "the old key signs an EIP-7702 authorization", "“run the migration code as my account”"),
            (PURPLE, "the migration code runs as the account", "it stores the new key in the account's storage"),
            (PURPLE, "it executes SETCODEFROM(wallet)", "“when this transaction ends, give me that code”"),
            (PURPLE, "the transaction ends", "the account holds the wallet's code")]
    ys = [176 + i * 116 for i in range(4)]
    for i, ((c, t, d), y) in enumerate(zip(rows, ys)):
        b.append(step_row(x, y, w, h, i + 1, c, t, d))
    for y in ys[:-1]:
        b.append(arrow(x + 34, y + h + 1, x + 34, y + 114, MUTED, 2.6))
    # the account, before and after
    ax, aw = 800, 370
    b.append(rect(ax, 176, aw, 196, stroke=KEY, sw=2.5))
    b.append(text(ax + 20, 214, "the account, before", 22, KEY, bold=True, room=aw - 36))
    b.append(field(ax + 20, 256, "code", "none", MUTED, lw=112, size=20))
    b.append(field(ax + 20, 302, "storage", "nothing", MUTED, lw=112, size=20))
    b.append(text(ax + 20, 353, "run by", 20, MUTED, room=112))
    b.append(key_icon(ax + 144, 346, KEY, s=1.0))
    b.append(text(ax + 192, 353, "the ECDSA key", 20, KEY, room=170))
    b.append(rect(ax, 424, aw, 200, stroke=PURPLE, sw=3))
    b.append(text(ax + 20, 462, "the account, after", 22, PURPLE, bold=True, room=aw - 36))
    b.append(field(ax + 20, 504, "code", "wallet code", PURPLE, lw=112, size=20))
    b.append(field(ax + 20, 550, "storage", "the new key, …", PURPLE, lw=112, size=20))
    b.append(text(ax + 20, 601, "run by", 20, MUTED, room=112))
    b.append(code_icon(ax + 156, 594, PURPLE, s=0.8))
    b.append(text(ax + 192, 601, "its own code", 20, PURPLE, room=170))
    b.append(arrow(ax + aw / 2, 374, ax + aw / 2, 418, MUTED, 3))
    b.append(arrow(x + w + 2, ys[3] + 50, ax - 8, ys[3] + 50, PURPLE, 3.2))
    # afterwards
    y0 = 676
    b.append(text(30, y0 + 8, "afterwards:", 22, MUTED, room=160))
    cx = 190
    for s, c in (("PROOF: the new key", GREEN), ("VERIFY: the wallet decides", PURPLE),
                 ("SENDER: your calls", TEXT)):
        b.append(chip(cx, y0, s, c, size=20))
        cx += chip_w(s, 20) + 30
        if c != TEXT:
            b.append(arrow(cx - 26, y0, cx - 6, y0, MUTED, 2.6))
    pts = [("ends as a contract: any validation logic, upgrades if it has 0xA7", True),
           ("the wallet's bytes are not paid for again: adopting costs about 12,000 gas", True),
           ("migration code and a wallet must be written, audited and deployed first", "half"),
           ("the step is an EIP-7702 transaction, and nothing makes the new key sign", "half")]
    for i, (p, k) in enumerate(pts):
        yy = 742 + i * 46
        b.append(mark(48, yy, k, r=15))
        b.append(text(78, yy + 8, p, 22, TEXT if k is True else KEY, room=1090))
    svg("f07-setcodefrom", W, H, "Migrating with SETCODEFROM: authorize, store the key, adopt the wallet's code", b)


# --------------------------------------------------------------------------- #
# F8: what the old key can still do
# --------------------------------------------------------------------------- #
def f08():
    rows = [("send a transaction", True, "EIP-3607: it holds code now"),
            ("sign an EIP-7702 delegation", True, "EIP-7702 refuses the account"),
            ("approve a frame transaction", True, "only the new key is asked"),
            ("sign for ecrecover in a contract", False, "open until EIP-8151 ships"),
            ("give a contract a secp256k1 claim", False, "EIP-8151 doesn't cover it")]
    rh, y0 = 76, 168
    H = y0 + len(rows) * rh + 150
    b = [head("// after migrating: what the old ECDSA key can still do")]
    xa, xb, cw, xn = 520, 664, 130, 816
    b.append(two_heads(xa, xb, cw, "SETCODE", "FROM", "set-key", "in frames", split=True))
    b.append(text(xn, 122, "why", 20, MUTED, room=300))
    for i, (lab, closed, why) in enumerate(rows):
        y = y0 + i * rh
        if not closed:
            b.append(rect(30, y + 4, 1140, rh - 8, stroke=KEY, fill=TINT[KEY], sw=2.5, rx=8))
        elif i % 2 == 0:
            b.append(rect(30, y, 1140, rh, stroke="none", fill="#080f08", sw=0, rx=6))
        b.append(key_icon(52, y + rh / 2 - 2, KEY, s=0.8))
        b.append(text(100, y + rh / 2 + 7, lab, 20, TEXT, room=410))
        s, col = ("closed", GREEN) if closed else ("open", KEY)
        for x in (xa, xb):
            b.append(chip(x + cw / 2, y + rh / 2, s, col, size=20, anchor="middle", bold=True))
        b.append(text(xn, y + rh / 2 + 7, why, 19, MUTED if closed else KEY, room=346))
    yb = y0 + len(rows) * rh + 44
    b.append(text(30, yb, ["both roads close the first three and leave the same two open",
                           "those two are contracts that check the key themselves and never ask the account",
                           "the third is closed by the protocol with set-key, by the wallet's code with SETCODEFROM"],
                  21, TEXT, room=1140, lh=1.5))
    svg("f08-old-key", W, H, "What the old ECDSA key can still do after either migration", b)


# --------------------------------------------------------------------------- #
# F9: what each proposal changes
# --------------------------------------------------------------------------- #
def f09():
    rows = [("EVM instructions", "one new instruction, 0xA7", None),
            ("contract creation", "new rules when initcode adopts", None),
            ("block access lists", "new entry form: code by hash", None),
            ("syncing a node", "one more step for adopted code", None),
            ("client code stores", "two clients copy the code again", None),
            ("transaction pool", "must scan code for 0xA7", "one more slot to track"),
            ("calls to an account", None, "keyed accounts answer natively"),
            ("EIP-7702's code format", "~used as it is", "a second prefix, 0xef0101"),
            ("frames' default code", None, "set-key, key check, answers"),
            None,
            ("before the first user", "an audited migrator and wallet", "~nothing to deploy"),
            ("apps and tooling", "audits must look for 0xA7", "tools learn a new prefix")]
    rh, y0 = 56, 168
    H = y0 + (len(rows) - 1) * rh + 44 + 126
    b = [head("// what each proposal changes in the protocol and its clients")]
    xa, xb, cw = 330, 755, 415
    b.append(two_heads(xa, xb, cw, "SETCODEFROM · EIP-8298", "code with 0xA7 can replace itself",
                       "set-key in frames · EIP-8141", "an EOA's key can be replaced"))
    y = y0
    for row in rows:
        if row is None:  # what follows is not part of the protocol
            b.append(line(30, y + 20, 1170, y + 20, LINE, 2))
            b.append(text(46, y + 46, "outside the protocol", 19, MUTED, room=300))
            y += 44
            continue
        lab, a, c = row
        b.append(text(46, y + 35, lab, 20, TEXT, room=276))
        for x, col, cell in ((xa, PURPLE, a), (xb, GREEN, c)):
            if cell and not cell.startswith("~"):
                b.append(rect(x, y + 6, cw, rh - 12, stroke=col, fill=TINT[col], sw=2, rx=8))
                b.append(text(x + 18, y + 35, cell, 20, TEXT, room=cw - 30))
            else:
                b.append(rect(x, y + 6, cw, rh - 12, stroke=LINE, fill="#070c07", sw=1.5, rx=8, dash="4 6"))
                b.append(text(x + 18, y + 35, cell[1:] if cell else "untouched", 19, MUTED if cell else "#6b766b",
                              room=cw - 30))
        y += rh
    b.append(text(30, y + 48, "above the line, a filled box is something each client team writes, tests or re-checks",
                  21, TEXT, room=1140))
    b.append(text(30, y + 82, "left: the EVM, block format, sync and storage; right: all inside one EIP, EIP-8141", 20,
                  MUTED, room=1140))
    svg("f09-what-changes", W, H, "The parts of the protocol and its clients that each proposal changes", b)


# --------------------------------------------------------------------------- #
# F10: the bet
# --------------------------------------------------------------------------- #
def f10():
    H = 694
    b = [head("// the bet: which mistake can be afforded")]
    x0, xa, xb, cw = 30, 300, 740, 430
    b.append(text(xa, 102, "what turns out to be true: nobody can know it today", 20, MUTED, room=870))
    for x, (l1, l2) in zip((xa, xb), (("SETCODEFROM would have", "shipped on time"),
                                      ("SETCODEFROM would have", "delayed the fork"))):
        b.append(rect(x, 118, cw, 70, stroke=MUTED, fill=TINT[MUTED], sw=2))
        b.append(text(x + cw / 2, 148, l1, 20, TEXT, "middle", room=cw - 20))
        b.append(text(x + cw / 2, 174, l2, 20, TEXT, "middle", bold=True, room=cw - 20))
    rows = [(GREEN, "set-key only",
             (KEY, "a fork spent waiting", ["no EOA became a contract,", "and whoever wants code later",
                                            "migrates twice"]),
             (GREEN, "the delay is avoided", ["post-quantum keys arrive", "on time"])),
            (PURPLE, "SETCODEFROM",
             (GREEN, "the best case", ["post-quantum keys and accounts", "with code, in one fork"]),
             (RED, "post-quantum keys are late", ["for every existing account,",
                                                  "while the old keys stay exposed"]))]
    for i, (col, name, c1, c2) in enumerate(rows):
        y = 206 + i * 176
        b.append(rect(x0, y, 256, 160, stroke=col, fill=TINT[col], sw=2.5))
        b.append(text(x0 + 128, y + 72, "Hegotá takes", 20, MUTED, "middle", room=240))
        b.append(text(x0 + 128, y + 102, name, 22, col, "middle", bold=True, room=240))
        for x, (cc, title, lines) in ((xa, c1), (xb, c2)):
            b.append(rect(x, y, cw, 160, stroke=cc, fill=TINT[cc] if cc == RED else PANEL, sw=3 if cc == RED else 2.5))
            b.append(text(x + 22, y + 44, title, 22, cc, bold=True, room=cw - 40))
            b.append(text(x + 22, y + 80, lines, 20, TEXT, room=cw - 40, lh=1.35))
    yb = 206 + 2 * 176 + 30
    b.append(text(30, yb, ["the top row's bad cell costs one fork of better accounts",
                           "the bottom row's bad cell costs time against the quantum deadline"], 21, TEXT, room=1140,
                  lh=1.5))
    b.append(text(30, yb + 66, "all four cells assume that set-key itself ships on time", 19, MUTED, room=1140))
    svg("f10-the-bet", W, H, "Four outcomes: whether Hegotá takes SETCODEFROM, and whether it would delay it", b)


# --------------------------------------------------------------------------- #
# F11: the trade
# --------------------------------------------------------------------------- #
def f11():
    now = ["EOAs can retire their ECDSA key", "one transaction, nothing to deploy",
           "a mistyped key can't lock the account", "deployed code stays immutable",
           "blocks, sync and code stores unchanged", "keyed senders: no wallet code to run",
           "the key can be replaced, any scheme"]
    later = ["EOAs that become contracts", "rules: guardians, limits, session keys",
             "cheap copies of code under EIP-8037", "upgrades in place, for contracts too",
             "an end to 7702-style pointers", "wallet logic in contracts, not clients",
             "7702 wallets become contracts in place"]
    rh, y0 = 56, 176
    H = y0 + len(now) * rh + 124
    b = [head("// the trade")]
    xl, xr, cw = 30, 615, 555
    b.append(rect(xl, 80, cw, y0 + len(now) * rh - 96, stroke=GREEN, sw=2.5))
    b.append(rect(xr, 80, cw, y0 + len(now) * rh - 96, stroke=KEY, sw=2.5, dash="9 7"))
    b.append(text(xl + 24, 120, "set-key in frames would give Hegotá", 22, GREEN, bold=True, room=cw - 40))
    b.append(text(xr + 24, 120, "what waits for a later fork", 22, KEY, bold=True, room=cw - 40))
    b.append(line(xl + 24, 140, xl + cw - 24, 140, LINE, 2))
    b.append(line(xr + 24, 140, xr + cw - 24, 140, LINE, 2))
    for i, (a, c) in enumerate(zip(now, later)):
        y = y0 + i * rh
        b.append(mark(xl + 44, y, True, r=14))
        b.append(text(xl + 72, y + 7, a, 20, TEXT, room=cw - 80))
        b.append(clock(xr + 44, y))
        b.append(text(xr + 72, y + 7, c, 20, TEXT, room=cw - 80))
    yb = y0 + len(now) * rh + 8
    b.append(rect(30, yb, 1140, 92, stroke=LINE, sw=2.5))
    b.append(text(600, yb + 38, "complete later, post-quantum sooner", 24, TEXT, "middle", bold=True, room=1100))
    b.append(text(600, yb + 70, "the right column is postponed, not closed off, if a keyed account can still take code",
                  20, MUTED, "middle", room=1100))
    svg("f11-the-trade", W, H, "What set-key in frames would give now and what waits for a later fork", b)


# --------------------------------------------------------------------------- #
# F12: whose job it is when a signature scheme has to go
# --------------------------------------------------------------------------- #
def f12():
    H = 748
    b = [head("// when a signature scheme has to go: whose job is it")]
    xl, xr, cw, ph = 30, 615, 555, 490
    shared = ["make the new scheme cheap to verify", "fix ecrecover (EIP-8151)"]
    added = ["how a key is set and replaced", "which calls the account answers", "what it can never do",
             "what the pool must track"]
    panels = [(xl, PURPLE, "if accounts were already code", "replaceable code: SETCODEFROM has shipped",
               ["wallets ship code for the new scheme", "each owner switches its account to it"], []),
              (xr, GREEN, "with keyed accounts", "set-key has shipped", ["each owner sets a new key"], added)]
    for x, col, title, sub, theirs, extra in panels:
        b.append(rect(x, 80, cw, ph, stroke=col, sw=2.5))
        b.append(text(x + 24, 120, title, 22, col, bold=True, room=cw - 40))
        b.append(text(x + 24, 148, sub, 19, MUTED, room=cw - 40))
        b.append(line(x + 24, 166, x + cw - 24, 166, LINE, 2))
        y = 204
        b.append(text(x + 24, y, "the owner's side", 19, MUTED, room=cw - 40))
        for s in theirs:
            y += 36
            b.append(mark(x + 40, y - 7, True, r=13))
            b.append(text(x + 66, y, s, 20, TEXT, room=cw - 84))
        y = 204 + 36 * 2 + 50  # the protocol's side starts at the same height in both panels
        b.append(text(x + 24, y, "the protocol's side: an EIP, every client", 19, MUTED, room=cw - 40))
        for s in shared + extra:
            y += 36
            c = GREEN if s in extra else BLUE
            b.append(gear_icon(x + 40, y - 7, c, s=0.55))
            b.append(text(x + 66, y, s, 20, GREEN if s in extra else TEXT, bold=s in extra, room=cw - 84))
        if not extra:
            b.append(text(x + 24, y + 58, "the rest is the account's own code", 19, PURPLE, room=cw - 40))
    ys = 80 + ph + 20
    b.append(rect(30, ys, 1140, 130, stroke=KEY, fill=TINT[KEY], sw=2.5))
    b.append(text(54, ys + 42, "and the protocol can't hand it back", 22, KEY, bold=True, room=1090))
    b.append(text(54, ys + 76, "a keyed account's pointer is permanent: the protocol answers for it while one exists",
                  19, TEXT, room=1090))
    b.append(text(54, ys + 106, "SELFDESTRUCT went the same way: deprecated, cut down in 2024, still in every client", 19,
                  MUTED, room=1090))
    svg("f12-whose-job", W, H, "What a broken signature scheme asks of the protocol: accounts as code, and keyed accounts", b)


# --------------------------------------------------------------------------- #
# F13: the split that stays
# --------------------------------------------------------------------------- #
def f13():
    H = 728
    b = [head("// two kinds of account: what each road leaves")]
    xa, xb, cw, rh = 250, 720, 450, 132
    rows = [("today", "2 kinds", MUTED,
             (KEY, "key", "an EOA", "the protocol checks", "one fixed ECDSA key"),
             (PURPLE, "code", "a contract", "its code decides", "")),
            ("set-key leads to", "2 kinds", GREEN,
             (GREEN, "key", "a keyed account", "the protocol checks one key", "any verifier, replaceable"),
             (PURPLE, "code", "a contract", "its code decides", "")),
            ("SETCODEFROM leads to", "1 kind", PURPLE, None,
             (PURPLE, "code", "an address with code", "its code decides, for every account that migrates", ""))]
    for i, (era, kinds, col, left, right) in enumerate(rows):
        y = 84 + i * (rh + 18)
        b.append(text(30, y + 44, era, 17, TEXT, bold=True, room=214))
        b.append(chip(30, y + 82, kinds, col, size=20, bold=True))
        cards = [(xa, cw, left), (xb, cw, right)] if left else [(xa, xb + cw - xa, right)]
        for x, w, (cc, icon, name, l1, l2) in cards:
            b.append(rect(x, y, w, rh, stroke=cc, sw=2.5))
            if icon == "key":
                b.append(key_icon(x + 34, y + 44, cc, s=1.1))
            else:
                b.append(code_icon(x + 46, y + 44, cc, s=1.0))
            b.append(text(x + 96, y + 52, name, 22, cc, bold=True, room=w - 110))
            b.append(text(x + 24, y + 92, l1, 20, TEXT, room=w - 40))
            if l2:
                b.append(text(x + 24, y + 118, l2, 19, MUTED, room=w - 40))
    yn = 84 + 2 * (rh + 18) - 26
    b.append(text(30, yn + 4, ["wallets and tools", "must tell them apart"], 17, MUTED, room=216, lh=1.3))
    # the fact check
    yb = 84 + 3 * (rh + 18) + 12
    b.append(rect(30, yb, 1140, 168, stroke=MUTED, sw=2.5))
    b.append(text(54, yb + 42, "one authentication method again, after set-key?", 22, TEXT, bold=True, room=1090))
    b.append(tag(54, yb + 86, "the scheme: no", GREEN, w=220))
    b.append(text(292, yb + 93, "a built-in verifier or a small stateless contract, replaceable", 20, TEXT, room=860))
    b.append(tag(54, yb + 134, "the rule: yes", KEY, w=220))
    b.append(text(292, yb + 141, "one key ID approves: no limit, lock or delay in the account", 20, TEXT, room=860))
    svg("f13-split-stays", W, H, "Set-key keeps two kinds of account; SETCODEFROM leaves one", b)


# --------------------------------------------------------------------------- #
# F14: who is served on day one
# --------------------------------------------------------------------------- #
def f14():
    rows = [("a plain EOA", (True, "once a wallet exists"), (True, "one transaction")),
            ("an EOA using a 7702 wallet", (True, "adopts a wallet's code"), ("half", "drops the wallet first")),
            ("a new user with only a PQ key", (True, "a factory's cheap copy"), ("half", "deploys a wallet instead")),
            ("many addresses, one operator", (True, "one controller in code"), ("half", "a signature per address")),
            ("a new contract built to upgrade", (True, "if its code has 0xA7"), ("none", "outside its scope")),
            ("a factory making many copies", (True, "a flat fee for code"), ("none", "outside its scope"))]
    rh, y0 = 76, 168
    H = y0 + len(rows) * rh + 96
    b = [head("// who is served on day one")]
    xa, xb, cw = 440, 810, 360
    b.append(two_heads(xa, xb, cw, "SETCODEFROM", "the account takes code", "set-key in frames",
                       "the account takes a key"))
    colour = {True: TEXT, "half": KEY, "none": MUTED}
    for i, (lab, a, c) in enumerate(rows):
        y = y0 + i * rh
        if i % 2 == 0:
            b.append(rect(30, y, 1140, rh, stroke="none", fill="#080f08", sw=0, rx=6))
        b.append(text(46, y + rh / 2 + 7, lab, 20, TEXT, room=386))
        for x, (k, note) in ((xa, a), (xb, c)):
            b.append(mark(x + 30, y + rh / 2, k, r=15))
            b.append(text(x + 60, y + rh / 2 + 7, note, 20, colour[k], room=cw - 62))
    yb = y0 + len(rows) * rh + 44
    b.append(text(30, yb, ["neither road helps a 7702 account whose ECDSA key is already gone: both start with it",
                           "no deployed contract can use 0xA7 today: upgrades in place are for new code"], 20, MUTED,
                  room=1140, lh=1.5))
    svg("f14-who-is-served", W, H, "Which kinds of account each proposal serves on day one", b)


# --------------------------------------------------------------------------- #
# F15: why the second migration is the hard one
# --------------------------------------------------------------------------- #
def f15():
    H = 690
    b = [head("// sticky: the second migration has nothing pushing it")]
    ground = ("M30,360 L150,360 C230,360 250,250 330,250 C410,250 450,410 560,410 "
              "C680,410 720,220 830,220 C940,220 980,390 1070,390 L1170,390")
    b.append(f'<path d="{ground} L1170,470 L30,470 z" fill="{PANEL}" stroke="none"/>')
    b.append(path(ground, MUTED, 3, head=False))
    # where accounts are
    b.append(f'<circle cx="92" cy="340" r="17" fill="{TINT[KEY]}" stroke="{KEY}" stroke-width="2.5" stroke-dasharray="5 5"/>')
    b.append(f'<circle cx="560" cy="388" r="20" fill="{TINT[GREEN]}" stroke="{GREEN}" stroke-width="3"/>')
    b.append(f'<circle cx="1110" cy="370" r="17" fill="{TINT[PURPLE]}" stroke="{PURPLE}" stroke-width="2.5" stroke-dasharray="5 5"/>')
    b.append(text(92, 420, "EOAs", 21, KEY, "middle", bold=True, room=130))
    b.append(text(92, 446, "today", 18, MUTED, "middle", room=130))
    b.append(text(560, 450, "keyed accounts", 21, GREEN, "middle", bold=True, room=260))
    b.append(text(1090, 430, "accounts", 21, PURPLE, "middle", bold=True, room=160))
    b.append(text(1090, 456, "with code", 21, PURPLE, "middle", bold=True, room=160))
    # the push, and its absence
    b.append(arrow(150, 176, 500, 176, RED, 5))
    b.append(text(325, 120, "the quantum deadline pushes", 21, RED, "middle", bold=True, room=420))
    b.append(text(325, 150, "everyone has to move, so everyone builds", 19, TEXT, "middle", room=480))
    b.append(arrow(650, 150, 1000, 150, MUTED, 3, dash="4 12"))
    b.append(text(825, 96, "nothing forces", 21, MUTED, "middle", bold=True, room=420))
    b.append(text(825, 126, "the account is safe already", 19, TEXT, "middle", room=420))
    b.append(text(330, 232, "migration 1 · Hegotá", 19, MUTED, "middle", room=300))
    b.append(text(830, 202, "migration 2 · a later fork", 19, MUTED, "middle", room=320))
    # who has to climb
    b.append(rect(30, 500, 555, 96, stroke=LINE, sw=2))
    b.append(text(50, 536, "to cross the first hill", 20, TEXT, bold=True, room=520))
    b.append(text(50, 566, "wallets, signers, explorers and SDKs learn", 19, MUTED, room=520))
    b.append(text(50, 590, "keyed accounts, and users migrate once", 19, MUTED, room=520))
    b.append(rect(615, 500, 555, 96, stroke=LINE, sw=2))
    b.append(text(635, 536, "to cross the second", 20, TEXT, bold=True, room=520))
    b.append(text(635, 566, "the same teams build the move to code,", 19, MUTED, room=520))
    b.append(text(635, 590, "and users migrate again, to a wallet", 19, MUTED, room=520))
    b.append(text(30, 646, "if few cross the second hill, accounts can be code, and most of them still aren't",
                  20, KEY, room=1140))
    svg("f15-sticky", W, H, "Two migrations: the quantum deadline pushes the first, nothing forces the second", b)


# --------------------------------------------------------------------------- #
# F16 to F18: a year of contract creations on mainnet (data/results.json)
# --------------------------------------------------------------------------- #
def n(v):
    return f"{v:,.0f}"


def pc(x, digits=1):
    return f"{100 * x:.{digits}f} %"


def gb(v):
    return f"{v / 1e9:.2f} GB"


def bar(x, y, w, h, color, opacity=0.55):
    return (f'<rect x="{x:.1f}" y="{y}" width="{max(w, 0):.1f}" height="{h}" fill="{color}" fill-opacity="{opacity}" '
            f'stroke="{color}" stroke-width="1.5"/>')


def f16():
    c = CENSUS["creations"]
    total, dups, proxies = c["confirmed_by_node_traces"], c["duplicates"], c["duplicates_of_45_bytes"]
    full, full_b = c["duplicates_over_1000_bytes"]["duplicates"], c["duplicates_over_1000_bytes"]["bytes"]
    b_total, b_dup = c["code_bytes"], c["duplicate_code_bytes"]
    parts = [("first deployments", MUTED, total - dups, b_total - b_dup),
             ("copies, 45-byte proxies", PURPLE, proxies, proxies * 45),
             ("other copies to 1,000 bytes", BLUE, dups - proxies - full, b_dup - proxies * 45 - full_b),
             ("copies over 1,000 bytes", KEY, full, full_b)]
    assert sum(p[2] for p in parts) == total and sum(p[3] for p in parts) == b_total
    H = 760
    b = [head("// a year of contract creations on mainnet")]
    b.append(text(30, 84, "blocks 23,811,000 to 26,438,999 · 16 Nov 2025 to 18 Nov 2026 · checked against an archive node", 19,
                  MUTED, room=1140))
    b.append(text(30, 168, pc(dups / total), 68, PURPLE, bold=True, room=330))
    b.append(text(372, 138, f"of the {n(total)} contracts created", 22, TEXT, room=780))
    b.append(text(372, 170, "deployed code that had been deployed before", 22, TEXT, bold=True, room=780))
    for j, (title, idx, fmt, whole) in enumerate((("by number of creations", 2, n, total),
                                                  (f"by bytes of code deployed: {gb(b_total)}", 3, gb, b_total))):
        y = 222 + j * 178
        b.append(text(30, y, title, 20, MUTED, room=1140))
        x = 30.0
        for name, col, cnt, byt in parts:
            w = 1140 * (cnt, byt)[idx - 2] / whole
            b.append(bar(x, y + 14, w, 50, col))
            x += w
        for k, (name, col, cnt, byt) in enumerate(parts):
            v = (cnt, byt)[idx - 2]
            lx, ly = 30 + (k % 2) * 585, y + 96 + (k // 2) * 30
            b.append(bar(lx, ly - 15, 16, 16, col, 0.8))
            b.append(text(lx + 26, ly, f"{name}: {fmt(v)} · {pc(v / whole)}", 19, TEXT, room=548))
    s = CENSUS["duplicate_size_bytes"]
    y = 596
    b.append(text(30, y + 7, "size of a copy, bytes:", 20, MUTED, room=290))
    x = 320
    for k in ("p50", "p90", "p95", "p99", "p99.9", "max"):
        lab = f"{k} {n(s[k])}"
        b.append(chip(x, y, lab, TEXT, size=19, h=34))
        x += chip_w(lab, 19) + 10
    share3 = sum(t["duplicates"] for t in CENSUS["top_duplicated_codes"]["by_count"][:2]) / dups
    b.append(text(30, 664, f"{pc(proxies / dups, 0)} of the copies are 45 bytes: ERC-1167 minimal proxies, which forward every call", 20,
                  TEXT, room=1140))
    b.append(text(30, 696, f"the two most copied point at XEN minting tools, and are {pc(share3, 0)} of all copies", 20,
                  MUTED, room=1140))
    svg("f16-copies", W, H, "95.5 % of the contracts created on mainnet in a year were copies of deployed code", b)


def f17():
    g = CENSUS["gas"]
    year = g["all_gas_used_in_window"]
    x0, per = 500, 76  # linear scale: `per` pixels for each trillion gas, 0 to 5 trillion

    def tr(gas, digits=2):
        return f"{gas / 1e12:,.{digits}f} trillion"

    H = 706
    b = [head("// what the copies cost: gas for their code")]
    b.append(text(30, 84, f"code deposit of a year's copies under three rules · percentages of the year's {tr(year, 1)} gas",
                  19, MUTED, room=1140))
    rows = [("paid in the year, at 200 gas a byte", TEXT, g["deposit_today"], f"{tr(g['deposit_today'])} · {pc(g['deposit_today'] / year, 2)}"),
            ("at EIP-8037's 1,530 gas a byte", KEY, g["deposit_8037"], f"{tr(g['deposit_8037'])} · {pc(g['deposit_8037'] / year)}"),
            ("adopted with SETCODEFROM", PURPLE, g["adoption_cold"], f"{tr(g['adoption_cold'])} · {pc(g['adoption_cold'] / year, 2)}")]
    y = 112
    for lab, col, gas, val in rows:
        xe = x0 + per * gas / 1e12
        b.append(text(30, y + 29, lab, 20, TEXT, room=460))
        b.append(bar(x0, y + 4, xe - x0, 38, col))
        b.append(text(xe + 12, y + 30, val, 19, col, room=W - 30 - xe - 12))
        y += 58
    ya = y + 8
    b.append(line(x0, ya, x0 + 5 * per, ya, MUTED, 2))
    for k in range(6):
        b.append(line(x0 + k * per, ya, x0 + k * per, ya + 10, MUTED, 2))
        b.append(text(x0 + k * per, ya + 32, str(k), 18, MUTED, "middle", room=60))
    b.append(text(30, ya + 32, "trillion gas", 18, MUTED, room=440))
    y = ya + 56
    b.append(line(30, y, 1170, y, LINE, 2))
    b.append(text(30, y + 36, "if every copy had been a full 64 KiB contract", 20, TEXT, bold=True, room=1140))
    y += 56
    big, times = g["if_64kib_8037"], g["if_64kib_8037"] / g["deposit_8037"]
    b.append(text(30, y + 29, "at EIP-8037's 1,530 gas a byte", 20, TEXT, room=460))
    b.append(bar(x0, y + 4, 1170 - x0, 38, RED))
    b.append(f'<path d="M{1170 - 44},{y - 1} l12,48 M{1170 - 30},{y - 1} l12,48" stroke="{BG}" stroke-width="6"/>')  # a break
    b.append(text(x0 + 14, y + 30, f"{tr(big, 0)} · {big / year:.0f} years of mainnet's gas", 19, TEXT, bold=True,
                  room=1170 - x0 - 70))
    b.append(text(x0, y + 68, f"off the scale: {times:.0f} times the amber bar", 18, MUTED, room=660))
    y += 86
    xe = x0 + per * g["adoption_cold"] / 1e12
    b.append(text(30, y + 29, "adopted with SETCODEFROM", 20, TEXT, room=460))
    b.append(bar(x0, y + 4, xe - x0, 38, PURPLE))
    b.append(text(xe + 12, y + 30, f"{tr(g['adoption_cold'])}: the same", 19, PURPLE, room=W - 30 - xe - 12))
    p = g["proxy_45_bytes"]
    y += 78
    b.append(text(30, y, f"the code of a 45-byte proxy: {n(p['deposit_today'])} gas then, {n(p['deposit_8037'])} under EIP-8037 · "
                         f"an adoption: {n(p['adoption'])}", 20, TEXT, room=1140))
    b.append(text(30, y + 32, f"not counted: the new account itself, {n(p['new_account_8037'])} gas under EIP-8037 on either road",
                  20, TEXT, room=1140))
    b.append(text(30, y + 64, f"one 64 KiB copy under EIP-8037: {n(g['one_64kib_copy_8037'])} gas, more than a 60-million-gas block holds",
                  20, MUTED, room=1140))
    svg("f17-copy-gas", W, H, "Gas for the code of a year's copies: as paid, under EIP-8037, and adopted", b)


def f18():
    bal = CENSUS["bal"]
    s, m = bal["saved_share_per_block"], bal["if_64kib"]["bal_multiple_per_block"]
    H = 700
    b = [head("// in block access lists: duplicated code, block by block")]
    b.append(text(30, 84, "what an EIP-7928 list would have carried for the same year: every block, ranked", 19, MUTED,
                  room=1140))
    # left: the share of a list that is duplicated code
    px, pw = 30, 640
    b.append(rect(px, 106, pw, 424, stroke=LINE, sw=2.5))
    b.append(text(px + 20, 142, "what the hash form would save of a block's list", 20, TEXT, bold=True, room=pw - 36))
    rows = [("p50", "the typical block"), ("p75", "1 block in 4"), ("p90", "1 in 10"), ("p95", "1 in 20"),
            ("p99", "1 in 100"), ("p99.9", "1 in 1,000"), ("max", "the largest")]
    bx, full = px + 322, 190  # bars: `full` pixels for 30 %
    for i, (k, what) in enumerate(rows):
        y = 172 + i * 48
        b.append(text(px + 20, y + 22, k, 20, TEXT, bold=True, room=70))
        b.append(text(px + 96, y + 22, what, 19, MUTED, room=222))
        v = s[k]
        w = min(v / 0.30, 1.0) * full
        b.append(bar(bx, y + 4, max(w, 1.5), 26, KEY if v >= 0.10 else PURPLE))
        if v > 0.30:  # off the scale: a break in the bar
            b.append(f'<path d="M{bx + full - 30},{y - 1} l10,36 M{bx + full - 20},{y - 1} l10,36" stroke="{BG}" stroke-width="5"/>')
        b.append(text(bx + w + 12, y + 23, pc(v, 3 if v < 0.001 else (2 if v < 0.01 else 1)), 19, TEXT, room=110))
    # right: if the copies were real contracts
    qx, qw = 690, 480
    b.append(rect(qx, 106, qw, 424, stroke=LINE, sw=2.5))
    b.append(text(qx + 20, 142, "if every copy were a full 64 KiB", 20, TEXT, bold=True, room=qw - 36))
    b.append(text(qx + 20, 168, "contract, the list would be", 20, TEXT, bold=True, room=qw - 36))
    for i, (k, what) in enumerate((("p50", "the typical block"), ("p90", "1 block in 10"), ("p95", "1 in 20"),
                                   ("p99", "1 in 100"))):
        y = 206 + i * 56
        mult = m[k]
        b.append(text(qx + 20, y + 26, f"× {mult:.1f}" if mult < 10 else f"× {mult:.0f}", 28, RED if mult >= 10 else KEY,
                      bold=True, room=150))
        b.append(text(qx + 176, y + 24, what, 19, MUTED, room=qw - 190))
    b.append(line(qx + 20, 436, qx + qw - 20, 436, LINE, 2))
    b.append(text(qx + 20, 472, "with SETCODEFROM's hash form:", 20, PURPLE, bold=True, room=qw - 36))
    b.append(text(qx + 20, 502, "about 37 bytes a copy, at any size", 20, TEXT, room=qw - 36))
    tot, saved = bal["raw_bal_bytes_in_window_estimate"], bal["saved_bytes_in_window"]
    b.append(text(30, 578, f"over the year: the hash form saves {pc(bal['saved_share_overall'], 2)} of the lists' bytes "
                           f"({saved / 1e9:.1f} of {tot / 1e9:.0f} GB)", 21, TEXT, room=1140))
    b.append(text(30, 612, f"{pc(bal['blocks_where_saved_share_over_10pct'])} of blocks would be more than a tenth smaller: "
                           "the saving sits in the tail", 21, TEXT, room=1140))
    b.append(text(30, 654, "sizes are estimates in raw bytes: fitted to one EIP-7928 sample of 1,000 blocks, checked on the other",
                  18, MUTED, room=1140))
    svg("f18-access-lists", W, H, "How much of a block access list SETCODEFROM's hash form would save, by percentile of blocks", b)


# --------------------------------------------------------------------------- #
# F19: key now, code later
# --------------------------------------------------------------------------- #
def f19():
    H = 734
    b = [head("// key now, code later")]
    lx, lw, rx, rw, y, h = 30, 450, 720, 450, 84, 410
    b.append(rect(lx, y, lw, h, stroke=GREEN, sw=3))
    b.append(text(lx + 24, y + 44, "Hegotá", 26, GREEN, bold=True, room=lw - 40))
    b.append(text(lx + 24, y + 74, "the fork being scoped now", 19, MUTED, room=lw - 40))
    for i, s in enumerate(["frame transactions (EIP-8141)", "a post-quantum verifier",
                           "set-key in the default code"]):
        b.append(chip(lx + 24, y + 126 + i * 54, s, GREEN, size=20))
    b.append(line(lx + 24, y + 290, lx + lw - 24, y + 290, LINE, 2))
    b.append(key_icon(lx + 40, y + 336, GREEN, s=1.3))
    b.append(text(lx + 114, y + 330, ["EOAs can hold a", "post-quantum key"], 21, TEXT, bold=True, room=lw - 130,
                  lh=1.43))
    b.append(rect(rx, y, rw, h, stroke=PURPLE, sw=3, dash="10 8"))
    b.append(text(rx + 24, y + 44, "a later fork", 26, PURPLE, bold=True, room=rw - 40))
    b.append(text(rx + 24, y + 74, "not designed yet: the candidates", 19, MUTED, room=rw - 40))
    for i, s in enumerate(["code for keyed accounts", "cheap copies of deployed code",
                           "no more 7702-style pointers"]):
        b.append(chip(rx + 24, y + 126 + i * 54, s, PURPLE, size=20))
    b.append(line(rx + 24, y + 290, rx + rw - 24, y + 290, LINE, 2))
    b.append(code_icon(rx + 50, y + 344, PURPLE, s=1.2))
    b.append(text(rx + 114, y + 330, ["accounts that are", "contracts"], 21, TEXT, bold=True, room=rw - 130, lh=1.43))
    # the door: a frame, and its leaf swung open
    dx, dw = 530, 140
    b.append(rect(dx, y + 120, dw, 170, stroke=KEY, fill=BG, sw=3, rx=4))
    b.append(f'<path d="M{dx + 3},{y + 123} L{dx + dw - 40},{y + 140} V{y + 270} L{dx + 3},{y + 287} z" '
             f'fill="{TINT[KEY]}" stroke="{KEY}" stroke-width="2.5" stroke-linejoin="round"/>')
    b.append(f'<circle cx="{dx + dw - 56}" cy="{y + 209}" r="5.5" fill="{KEY}"/>')
    b.append(text(dx + dw / 2, y + 108, "the door", 20, KEY, "middle", bold=True, room=dw + 30))
    b.append(arrow(lx + lw + 6, y + 205, dx - 8, y + 205, KEY, 3))
    b.append(arrow(dx + dw - 30, y + 205, rx - 8, y + 205, KEY, 3))
    yb = y + h + 36
    b.append(rect(30, yb, 1140, 174, stroke=KEY, sw=2.5))
    b.append(text(54, yb + 40, "what keeps the door open", 22, KEY, bold=True, room=1090))
    b.append(text(54, yb + 78, ["the text calls the pointer permanent",
                                "its author says a keyed account can still become a smart account",
                                "the second step would have to be possible, and wanted"],
                  20, TEXT, room=1094, lh=1.5))
    svg("f19-key-now-code-later", W, H, "A key in this fork, code in a later one, and the door between them", b)


FIGURES = [f01, f02, f03, f04, f05, f06, f07, f08, f09, f10, f11, f12, f13, f14, f15, f16, f17, f18, f19]


def main():
    os.makedirs(OUT, exist_ok=True)
    want = sys.argv[1:]
    conv = shutil.which("rsvg-convert")
    for f in FIGURES:
        if want and not any(f.__name__.startswith(p) for p in want):
            continue
        f()
    if OVERFLOW:
        sys.exit("labels that do not fit:\n  " + "\n  ".join(OVERFLOW))
    if not conv:
        print("  rsvg-convert not found: PNGs not written")
        return
    quant = shutil.which("magick")
    for name in WRITTEN:
        src = os.path.join(OUT, name + ".svg")
        png = src[:-4] + ".png"
        subprocess.run([conv, "-w", str(2 * W), src, "-o", png], check=True)
        if quant:  # flat colours: a 255-colour palette is a third of the size and looks the same;
            # without the date and time chunks the same SVG always gives the same bytes
            subprocess.run([quant, png, "-colors", "255", "-define", "png:compression-level=9",
                            "-define", "png:exclude-chunks=date,time", "PNG8:" + png], check=True)


if __name__ == "__main__":
    main()
