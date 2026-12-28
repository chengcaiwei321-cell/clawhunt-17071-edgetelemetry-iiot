#!/usr/bin/env bash
set -euo pipefail

# Standard Harbor reference solution installer.
# Works both inside a Harbor container (/app/app) and in local testing (TARGET_APP_DIR).
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET_DIR="${TARGET_APP_DIR:-/app/app}"

mkdir -p "$TARGET_DIR"
cp -f "$SCRIPT_DIR"/reference_app/*.py "$TARGET_DIR"/

echo "[solve.sh] Reference implementation installed into $TARGET_DIR"
