#!/bin/sh
# Usage: run.sh <worktree> <log-name> <REPLAY_RULE> <test path> [extra pytest args...]
# Fills the given tests for Bogota with EELS in-process (no client, no Hive) and
# writes the commit, the command, the full output and peak memory to logs/<log-name>.log.
set -u
WT=$1; NAME=$2; RULE=$3; shift 3
HERE=$(cd "$(dirname "$0")" && pwd)
LOG=$HERE/logs/$NAME.log
cd "$WT" || exit 1
{
  echo "# worktree: $WT"
  echo "# commit: $(git rev-parse HEAD)"
  echo "# uncommitted diff vs commit (sha256): $(git diff HEAD | shasum -a 256 | cut -c1-16)"
  echo "# REPLAY_RULE=$RULE"
  echo "# cmd: uvx uv@latest run fill --fork Bogota $* --clean --output /tmp/sdrv-$NAME -v -p no:cacheprovider"
  REPLAY_RULE=$RULE /usr/bin/time -l uvx uv@latest run fill --fork Bogota "$@" \
    --clean --output /tmp/sdrv-$NAME -v -p no:cacheprovider 2>&1
} > "$LOG" 2>&1
grep -E "(PASSED|FAILED|ERROR) |[0-9]+ (passed|failed)|maximum resident" "$LOG" | sed 's/^.*::/::/' | tail -40
