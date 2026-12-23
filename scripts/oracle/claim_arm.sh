#!/usr/bin/env bash
# Claim Oracle Cloud Always Free A1 ARM capacity via OCI CLI.
# Usage: ./claim_arm.sh [--env-file /path/to/oracle.env]
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  if command -v python >/dev/null 2>&1; then
    PYTHON_BIN=python
  else
    echo "python3 is required" >&2
    exit 1
  fi
fi

exec "$PYTHON_BIN" "$DIR/claim_arm.py" "$@"
