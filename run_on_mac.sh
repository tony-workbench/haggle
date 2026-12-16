#!/bin/bash
# Run on the owner's Mac only after the owner says yes. Needs: Python 3.9+ (/usr/bin/python3 is fine),
# Google Chrome and git. Uses no network and no account; writes only to .mac-run/ (not committed)
# and to temp folders it removes. Prints one line per check; exit 0 only if everything passed.
#   1. preflight: Python version, Chrome, git checkout with one commit and no local changes,
#      free disk, free loopback port
#   2. ./verify.sh with the Mac's own Python (tests, each evaluation, claim check, demo, drills,
#      English only)
#   3. scripts/screens.py: real Chrome, every page at 1440 x 900, checked as it says
set -uo pipefail
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
CHROME="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
OUT=".mac-run"
rm -rf "$OUT"   # nothing from an earlier run can count
mkdir -p "$OUT"
LOG="$OUT/run.log"
: > "$LOG"
say() { echo "$*" | tee -a "$LOG"; }
fail=0

NAME=$("$PY" -c "from decisionkit import TITLE; print(TITLE)" 2>/dev/null || echo "decisionkit")
say "== $NAME Mac run $(date -u +%Y-%m-%dT%H:%M:%SZ) on $(uname -s) $(uname -r)"
say "== 1/3 preflight"
if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>>"$LOG"; then
  say "FAIL python: need Python 3.9 or newer ($("$PY" --version 2>&1))"; exit 2
fi
say "PASS python: $("$PY" --version 2>&1)"
if command -v git >/dev/null 2>&1 && git rev-parse --git-dir >/dev/null 2>&1; then
  commits=$(git rev-list --count HEAD 2>/dev/null || echo 0)
  if [ "$commits" = "1" ]; then say "PASS one commit: $(git rev-parse HEAD)"; else say "FAIL one commit: found $commits commits"; fail=1; fi
  if [ -z "$(git status --porcelain --untracked-files=no)" ]; then say "PASS no local changes"; else say "FAIL local changes:"; git status --short --untracked-files=no | tee -a "$LOG"; fail=1; fi
else
  say "FAIL git: this folder is not a git checkout"; fail=1
fi
if [ ! -x "$CHROME" ]; then say "FAIL chrome: not found at $CHROME (set CHROME=...)"; exit 2; fi
say "PASS chrome: $("$CHROME" --version 2>/dev/null | head -n 1)"
free_kb=$(df -Pk . | awk 'NR==2 {print $4}')
if [ "${free_kb:-0}" -lt 1048576 ]; then say "FAIL disk: less than 1 GiB free here"; exit 2; fi
say "PASS disk: $((free_kb / 1048576)) GiB free"
if "$PY" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); s.close()' 2>>"$LOG"; then
  say "PASS loopback port"
else
  say "FAIL loopback port"; exit 2
fi

say "== 2/3 verify.sh"
if PYTHON="$PY" ./verify.sh >>"$LOG" 2>&1; then say "PASS verify.sh"; else say "FAIL verify.sh (see $LOG)"; fail=1; fi
sed -n '/^== Summary/,$p' "$LOG" | tail -n 8

say "== 3/3 real browser, every page at 1440 x 900"
PYTHONDONTWRITEBYTECODE=1 "$PY" scripts/screens.py --chrome "$CHROME" --out "$OUT/screens" 2>&1 | tee -a "$LOG" | grep -E '^(window|PASS|FAIL|STOPPED|[0-9]+ pages)'
code=${PIPESTATUS[0]}
if [ "$code" -eq 0 ]; then say "PASS screens: pictures in $OUT/screens, details in $OUT/screens/report.json"
else say "FAIL screens (exit $code, see $OUT/screens/report.json)"; fail=1; fi
say "== done: $([ $fail -eq 0 ] && echo 'all passed' || echo 'something failed')"
exit $fail
