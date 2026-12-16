#!/bin/sh
# Run the Haggle evaluation and validate every published number. Exits non-zero on any unmet target or mismatch.
set -e
cd "$(dirname "$0")/../.."
export PYTHONDONTWRITEBYTECODE=1
"${PYTHON:-python3}" eval/haggle/run.py > /dev/null
"${PYTHON:-python3}" eval/haggle/check.py
