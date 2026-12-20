#!/bin/sh
# Control must reproduce the real receipt on three seed transactions (one existing contract, one with
# many proxy SELFDESTRUCTs, one created-and-destroyed by a factory). Exits 1 if any receipt differs.
set -e
cd "$(dirname "$0")/.."
export CF_EELS="${CF_EELS:-$HOME/checkouts/cf-eels}"
"$CF_EELS/.venv/bin/python" harness/test_frame_revert.py
"$CF_EELS/.venv/bin/python" harness/run.py --check
