#!/usr/bin/env python3
"""Draws the article's figures as self-contained SVGs in the site's CRT palette.

    python3 make_figures.py          # writes figures/f01-....svg ... and a PNG of each
    python3 make_figures.py f04      # only the figures whose name starts with f04

Stdlib only; the PNGs (twice the SVG's size) need `rsvg-convert` on the PATH and are skipped with a note if it is
missing; ImageMagick's `magick`, when present, shrinks them to a palette. Every label goes through text(), which
refuses strings wider than the room they were given, and every pill through chip(), which refuses to leave the
canvas, so a wording change that would overflow fails here instead of in the browser.

Colours carry meaning across all figures:
    green   keeps working, or closed (the replay cannot happen)
    amber   works at a cost, or still open
    red     breaks, replays, or is lost
    blue    the protocol's machinery: frames, transactions, rules
    purple  contract code

Every number is read from data/ (data/README.md says which script made each file).
"""
import collections
import csv
import json
import os
import shutil
import subprocess
import sys
from html import escape

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "figures")
DATA = os.path.join(HERE, "data")

BG, PANEL, LINE = "#050805", "#0a120a", "#182818"
TEXT, MUTED = "#e2e6e2", "#aab0aa"
GREEN, KEY, PURPLE, BLUE, RED = "#33ff33", "#e8a83a", "#b491f0", "#6fb2e8", "#ff9a9f"
TINT = {GREEN: "#0f2a12", KEY: "#2a1f08", PURPLE: "#1f1530", BLUE: "#0b1d2c", RED: "#2a1214", MUTED: "#141a14",
        TEXT: "#141a14"}
FONT = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'DejaVu Sans Mono', monospace"
ADV = 0.62  # monospace advance per unit of font size, with a little slack over Menlo's 0.602
W = 1200
EDGE = 24   # nothing is drawn closer than this to the left or right edge


def tsv(name):
    with open(os.path.join(DATA, name), encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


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


def mark(cx, cy, kind=True, r=16):
    """Circled tick (True), cross (False), amber dash ('half': at a cost) or grey dash ('none')."""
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


def num(cx, cy, k, color=BLUE, r=17, size=20):
    """A numbered badge."""
    return (f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{TINT.get(color, PANEL)}" stroke="{color}" '
            f'stroke-width="2.5"/>' + text(cx, cy + size * 0.35, str(k), size, color, "middle", bold=True))


def head(s):
    return text(30, 46, s, 22, GREEN, bold=True, spacing=2, room=W - 60 - len(s) * 2)


def panel(x, y, w, h, title, color=LINE, title_color=None, tsize=22):
    """A titled panel; the title sits inside, top left."""
    out = rect(x, y, w, h, stroke=color, sw=2.5)
    out += text(x + 20, y + 38, title, tsize, title_color or color, bold=True, room=w - 36)
    return out


def bar(x, y, w, h, color, opacity=0.55):
    return (f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(w, 0):.1f}" height="{max(h, 0):.1f}" fill="{color}" '
            f'fill-opacity="{opacity}" stroke="{color}" stroke-width="1.5"/>')


def n(v):
    return f"{v:,.0f}"


def pc(x, digits=1):
    return f"{100 * x:.{digits}f} %"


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
# F1: the replay, as EIP-8141 and EIP-6780 read today
# --------------------------------------------------------------------------- #
def f01():
    H = 736
    b = [head("// how a frame transaction can be included again")]
    b.append(panel(30, 74, 610, 486, "one sponsored frame transaction", BLUE, TEXT))
    rows = [("DEPLOY", BLUE, "deploys the sender S", "CREATE2 · S has code, nonce 0"),
            ("VERIFY", BLUE, "S approves execution", ""),
            ("VERIFY", KEY, "the payer approves payment", "S's nonce 0 → 1 · payer charged"),
            ("SENDER", RED, "S runs SELFDESTRUCT", "S was created in this transaction")]
    for i, (mode, col, what, sub) in enumerate(rows):
        y = 140 + i * 82
        b.append(rect(52, y, 566, 68, stroke=col, sw=2))
        b.append(num(80, y + 34, i, col))
        b.append(tag(108, y + 34, mode, col, size=18, w=104))
        b.append(text(228, y + 30, what, 20, TEXT, room=380))
        if sub:
            b.append(text(228, y + 56, sub, 17, MUTED, room=380))
    b.append(line(52, 482, 618, 482, LINE, 2))
    b.append(text(52, 512, "end of transaction: EIP-6780 deletes S", 20, RED, bold=True, room=566))
    b.append(text(52, 538, "code gone, nonce back to 0", 18, MUTED, room=566))
    # the inclusions
    b.append(panel(670, 74, 500, 486, "the same transaction, again", RED, TEXT))
    incs = [("block N", "included", "payer −fee"), ("block N", "included again", "payer −fee"),
            ("block N+1", "and again", "payer −fee")]
    for i, (blk, what, cost) in enumerate(incs):
        y = 140 + i * 112
        b.append(rect(692, y, 456, 92, stroke=RED if i else KEY, sw=2))
        b.append(text(712, y + 32, f"{blk} · {what}", 20, TEXT, bold=True, room=420))
        b.append(text(712, y + 62, "same hash · tx.nonce 0 = S's nonce 0", 17, MUTED, room=420))
        b.append(text(1128, y + 32, cost, 18, RED, "end", room=150))
        if i < 2:
            b.append(arrow(920, y + 94, 920, y + 110, RED, 2.6))
    b.append(text(692, 512, "anyone holding it can resubmit", 19, TEXT, room=456))
    b.append(text(692, 538, "a builder includes it directly", 18, MUTED, room=456))
    b.append(text(30, 606, "The nonce is the only state that binds a frame transaction to one inclusion. A sender that the", 19,
                  TEXT, room=1140))
    b.append(text(30, 636, "transaction deployed counts as created in that transaction, so EIP-6780 still deletes it.", 19,
                  TEXT, room=1140))
    b.append(text(30, 680, "run in EELS (execution-specs#4166, forks/bogota 125048f8): included 3 times, payer charged 3 times,",
                  18, MUTED, room=1140))
    b.append(text(30, 708, "the same with an EOA payer and with the EIP's reference paymaster", 18, MUTED, room=1140))
    svg("f01-replay", W, H, "A frame transaction that deploys its sender and self-destructs it can be included again", b)


# --------------------------------------------------------------------------- #
# F2: which rules close the replay
# --------------------------------------------------------------------------- #
RULES = [("T", "today", "EIP-6780 per transaction"),
         ("A", "revert", "EIPs#12946, in the text"),
         ("B", "SENDALL in frames", "Jochem's proposal"),
         ("C", "EIP-6780 per frame", "EIPs#12898"),
         ("C+", "C, approve in VERIFY only", "with EIPs#12907"),
         ("D", "EIP-4758 everywhere", "the PFI fallback"),
         ("E", "never delete tx.sender", "soispoke's suggestion")]
ROUTES = [("sender_frame", ["S destroyed", "in a later frame"]),
          ("deploy_frame", ["S destroyed", "in deploy frame"]),
          ("constructor", ["S destroyed", "by constructor"]),
          ("collision", ["collision", "~2^80 search"])]


def f02():
    rows = tsv("replay_matrix.tsv")
    out = {}
    for r in rows:
        key = ("C+" if r["rule"] == "CPLUS" else r["rule"], r["route"])
        o = r["outcome"]
        if o.startswith("= rule B"):
            o = out.get(("B", r["route"]), o)
        out.setdefault(key, o)
    for k, o in list(out.items()):  # D was run as B; take B's cell
        if o.startswith("= rule B"):
            out[k] = out[("B", k[1])]
    H = 800
    b = [head("// which rules stop it")]
    b.append(text(30, 84, "every cell is an EELS run of the replay tests (forks/bogota 125048f8; rule A = execution-specs#4199)",
                  18, MUTED, room=1140))
    x0, cw = 450, 180
    for j, (rid, lab) in enumerate(ROUTES):
        cx = x0 + j * cw + cw / 2
        b.append(text(cx, 132, lab, 17, TEXT, "middle", room=cw - 8))
    for i, (rid, name, src) in enumerate(RULES):
        y = 196 + i * 72
        b.append(rect(30, y - 30, 1140, 62, stroke=LINE, fill=PANEL if i % 2 else BG, sw=1.5, rx=8))
        b.append(tag(44, y, rid, BLUE, size=19, w=58))
        b.append(text(118, y - 4, name, 20, TEXT, bold=True, room=325))
        b.append(text(118, y + 20, src, 16, MUTED, room=325))
        for j, (route, _) in enumerate(ROUTES):
            o = out[(rid, route)]
            cx = x0 + j * cw + cw / 2
            if o.lower().startswith("replays"):
                times = o.split()[1].rstrip(",")
                b.append(mark(cx - 58, y, False))
                b.append(text(cx - 34, y + 7, f"replays {times}", 17, RED, room=120))
            elif "first inclusion" in o:
                b.append(mark(cx - 58, y, True))
                b.append(text(cx - 34, y + 7, "never valid", 17, GREEN, room=120))
            else:
                b.append(mark(cx - 58, y, True))
                b.append(text(cx - 34, y + 7, "once only", 17, GREEN, room=120))
    y = 196 + len(RULES) * 72 + 10
    b.append(text(30, y, "\"once only\": the second inclusion is invalid (nonce too low). \"never valid\": an approval it needs", 18,
                  TEXT, room=1140))
    b.append(text(30, y + 28, "can never happen. The collision route needs a key whose address is also a CREATE2 address.",
                  18, TEXT, room=1140))
    b.append(text(30, y + 56, "D was run as B: in a frame transaction they are the same rule.", 18, MUTED, room=1140))
    svg("f02-closure", W, H, "Which SELFDESTRUCT rules stop the replay, by route", b)


# --------------------------------------------------------------------------- #
# F3: a year of SELFDESTRUCT, month by month
# --------------------------------------------------------------------------- #
FAMS = [("1 builder payment", "builders paying proposers", BLUE),
        ("2 XEN Torrent proxies", "XEN Torrent claims", PURPLE),
        ("4 ephemeral: via contract call", "made and destroyed by a contract", KEY),
        ("3 ephemeral: deploy tx", "made and destroyed by a deploy tx", RED),
        ("5 existing contract, other", "other existing contracts", MUTED)]


def f03():
    per = collections.defaultdict(lambda: collections.Counter())
    for r in tsv("fam_daily.tsv"):
        per[r["d"][:7]][r["fam"]] += int(r["n_tx"])
    txs = {r["month"]: int(r["txs"]) for r in tsv("txcount.tsv")}
    months = sorted(per)
    top = max(sum(per[m].values()) for m in months)
    scale = 520000
    assert top <= scale
    H = 700
    x0, y0, ph = 130, 560, 400
    bw = 64
    gap = (1140 - x0 + 30 - 13 * bw) / 13
    b = [head("// a year of SELFDESTRUCT: transactions per month")]
    b.append(text(30, 84, "mainnet, 2025-12-17 to 2026-12-17 (first and last months partial) · on top: % of all transactions",
                  18, MUTED, room=1140))
    for k in range(0, 6):
        v = k * 100000
        y = y0 - ph * v / scale
        b.append(line(x0 - 8, y, 1170, y, LINE, 1.5))
        b.append(text(x0 - 16, y + 6, f"{v // 1000}k" if v else "0", 17, MUTED, "end", room=90))
    for i, m in enumerate(months):
        x = x0 + i * (bw + gap)
        y = y0
        for fam, _, col in FAMS:
            h = ph * per[m][fam] / scale
            b.append(bar(x, y - h, bw, h, col, 0.7))
            y -= h
        share = sum(per[m].values()) / txs[m]
        b.append(text(x + bw / 2, y - 10, f"{100 * share:.2f}", 15, TEXT, "middle", room=bw + gap))
        b.append(text(x + bw / 2, y0 + 26, m[2:4] + "/" + m[5:], 15, MUTED, "middle", room=bw + gap))
    i8 = months.index("2026-08")
    xa = x0 + i8 * (bw + gap)
    b.append(path(f"M{xa - 70},{250} C{xa - 40},{262} {xa - 20},{300} {xa + 10},{330}", BLUE, 2.6))
    b.append(text(xa - 80, 228, "5 Aug 2026: a relay's payment forwarder", 18, BLUE, "end", room=520))
    b.append(text(xa - 80, 252, "(builders pay proposers through it)", 17, MUTED, "end", room=520))
    for k, (fam, lab, col) in enumerate(FAMS):
        lx, ly = 30 + (k % 3) * 390, 616 + (k // 3) * 30
        b.append(bar(lx, ly - 15, 16, 16, col, 0.8))
        b.append(text(lx + 26, ly, lab, 17, TEXT, room=360))
    svg("f03-year", W, H, "SELFDESTRUCT transactions per month on mainnet, by use", b)


# --------------------------------------------------------------------------- #
# F6: the builders' payment forwarder
# --------------------------------------------------------------------------- #
def f06():
    classes = {r["class"]: r for r in tsv("builder_recipient_classes.tsv") if not r["class"].startswith("#")}
    gas = {(r["pattern"], r["recipient"][:40]): r for r in tsv("builder_gas.tsv")}
    H = 790
    b = [head("// the builders' payment forwarder: 20 bytes")]
    code = [("5f 35", "read the calldata", MUTED),
            ("80 60e0 1c", "first 4 bytes: a timestamp", MUTED),
            ("42 18 600f 57", "wrong block? jump to revert", KEY),
            ("6040 1c", "bytes 4-23: the fee recipient", MUTED),
            ("ff", "SELFDESTRUCT: pay, run no code", GREEN),
            ("5b 5f5f fd", "revert", KEY)]
    b.append(panel(30, 74, 560, 400, "0xfeeeeee4…7ffc", PURPLE, PURPLE))
    for i, (hexs, what, col) in enumerate(code):
        y = 150 + i * 50
        b.append(text(52, y, hexs, 20, col, bold=True, room=180))
        b.append(text(232, y, what, 17, TEXT if col != MUTED else MUTED, room=340))
    b.append(text(52, 456, "deployed through the CREATE2 deployer", 16, MUTED, room=520))
    # why
    b.append(panel(610, 74, 560, 400, "why a relay wrote it", BLUE, TEXT))
    why = [("binds the payment to one slot", "a leaked or reorged payment", "cannot pay twice"),
           ("pays without running", "the recipient's code", "fixed cost, cannot be refused"),
           ("not to save gas", "29,022 gas against 21,000 for a", "transfer, 22,446 for a CALL")]
    for i, (a, b1, c1) in enumerate(why):
        y = 140 + i * 104
        b.append(mark(640, y + 4, True if i < 2 else "half"))
        b.append(text(670, y + 11, a, 19, TEXT, bold=True, room=480))
        b.append(text(670, y + 39, b1, 17, MUTED, room=480))
        b.append(text(670, y + 63, c1, 17, MUTED, room=480))
    b.append(text(632, 448, ["gattaca-com/helix#466, merged 2026-08-05", "the slot check fired 108 times"], 16, MUTED, room=520, lh=1.25))
    # recipients
    b.append(text(30, 520, "who it paid: 46,970 ETH to 34,999 fee recipients (shares of ETH, the 2,000 largest)", 19,
                  TEXT, bold=True, room=1140))
    parts = [("EOA", "account without code", GREEN),
             ("contract, accepts", "contract, 2,300 gas enough", GREEN),
             ("contract, needs >2300 gas", "contract, needs more gas", KEY)]
    tot = sum(float(classes[k]["eth"]) for k, _, _ in parts)
    x = 30.0
    for j, (k, lab, col) in enumerate(parts):
        share = float(classes[k]["eth"]) / tot
        w = 1140 * share
        b.append(bar(x, 540, w, 40, col, (0.7, 0.35, 0.5)[j]))
        b.append(text(x + w / 2, 568, pc(share, 0), 18, TEXT, "middle", bold=True, room=max(w - 10, 0)))
        lx = 30 + j * 380
        b.append(bar(lx, 600, 16, 16, col, (0.7, 0.35, 0.5)[j]))
        b.append(text(lx + 26, 614, lab, 17, TEXT, room=350))
        x += w
    prop = {r["class"]: int(r["fee_recipients"]) for r in tsv("proposer_classes.tsv")}
    b.append(text(30, 660, f"reject a full-gas CALL: none of the 2,000 largest (99.5 % of the ETH); "
                           f"{prop['rejects a CALL']} of all {n(sum(prop.values()))} fee recipients", 18, GREEN, room=1140))
    b.append(text(30, 692, "builders send these payments as ordinary transactions; nothing moves them into frames", 18, TEXT,
                  room=1140))
    b.append(text(30, 730, "after Glamsterdam (2027-01-26), ePBS pays the proposer from the builder's staked balance:", 18,
                  TEXT, room=1140))
    b.append(text(30, 758, "a withdrawal on the consensus layer, which runs no code either", 18, TEXT, room=1140))
    svg("f06-builders", W, H, "The builders' payment forwarder, why it exists, and who it pays", b)


# --------------------------------------------------------------------------- #
# F4: who uses it, by four measures
# --------------------------------------------------------------------------- #
def jload(name):
    with open(os.path.join(DATA, name), encoding="utf-8") as fh:
        return json.load(fh)


def real_eth_by_family():
    """Delivered ETH per family without the flash-loan round trips (data/payability_split.json)."""
    out = collections.Counter()
    for k, v in jload("payability_split.json")["by_family_tag_verdict"].items():
        fam, tag, _ = k.split("|")
        if tag == "real":
            out[fam] += v["eth"]
    return out


def f04():
    st = jload("summary_stats.json")
    fam = {r["family"]: r for r in st["by_family"]}
    snd = {r["family"]: r["senders"] for r in st["senders"]}
    eth = real_eth_by_family()
    order = [("1", BLUE, "builders paying proposers"), ("2", PURPLE, "XEN Torrent claims"),
             ("4", KEY, "made and destroyed by a contract"), ("3", RED, "made and destroyed by a deploy tx"),
             ("5", MUTED, "other existing contracts")]
    measures = [("executions", lambda f: fam[f]["executions"], n, st["totals"]["executions"]),
                ("transactions", lambda f: fam[f]["transactions"], n, st["totals"]["transactions"]),
                ("senders", lambda f: snd[f], n, st["senders_total"]["senders"]),
                ("ETH delivered", lambda f: eth.get(f, 0.0), lambda v: f"{v:,.0f}", None)]
    H = 700
    b = [head("// who uses SELFDESTRUCT: one year, four measures")]
    b.append(text(30, 84, "mainnet, 2025-12-17 to 2026-12-17 · ETH without flash-loan round trips · a few senders and",
                  18, MUTED, room=1140))
    b.append(text(30, 108, "transactions fall in two groups, so a bar's parts can sum to slightly more than its total", 18,
                  MUTED, room=1140))
    for i, (lab, get, fmt, unique) in enumerate(measures):
        y = 150 + i * 112
        tot = sum(get(f) for f, _, _ in order)
        b.append(text(30, y + 6, lab, 20, TEXT, bold=True, room=260))
        b.append(text(30, y + 32, fmt(unique if unique is not None else tot), 18, MUTED, room=260))
        x = 270.0
        for f, col, _ in order:
            v = get(f)
            w = 900 * v / tot
            b.append(bar(x, y - 16, w, 56, col, 0.7))
            if w > 64:
                b.append(text(x + w / 2, y + 18, pc(v / tot, 0), 17, TEXT, "middle", bold=True, room=w - 6))
            x += w
    for k, (f, col, lab) in enumerate(order):
        lx, ly = 30 + (k % 3) * 390, 600 + (k // 3) * 30
        b.append(bar(lx, ly - 15, 16, 16, col, 0.8))
        b.append(text(lx + 26, ly, lab, 17, TEXT, room=360))
    c = st["sender_concentration"]
    b.append(text(30, 676, f"{c['gt1000']} senders sent {pc(c['txs_gt1000'] / c['txs'])} of the transactions; "
                           f"{n(c['le10'])} senders sent ten or fewer", 18, TEXT, room=1140))
    svg("f04-who", W, H, "Who uses SELFDESTRUCT, by executions, transactions, senders and ETH", b)


# --------------------------------------------------------------------------- #
# F7: could a plain value CALL have paid it?
# --------------------------------------------------------------------------- #
def f07():
    tot = jload("payability_split.json")["totals"]
    parts = [("no code", "recipient has no code", GREEN, 0.75),
             ("call works", "a CALL with 2,300 gas works", GREEN, 0.4),
             ("needs >2300 gas", "a CALL needs more gas", KEY, 0.5),
             ("call fails", "a CALL fails", RED, 0.8)]
    prop = {r["class"]: int(r["fee_recipients"]) for r in tsv("proposer_classes.tsv")}
    pparts = [("no code", GREEN, 0.75), ("accepts 2,300 gas", GREEN, 0.4), ("needs more than 2,300 gas", KEY, 0.5),
              ("rejects a CALL", RED, 0.8)]
    H = 690
    b = [head("// could a plain value CALL have paid it instead?")]
    b.append(text(30, 84, "every SELFDESTRUCT that delivered ETH in the year, without flash-loan round trips; the CALL",
                  18, MUTED, room=1140))
    b.append(text(30, 108, "replayed from the same contract, with the same value, at the block before the payment",
                  18, MUTED, room=1140))
    rows = [("payments", "payments", n), ("ETH", "eth", lambda v: f"{v:,.0f} ETH")]
    for i, (lab, key, fmt) in enumerate(rows):
        y = 160 + i * 120
        vals = [tot[f"real|{k}|{key}"] for k, _, _, _ in parts]
        whole = sum(vals)
        b.append(text(30, y + 6, lab, 20, TEXT, bold=True, room=200))
        b.append(text(30, y + 32, fmt(whole), 17, MUTED, room=230))
        x = 260.0
        for (k, _, col, op), v in zip(parts, vals):
            w = 910 * v / whole
            b.append(bar(x, y - 16, max(w, 3), 56, col, op))
            if w > 70:
                b.append(text(x + w / 2, y + 18, pc(v / whole, 0), 17, TEXT, "middle", bold=True, room=w - 6))
            x += w
        fail = vals[-1] / whole
        b.append(text(1170, y + 62, f"a CALL fails: {pc(fail, 2)}", 17, RED, "end", bold=True, room=400))
    for k, (_, lab, col, op) in enumerate(parts):
        lx, ly = 30 + (k % 2) * 585, 410 + (k // 2) * 30
        b.append(bar(lx, ly - 15, 16, 16, col, op))
        b.append(text(lx + 26, ly, lab, 17, TEXT, room=540))
    y = 500
    whole = sum(prop.get(k, 0) for k, _, _ in pparts)
    b.append(text(30, y, f"the builders' case: all {n(whole)} proposer fee recipients of the year, paid by a CALL from the",
                  19, TEXT, bold=True, room=1140))
    b.append(text(30, y + 26, "forwarder with the median payment", 19, TEXT, bold=True, room=1140))
    x = 30.0
    for k, col, op in pparts:
        v = prop.get(k, 0)
        w = 1140 * v / whole
        b.append(bar(x, y + 50, max(w, 3), 44, col, op))
        if w > 70:
            b.append(text(x + w / 2, y + 79, f"{pc(v / whole, 0)}", 17, TEXT, "middle", bold=True, room=w - 6))
        x += w
    b.append(text(30, y + 130, f"rejects a CALL: {prop.get('rejects a CALL', 0)} fee recipients, one of them the beacon "
                               "chain deposit contract", 18, RED, room=1140))
    b.append(text(30, y + 158, f"needs more than 2,300 gas: {n(prop.get('needs more than 2,300 gas', 0))} (a transfer() would fail, "
                               "a CALL with gas works)", 18, KEY, room=1140))
    svg("f07-payability", W, H, "Could a plain value CALL have delivered the ETH that SELFDESTRUCT delivered?", b)


# --------------------------------------------------------------------------- #
# F8: rules A and B on real transactions
# --------------------------------------------------------------------------- #
def f08():
    rows = tsv("counterfactual_outcomes.tsv")
    samp = collections.defaultdict(collections.Counter)
    named = collections.Counter()
    for r in rows:
        k = r["rows"]
        t = int(r["transactions"])
        assert r["control_match"] == "True"
        if k.startswith("sample-fam"):
            samp[k[-1]][("A", r["outcome_A"])] += t
            samp[k[-1]][("B", r["outcome_B"])] += t
        named[("A", r["outcome_A"])] += t
        named[("B", r["outcome_B"])] += t
    total = sum(int(r["transactions"]) for r in rows)
    fams = [("1", "builders paying proposers"), ("2", "XEN Torrent claims"), ("3", "made and destroyed by a deploy tx"),
            ("4", "made and destroyed by a contract"), ("5", "other existing contracts")]
    H = 720
    b = [head("// the two rules, replayed on real transactions")]
    b.append(text(30, 84, f"{total} mainnet transactions re-executed on their own pre-state in EELS; every unchanged run",
                  18, MUTED, room=1140))
    b.append(text(30, 108, "reproduced the real receipt and state diff · rows: a random sample of each group of the year", 18,
                  MUTED, room=1140))
    xa, xb, cw = 470, 830, 330
    b.append(tag(xa, 152, "A: SELFDESTRUCT reverts", RED, size=18, w=cw))
    b.append(tag(xb, 152, "B: SENDALL, never deletes", BLUE, size=18, w=cw))
    for i, (f, lab) in enumerate(fams):
        y = 210 + i * 66
        c = samp[f]
        nn = sum(v for (r, _), v in c.items() if r == "A")
        b.append(text(30, y + 6, lab, 19, TEXT, room=420))
        b.append(text(30, y + 30, f"{nn} sampled", 16, MUTED, room=420))
        # A
        rev = c[("A", "tx_reverts")]
        b.append(bar(xa, y - 18, cw * rev / nn, 40, RED, 0.45))
        b.append(text(xa + 12, y + 8, f"whole tx fails: {rev}/{nn}", 17, TEXT, room=cw - 20))
        # B
        unch, pers = c[("B", "unchanged")], c[("B", "persists")]
        if unch:
            b.append(bar(xb, y - 18, cw * unch / nn, 40, GREEN, 0.4))
            b.append(text(xb + 12, y + 8, f"no change: {unch}/{nn}", 17, TEXT, room=cw - 20))
        if pers:
            b.append(bar(xb, y - 18, cw * pers / nn, 40, KEY, 0.45))
            b.append(text(xb + 12, y + 8, f"account stays: {pers}/{nn}", 17, TEXT, room=cw - 20))
    y = 560
    div = named[("A", "diverges")]
    b.append(line(30, y - 26, 1170, y - 26, LINE, 2))
    b.append(text(30, y, f"across all {total} replays, {div} succeed under A with a different effect: a caller ignored the",
                  19, TEXT, room=1140))
    b.append(text(30, y + 28, "failed call and went on (next figure). None of them is in the random sample.", 19, TEXT,
                  room=1140))
    b.append(text(30, y + 70, "A changes nothing until a sender picks a frame transaction; the bars show what happens when it does.",
                  18, MUTED, room=1140))
    b.append(text(30, y + 98, "B changes only what EIP-6780 deletes today: the contract made in the same transaction stays.",
                  18, MUTED, room=1140))
    svg("f08-replayed", W, H, "Rules A and B replayed on real mainnet transactions, by use", b)


# --------------------------------------------------------------------------- #
# F10: a deposit address under each rule
# --------------------------------------------------------------------------- #
def f10():
    ru = jload("reuse_summary.json")
    H = 636
    b = [head("// a reused deposit address, under each rule")]

    def step(x, y, s, col, w=150, h=60):
        return rect(x, y - h / 2, w, h, stroke=col, fill=TINT.get(col, PANEL), sw=2.5, rx=8) + \
            text(x + w / 2, y + 7, s, 20, col, "middle", bold=True, room=w - 10)

    stuck = [("deposit", MUTED), ("create", BLUE), ("sweep", BLUE), ("stays", KEY), ("deposit", MUTED),
             ("create ✗", RED), ("stuck", RED)]
    # the rule in words, a note beside it, the lane's colour, its steps
    lanes = [("today (EIP-6780)", "", GREEN,
              [("deposit", MUTED), ("create", BLUE), ("sweep", BLUE), ("destroy", GREEN), ("deposit", MUTED),
               ("create", BLUE), ("sweep", GREEN)]),
             ("revert, sweep sent in a frame",
              "sweep again: legacy transaction, or a forwarder that does not destroy", KEY,
              [("deposit", MUTED), ("create", BLUE), ("sweep", BLUE), ("destroy ✗", RED), ("all undone", KEY),
               ("funds wait", KEY), ("sweep again", GREEN)]),
             ("SENDALL in frames, sweep sent in a frame by the operator or by anyone", "", RED, stuck),
             ("EIP-4758 everywhere, sweep sent in any transaction", "", RED, stuck)]
    for i, (lab, note, col, steps) in enumerate(lanes):
        y = 142 + i * 122
        b.append(text(30, y - 46, lab, 20, col, bold=True, room=1140))
        if note:
            nx = 30 + tw(lab, 20) + 20
            b.append(text(nx, y - 46, note, 17, MUTED, room=W - 30 - nx))
        x = 30
        for j, (s, c2) in enumerate(steps):
            b.append(step(x, y, s, c2))
            if j < len(steps) - 1:
                b.append(arrow(x + 152, y, x + 166, y, MUTED, 2.4))
            x += 164
    y = 142 + (len(lanes) - 1) * 122 + 62
    b.append(line(30, y, 1170, y, LINE, 2))
    b.append(text(30, y + 36, f"in the year: {n(ru['recreations'])} re-creations of {n(ru['recreated_addresses'])} "
                              f"addresses by {ru['factories']} factories, {n(ru['eth_out_by_recreations'])} ETH plus tokens",
                  18, TEXT, room=1140))
    svg("f10-deposit-address", W, H,
        "A reused deposit address under today's rule, the revert, SENDALL in frames and EIP-4758 everywhere", b)


# --------------------------------------------------------------------------- #
# F9: when a caller survives the revert
# --------------------------------------------------------------------------- #
def f09():
    rows = tsv("counterfactual_outcomes.tsv")
    total = sum(int(r["transactions"]) for r in rows)
    H = 760
    b = [head("// when a caller survives the revert (Paweł's concern)")]
    b.append(text(30, 84, f"the {sum(int(r['transactions']) for r in rows if r['outcome_A'] == 'diverges')} replays of "
                          f"{total} that succeed under the revert with a different effect, in three shapes", 18, MUTED,
                  room=1140))
    cols = [("falls back to WETH", 3, GREEN, ["bridge pays 1,668 ETH", "through a throwaway", "contract"],
             ["the contract fails", "the router catches it", "and deposits WETH"], "same value, another form"),
            ("sweep skipped", 5, KEY, ["factory CREATE2s the", "deposit forwarder"],
             ["the CREATE2 fails", "the factory never checks", "the transaction succeeds"],
             "tokens stay at the deposit address; a later sweep can move them"),
            ("mint skipped", 2, KEY, ["bot creates a helper", "that mints NFTs"],
             ["the helper fails", "the bot never checks", "the transaction succeeds"],
             "nothing minted; the sender paid gas for nothing")]
    for i, (title, k, col, before, after, result) in enumerate(cols):
        x = 30 + i * 386
        b.append(panel(x, 116, 368, 470, title, col, col))
        b.append(text(x + 348, 154, f"×{k}", 22, col, "end", bold=True, room=80))
        b.append(text(x + 20, 202, "today", 17, MUTED, bold=True, room=330))
        b.append(text(x + 20, 230, before, 18, TEXT, room=330, lh=1.35))
        b.append(arrow(x + 184, 318, x + 184, 344, col, 2.6))
        b.append(text(x + 20, 378, "under the revert, in a frame", 17, MUTED, bold=True, room=330))
        b.append(text(x + 20, 406, after, 18, TEXT, room=330, lh=1.35))
        words, lines, cur = result.split(), [], ""
        for w_ in words:
            if tw((cur + " " + w_).strip(), 17) > 330:
                lines.append(cur)
                cur = w_
            else:
                cur = (cur + " " + w_).strip()
        lines.append(cur)
        b.append(line(x + 20, 500, x + 348, 500, LINE, 2))
        b.append(text(x + 20, 530, lines, 17, col, room=330, lh=1.35))
    b.append(text(30, 630, "nobody gained and no ETH moved to a wrong party in these ten; the random sample of 430 has none",
                  19, TEXT, room=1140))
    b.append(text(30, 660, "the eight largest contracts that call a contract holding SELFDESTRUCT check the call's result",
                  19, TEXT, room=1140))
    b.append(text(30, 702, "what the sample cannot show: a contract that skips work on a failed call and pays out anyway", 18,
                  MUTED, room=1140))
    svg("f09-survived-revert", W, H, "The replays where a caller survived the revert and the transaction succeeded", b)


# --------------------------------------------------------------------------- #
# F11: what create-and-destroy will cost
# --------------------------------------------------------------------------- #
def f11():
    lad = {r["pattern"].split(" ")[0]: r for r in tsv("gas_ladder.tsv")}
    pats = [("coinsbuy-usdt", "deposit sweep (USDT) of a fresh address",
             [("today_receipt_gas", "today", MUTED), ("amsterdam_gas", "Glamsterdam (EIP-8037)", RED),
              ("refill_gas", "with EIPs#12892's refill", KEY), ("tcreate_gas", "with TCREATE (by hand)", BLUE),
              ("persistent_forwarder_gas", "≈ a forwarder that stays", GREEN),
              ("plain_call_gas", "deposit address held by a key", GREEN)]),
            ("oneshot-4recip", "batch send to four recipients",
             [("today_receipt_gas", "today", MUTED), ("amsterdam_gas", "Glamsterdam (EIP-8037)", RED),
              ("refill_gas", "with EIPs#12892's refill", KEY), ("tcreate_gas", "with TCREATE (by hand)", BLUE),
              ("persistent_forwarder_gas", "a sender contract that stays", GREEN)])]
    H = 720
    b = [head("// what create-and-destroy costs, now and after Glamsterdam")]
    b.append(text(30, 84, "gas of one real transaction: today's receipt, and the same work under each design (EELS and node)",
                  18, MUTED, room=1140))

    def num_of(s):
        s = s.strip().lstrip("~").split(" ")[0].split("-")[-1]
        return float(s.replace(",", ""))
    x0, per = 400, 2.5e-3  # px per gas
    y0 = 136
    for key, lab, steps in pats:
        r = lad[key]
        b.append(text(30, y0, lab, 20, TEXT, bold=True, room=1140))
        for j, (col_key, slab, col) in enumerate(steps):
            y = y0 + 22 + j * 38
            v = num_of(r[col_key])
            b.append(text(30, y + 20, slab, 17, TEXT, room=360))
            b.append(bar(x0, y + 2, v * per, 26, col, 0.55))
            b.append(text(x0 + v * per + 10, y + 21, f"{v:,.0f}", 17, col, room=W - 30 - x0 - v * per - 10))
        y0 += 22 + len(steps) * 38 + 46
    b.append(text(30, H - 26, "TCREATE (EIP-8360) and PAY (EIP-5920) are CFI for Hegotá, not scheduled", 17, MUTED, room=1140))
    svg("f11-gas", W, H, "Gas of create-and-destroy patterns today, under EIP-8037, with the refill, and with replacements", b)


# --------------------------------------------------------------------------- #
# F5: what each use gets from SELFDESTRUCT, and what else gives it
# --------------------------------------------------------------------------- #
USES = [  # name, size, what SELFDESTRUCT gives it, what else gives it, class
    ("builders pay proposers", "1.55M txs · 17 senders", ["a payment bound to one slot,", "running no recipient code"],
     ["a slot-checked CALL; ePBS", "pays on the consensus layer"], "other means"),
    ("XEN Torrent claims", "27,784 txs · 826 senders", ["nothing: since 2024 the call", "moves no ETH, deletes nothing"],
     ["not needed"], "habit"),
    ("deposit sweepers", "≈342k txs · 130 factories", ["an empty address again, so it", "can be created anew next time"],
     ["new addresses: a forwarder that", "stays, or TCREATE · old: none"], "none for old addresses"),
    ("batch-send tools", "71,770 txs · 371 senders", ["a one-shot contract that pays", "and leaves no code behind"],
     ["a frame transaction batches", "natively; a contract that stays"], "other means"),
    ("pass-through hops", "12,405 txs · 4,285 senders", ["a transfer that shows only", "as an internal one"],
     ["a plain transfer"], "other means"),
    ("withdraw-all helpers", "≈18k txs · ~50 senders", ["the whole balance, without", "running the recipient's code"],
     ["a value CALL"], "other means"),
    ("force-send fallbacks", "bridges, libraries", ["pays a recipient that", "rejects a CALL"],
     ["nothing today; PAY", "(EIP-5920) if it ships"], "none · 0.18 % of ETH"),
    ("old ENS deeds", "133,176 deeds · 8,974 ETH", ["its release ends in", "SELFDESTRUCT, in fixed code"],
     ["none (hand the deed to an", "account that can release it)"], "none"),
]
CLASS_COL = {"other means": GREEN, "habit": MUTED, "none for old addresses": RED, "none · 0.18 % of ETH": RED,
             "none": RED}
CLASS_LINES = {"none for old addresses": ["none for", "old addresses"], "none · 0.18 % of ETH": ["none", "0.18 % of ETH"]}


def f05():
    H = 120 + len(USES) * 84 + 70
    b = [head("// what each use gets from SELFDESTRUCT, and what else gives it")]
    xs = [30, 350, 670, 990]
    for x, h in zip(xs, ("use", "what SELFDESTRUCT gives it", "what else gives it", "substitute?")):
        b.append(text(x, 96, h, 17, MUTED, bold=True, room=320))
    for i, (name, size, gives, other, cls) in enumerate(USES):
        y = 120 + i * 84
        col = CLASS_COL[cls]
        b.append(rect(24, y, 1152, 74, stroke=LINE, fill=PANEL if i % 2 else BG, sw=1.5, rx=8))
        b.append(text(xs[0] + 8, y + 30, name, 19, TEXT, bold=True, room=310))
        b.append(text(xs[0] + 8, y + 56, size, 15, MUTED, room=310))
        b.append(text(xs[1], y + 30, gives, 16, TEXT, room=310, lh=1.45))
        b.append(text(xs[2], y + 30, other, 16, TEXT, room=310, lh=1.45))
        lines = CLASS_LINES.get(cls, [cls])
        b.append(rect(xs[3], y + 12, 176, 50, stroke=col, fill=TINT.get(col, PANEL), sw=2, rx=8))
        b.append(text(xs[3] + 88, y + (43 if len(lines) == 1 else 33), lines, 16, col, "middle", bold=True,
                      room=168, lh=1.2))
    y = 120 + len(USES) * 84 + 30
    b.append(text(30, y, "sizes are for the year to 2026-12-17; \"old addresses\": deposit addresses already given to customers",
                  16, MUTED, room=1140))
    svg("f05-purposes", W, H, "What each use of SELFDESTRUCT gets from it, and what else could give it", b)


# --------------------------------------------------------------------------- #
# F12: the scorecard
# --------------------------------------------------------------------------- #
SC_RULES = ["T", "A", "B", "C", "C+", "D", "E"]
SC_NAMES = {"T": ["today", "(EIP-6780)"], "A": ["revert"], "B": ["SENDALL", "in frames"],
            "C": ["EIP-6780", "per frame"], "C+": ["per frame +", "approve in", "VERIFY only"],
            "D": ["EIP-4758", "everywhere"], "E": ["never delete", "tx.sender"]}
SC_ROWS = [  # use, outcomes per rule in SC_RULES order (sent as a frame transaction; EIP-4758 everywhere: any)
    (["builders pay", "proposers"], "= F = = = = ="),
    (["XEN Torrent", "claims"], "= F = = = = ="),
    (["deposit", "sweepers"], "= F K = = K ="),
    (["batch-send", "tools"], "= F R = = R ="),
    (["pass-through", "hops"], "= F R = = R ="),
    (["withdraw-all", "helpers"], "= F = = = = ="),
    (["force-send", "fallbacks"], "= X R = = R ="),
    (["old ENS", "deeds"], "= F = = = = ="),
]
# outcome: the word in its cell (None draws a tick), its colour, and what the legend says about it
SC_MARK = {"=": (None, GREEN, "same as today"),
           "F": ("fails", KEY, "resend it as an older transaction type"),
           "X": ("differs", KEY, "succeeds, with another effect"),
           "R": ("stays", BLUE, "works, leaves the helper account behind"),
           "K": ("stuck", RED, "the address can never be used again"),
           "open": ("open", RED, "the same transaction can be included again"),
           "closed": ("closed", GREEN, "")}


def sc_cell(cx, cy, k):
    word, col, _ = SC_MARK[k]
    if word is None:
        return (f'<path d="M{cx - 8},{cy + 1} l5,6 l11,-13" fill="none" stroke="{col}" stroke-width="3" '
                f'stroke-linecap="round" stroke-linejoin="round" opacity="0.85"/>')
    return chip(cx, cy, word, col, size=17, anchor="middle", h=34, bold=True)


def f12():
    rows = tsv("replay_matrix.tsv")
    closed = {}
    for r in rows:
        rule = "C+" if r["rule"] == "CPLUS" else r["rule"]
        rep = r["outcome"].lower().startswith("replays") or ("replays" in r["outcome"].lower() and "rule b" not in r["outcome"].lower())
        closed[rule] = closed.get(rule, True) and not rep
    closed["D"] = closed["B"]
    x0, cw, top, pitch = 203, 139, 300, 62  # first rule column, column width, centre of the first use row, row pitch
    H = top + len(SC_ROWS) * pitch + 186
    b = [head("// the scorecard")]
    b.append(text(30, 84, "each use sent in a frame transaction, under each rule (EIP-4758 everywhere: in any transaction)",
                  18, MUTED, room=1140))
    for j, r in enumerate(SC_RULES):  # the rules, by name
        bx, lines = x0 + j * cw + 4, SC_NAMES[r]
        b.append(rect(bx, 110, cw - 8, 78, stroke=BLUE, fill=TINT[BLUE], sw=2, rx=6))
        b.append(text(bx + (cw - 8) / 2, 155 - (len(lines) - 1) * 10, lines, 16, BLUE, "middle", bold=True,
                      room=cw - 16, lh=1.25))
    y = 226  # first: does the rule fix the bug
    b.append(rect(24, y - 28, 1152, 56, stroke=GREEN, fill=BG, sw=2, rx=8))
    b.append(text(40, y - 4, ["closes the", "replay?"], 17, GREEN, bold=True, room=155, lh=1.2))
    for j, r in enumerate(SC_RULES):
        b.append(sc_cell(x0 + j * cw + cw / 2, y, "closed" if closed[r] else "open"))
    for i, (use, outs) in enumerate(SC_ROWS):  # then: what it does to each use
        y = top + i * pitch
        b.append(rect(24, y - 28, 1152, 56, stroke=LINE, fill=PANEL if i % 2 else BG, sw=1.5, rx=8))
        b.append(text(40, y - 4, use, 17, TEXT, room=155, lh=1.2))
        for j, k in enumerate(outs.split()):
            b.append(sc_cell(x0 + j * cw + cw / 2, y, k))
    y = top + len(SC_ROWS) * pitch + 8
    for k, key in enumerate(["=", "F", "X", "R", "K", "open"]):
        lx, ly = 30 + (k // 3) * 580, y + (k % 3) * 42
        b.append(sc_cell(lx + 50, ly, key))
        b.append(text(lx + 112, ly + 6, SC_MARK[key][2], 17, TEXT, room=456))
    b.append(text(30, y + 140, "EIP-6780 per frame alone leaves the collision route open (Figure 2)", 17, MUTED,
                  room=1140))
    svg("f12-scorecard", W, H, "What each rule does to each use of SELFDESTRUCT, and whether it closes the replay", b)


FIGURES = [f01, f02, f03, f04, f05, f06, f07, f08, f09, f10, f11, f12]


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
