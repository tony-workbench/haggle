"""Validate Haggle's published numbers (plan p.12).

Fails (exit 1) when:
  - a claim in evidence/haggle/claims.json does not match the value at its path in its evidence file,
  - an evidence file has denominator 0 (a zero-sample run),
  - a measurable target in an evidence file is not met (met == false),
  - an evidence file lacks a required field,
  - the rule files (decisionkit/haggle/engine.py, transactions.py) changed without a RULE_VERSION bump: their hash must equal
    the one eval/haggle/rules_freeze.json recorded for the current RULE_VERSION, and every evidence file must carry that
    version and hash (rules-freeze check; skipped when --root has no rule files, as in the validator's own tests).

Usage: python3 eval/haggle/check.py [--root DIR] [--claims FILE]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

REQUIRED = ("product", "batch", "generated_by", "rule_version", "dataset_version", "sample_source", "simulated_model",
            "denominator", "undecidable", "per_class", "targets", "measured", "met", "failures", "notes")


RULE_FILES = ("decisionkit/haggle/engine.py", "decisionkit/haggle/transactions.py")  # keep in step with run.py RULE_FILES


def rules_hash(root: Path) -> str:
    """Same hash as eval/haggle/run.py rules_hash (tests/test_haggle_regression.py checks they agree)."""
    h = hashlib.sha256()
    for rel in RULE_FILES:
        h.update(rel.encode() + b"\0" + (root / rel).read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return "sha256:" + h.hexdigest()


def rule_version(root: Path) -> str:
    m = re.search(r'^RULE_VERSION\s*=\s*"([^"]+)"', (root / RULE_FILES[0]).read_text(), re.M)
    if not m:
        raise ValueError("RULE_VERSION not found in decisionkit/haggle/engine.py")
    return m.group(1)


def check_rules(root: Path) -> list:
    """Rules-freeze check: a rule change without a RULE_VERSION bump fails."""
    if not all((root / rel).exists() for rel in RULE_FILES):
        return []
    problems = []
    version, current = rule_version(root), rules_hash(root)
    freeze = root / "eval" / "haggle" / "rules_freeze.json"
    frozen = json.loads(freeze.read_text())["versions"] if freeze.exists() else {}
    if version not in frozen:
        problems.append(f"eval/haggle/rules_freeze.json: no hash recorded for {version}; run eval/haggle/run.py")
    elif frozen[version] != current:
        problems.append(f"rules changed without a version bump: {version} was frozen as {frozen[version]}, the rule files now hash to "
                        f"{current}; bump RULE_VERSION in decisionkit/haggle/engine.py")
    for p in sorted((root / "evidence" / "haggle").glob("*.json")):
        if p.name == "claims.json":
            continue
        ev = json.loads(p.read_text())
        rel = str(p.relative_to(root))
        if ev.get("rule_version") != version:
            problems.append(f"{rel}: rule_version {ev.get('rule_version')!r} is not the current {version!r}; rerun eval/haggle/run.py")
        if ev.get("rules_hash") != current:
            problems.append(f"{rel}: rules_hash {ev.get('rules_hash')!r} does not match the current rule files; rerun eval/haggle/run.py")
    return problems


def dig(obj, path: str):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise KeyError(path)
        cur = cur[part]
    return cur


def check(root: Path, claims_file: Path) -> list:
    problems = []
    seen = {}

    def load(rel: str):
        if rel not in seen:
            p = root / rel
            if not p.exists():
                problems.append(f"{rel}: evidence file missing")
                seen[rel] = None
            else:
                seen[rel] = json.loads(p.read_text())
        return seen[rel]

    if not claims_file.exists():
        return [f"{claims_file}: claims file missing"]
    claims = json.loads(claims_file.read_text())
    if not claims:
        problems.append("claims file is empty")
    for c in claims:
        ev = load(c["file"])
        if ev is None:
            continue
        try:
            actual = dig(ev, c["path"])
        except KeyError:
            problems.append(f"{c['file']}: path {c['path']} not found (claim: {c['claim']})")
            continue
        if actual != c["value"]:
            problems.append(f"{c['file']}: {c['path']} is {actual!r} but the claim says {c['value']!r} ({c['claim']})")
    for p in sorted((root / "evidence" / "haggle").glob("*.json")):
        if p.name == "claims.json":
            continue
        rel = str(p.relative_to(root))
        ev = load(rel)
        if ev is None:
            continue
        for k in REQUIRED:
            if k not in ev:
                problems.append(f"{rel}: field {k} missing")
        if not ev.get("denominator"):
            problems.append(f"{rel}: denominator is 0 (zero-sample run); no number from it may be published")
        for metric, ok in (ev.get("met") or {}).items():
            if ok is False:
                problems.append(f"{rel}: target {metric} not met ({ev['targets'].get(metric, '')})")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent.parent))
    ap.add_argument("--claims", default=None)
    a = ap.parse_args(argv)
    root = Path(a.root)
    claims = Path(a.claims) if a.claims else root / "evidence" / "haggle" / "claims.json"
    problems = check(root, claims) + check_rules(root)
    for p in problems:
        print("FAIL", p)
    if not problems:
        print("ok: every published Haggle number matches its evidence file; denominators are non-zero; measurable targets met; rule files match their frozen version")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
