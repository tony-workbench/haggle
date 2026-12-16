#!/usr/bin/env bash
# One command, no account, no network: run every check on a fresh temp copy of this folder.
# Every step runs even if an earlier one fails; the summary lists each step, and any failure
# exits non-zero. Usage: ./verify.sh   (about 30 seconds)
set -uo pipefail
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
WORK="$(mktemp -d -t decisionkit-verify.XXXXXX)"
trap '"$PY" -c "import shutil, sys; shutil.rmtree(sys.argv[1], ignore_errors=True)" "$WORK" || true' EXIT
# fresh copy: no git data, no local data, no compiled files
"$PY" - "$PWD" "$WORK/repo" <<'PYEOF'
import shutil, sys
shutil.copytree(sys.argv[1], sys.argv[2], ignore=shutil.ignore_patterns(".git", ".dk-data", "__pycache__", "*.pyc", ".cache", "*.local.json"))
PYEOF
cd "$WORK/repo"
export PYTHONPATH="$PWD" PYTHONDONTWRITEBYTECODE=1
echo "== Python: $("$PY" --version 2>&1)"
SUMMARY=()
FAILED=0
step() {  # step "name" command...
  local name="$1"; shift
  echo "== $name"
  if DK_HOME="$(mktemp -d "$WORK/home.XXXXXX")" "$@"; then SUMMARY+=("PASS  $name"); else SUMMARY+=("FAIL  $name"); FAILED=$((FAILED + 1)); fi
}
evals() {  # each tool's evaluation, then the evidence must match what is committed, byte for byte
  local p ok=0
  for p in $("$PY" -c "from decisionkit import PRODUCTS; print(' '.join(PRODUCTS))"); do
    sh "eval/$p/check.sh" > "$WORK/eval-$p.log" 2>&1 || { echo "eval $p failed, see log below"; tail -20 "$WORK/eval-$p.log"; ok=1; }
  done
  "$PY" - "$OLDPWD" "$PWD" <<'PYEOF' || ok=1
import filecmp, sys
from pathlib import Path
old, new = Path(sys.argv[1]), Path(sys.argv[2])
files = sorted({p.relative_to(r) for r in (old, new) for p in [*(r / "evidence").rglob("*.json"), *(r / "docs").glob("*/test-report.md")]})
bad = [str(f) for f in files if not (old / f).is_file() or not (new / f).is_file() or not filecmp.cmp(old / f, new / f, shallow=False)]
print(f"{len(files)} evidence files and generated test reports identical to the committed ones" if not bad else "differs: " + ", ".join(bad))
sys.exit(1 if bad else 0)
PYEOF
  return $ok
}
english() {  # every page, script, doc and code file is English only
  "$PY" - <<'PYEOF'
import re, sys
from pathlib import Path
cjk = re.compile("[" + "".join(f"{chr(a)}-{chr(b)}" for a, b in ((0x3000, 0x30FF), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xAC00, 0xD7AF), (0xFF00, 0xFFEF))) + "]")
hits = []
for p in Path(".").rglob("*"):
    if p.is_file() and p.suffix in {".py", ".md", ".html", ".css", ".js", ".json", ".sh", ".txt"}:
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if cjk.search(line):
                hits.append(f"{p}:{i}")
print("no CJK characters" if not hits else "CJK characters at: " + ", ".join(hits[:20]))
sys.exit(1 if hits else 0)
PYEOF
}
step "1/6 Unit and integration tests" "$PY" -m unittest discover -s tests
step "2/6 Evaluations rerun; evidence and test reports identical to the committed files" evals
step "3/6 Every claimed number checked against its evidence (README and docs too)" "$PY" -m decisionkit validate
step "4/6 Linked cases: this purchase through the installed tools, hand-off files identical to the committed ones" "$PY" -m decisionkit demo
step "5/6 Launch drills that apply: stale source, concurrent approval, user exit" "$PY" -m decisionkit drills
step "6/6 English only in code, pages and docs" english
cd "$OLDPWD" 2>/dev/null || true
echo "== Summary"
printf '%s\n' "${SUMMARY[@]}"
if [ "$FAILED" -eq 0 ]; then echo "== All checks passed."; else echo "== $FAILED step(s) failed."; exit 1; fi
