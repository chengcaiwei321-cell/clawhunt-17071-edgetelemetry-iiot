#!/usr/bin/env bash
set -euo pipefail

# Standard Harbor verifier entrypoint.
# Runs pytest on test_outputs.py and writes reward (1 or 0) to REWARD_FILE.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REWARD_FILE="${REWARD_FILE:-/logs/verifier/reward.txt}"
APP_PARENT="${APP_PARENT:-/app}"

mkdir -p "$(dirname "$REWARD_FILE")"

set +e
PYTHONPATH="$APP_PARENT:${PYTHONPATH:-}" python3 -m pytest "$SCRIPT_DIR/test_outputs.py" -v --tb=short
STATUS=$?
set -e

if [ "$STATUS" -eq 0 ]; then
  echo "1" > "$REWARD_FILE"
  echo "[test.sh] ALL CHECKS PASSED -> reward=1"
  exit 0
else
  echo "0" > "$REWARD_FILE"
  echo "[test.sh] VERIFICATION FAILED (exit=$STATUS) -> reward=0"
  exit "$STATUS"
fi
