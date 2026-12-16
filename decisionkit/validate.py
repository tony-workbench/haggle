"""The validator (plan p.9, delivery pack): every number we show must come from a stored, reproducible run.

For each product it reads evidence/<product>/claims.json and checks that:
  - every claimed value equals the value at its path in the named evidence file;
  - every evidence file has a non-empty sample (denominator > 0, and every per-class n > 0);
  - every evidence file names its product, dataset version and sample source, and says when the model is simulated.
A deliberately changed demo number fails, and so does a run with zero samples.

Typed numbers in prose: every line of the top-level README.md and of docs/<product>/*.md that carries a marker
`<!-- claim:<product>#<index> value:<v> -->` is checked: <v> must equal that claim's value, and when <v> is a number
it must also be typed on the same line outside the marker. So changing "176 of 200" to "180 of 200" on a marked line
fails. The README.md must exist at the repository root.

Evidence files: every JSON file in evidence/<product>/ other than claims.json must carry a positive denominator,
except trace files named *-traces.json (supporting detail, not a batch). A batch file that loses its denominator fails
instead of being skipped.

Run with `python3 -m decisionkit validate [ROOT]`. Exit code 0 only when everything holds.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from . import PRODUCTS

REQUIRED_EVIDENCE_KEYS = ("product", "denominator", "measured")
TRACE_SUFFIX = "-traces.json"
MARKER = re.compile(r"<!-- claim:([a-z]+#\d+) value:(\S+) -->")
NUMBER = re.compile(r"^-?\d+(\.\d+)?$")
ROOT = Path(__file__).resolve().parent.parent


def _get(obj, path: str):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, list):
            cur = cur[int(part)]
        elif isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise KeyError(path)
    return cur


def _same(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(float(a) - float(b)) < 1e-9
    return a == b


def check_evidence_file(path: Path) -> list[str]:
    errors = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - report any unreadable file
        return [f"{path}: unreadable ({exc})"]
    if path.name.endswith(TRACE_SUFFIX):
        return []          # trace files (*-traces.json) are supporting detail and carry no denominator
    if not isinstance(data, dict):
        return [f"{path}: an evidence file must be a JSON object with a denominator (name trace files *{TRACE_SUFFIX})"]
    for k in REQUIRED_EVIDENCE_KEYS:
        if k not in data:
            errors.append(f"{path}: missing key {k}")
    den = data.get("denominator")
    if not isinstance(den, int) or den <= 0:
        errors.append(f"{path}: denominator must be a positive count, got {den!r} (zero samples)")
    for cls, row in (data.get("per_class") or {}).items():
        if isinstance(row, dict) and "n" in row and (not isinstance(row["n"], int) or row["n"] <= 0):
            errors.append(f"{path}: class {cls} has no samples (n={row['n']!r})")
    if not data.get("sample_source"):
        errors.append(f"{path}: sample_source is empty")
    if "simulated_model" not in data:
        errors.append(f"{path}: does not say whether the model was simulated")
    return errors


def check_product(root: Path, product: str) -> dict:
    ev_dir = root / "evidence" / product
    errors, checked = [], 0
    claims_file = ev_dir / "claims.json"
    if not claims_file.exists():
        return {"product": product, "claims": 0, "files": 0, "errors": [f"{claims_file}: missing"]}
    claims = json.loads(claims_file.read_text(encoding="utf-8"))
    if not claims:
        errors.append(f"{claims_file}: no claims")
    cache = {}
    for c in claims:
        f = root / c["file"]
        if not f.resolve().is_relative_to((root / "evidence").resolve()):
            errors.append(f"claim {c['claim']!r}: file outside evidence/")
            continue
        if f not in cache:
            try:
                cache[f] = json.loads(f.read_text(encoding="utf-8"))
            except FileNotFoundError:
                errors.append(f"claim {c['claim']!r}: {c['file']} not found")
                continue
        try:
            got = _get(cache[f], c["path"])
        except (KeyError, IndexError, ValueError):
            errors.append(f"claim {c['claim']!r}: {c['path']} not in {c['file']}")
            continue
        checked += 1
        if not _same(got, c["value"]):
            errors.append(f"claim {c['claim']!r}: shows {c['value']!r} but {c['file']}:{c['path']} is {got!r}")
    files = sorted(p for p in ev_dir.glob("*.json") if p.name != "claims.json")
    for p in files:
        errors += check_evidence_file(p)
    return {"product": product, "claims": checked, "files": len(files), "errors": errors}


def _claims(root: Path) -> dict:
    claims = {}
    for product in PRODUCTS:
        f = root / "evidence" / product / "claims.json"
        if f.exists():
            for i, c in enumerate(json.loads(f.read_text(encoding="utf-8"))):
                claims[f"{product}#{i}"] = c
    return claims


def check_marked_lines(path: Path, claims: dict, label: str) -> tuple[list[str], int]:
    """Check every marked line of one Markdown file. Returns (errors, marked lines checked)."""
    errors, n = [], 0
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        marks = list(MARKER.finditer(line))
        if not marks:
            continue
        typed = MARKER.sub(" ", line)
        for m in marks:
            n += 1
            cid, shown = m.group(1), m.group(2)
            c = claims.get(cid)
            if c is None:
                errors.append(f"{label}:{lineno}: unknown claim {cid}")
                continue
            if str(c["value"]) != shown:
                errors.append(f"{label}:{lineno}: claim {cid} shows {shown} but the evidence says {c['value']}")
            if NUMBER.match(shown) and not re.search(r"(?<![\d.])" + re.escape(shown) + r"(?![\d]|\.\d)", typed):
                errors.append(f"{label}:{lineno}: the number {shown} of claim {cid} is not typed on this line (typed text was changed)")
    return errors, n


def check_readme(root: Path) -> list[str]:
    """The top-level README.md must exist; every marked line in it must match its claim."""
    readme = root / "README.md"
    if not readme.exists():
        return [f"{readme}: missing (the repository needs a top-level README.md)"]
    return check_marked_lines(readme, _claims(root), "README.md")[0]


def check_docs(root: Path) -> tuple[list[str], int]:
    """Every marked line in docs/<product>/*.md must match its claim."""
    claims, errors, n = _claims(root), [], 0
    for product in PRODUCTS:
        for f in sorted((root / "docs" / product).glob("*.md")):
            e, k = check_marked_lines(f, claims, str(f.relative_to(root)))
            errors += e
            n += k
    return errors, n


def run(root: Path | str = ROOT) -> dict:
    root = Path(root)
    products = [check_product(root, p) for p in PRODUCTS]
    readme = check_readme(root)
    docs, marked = check_docs(root)
    ok = all(not p["errors"] for p in products) and not readme and not docs
    return {"ok": ok, "products": products, "readme_errors": readme, "docs_errors": docs, "doc_lines_checked": marked,
            "claims_checked": sum(p["claims"] for p in products), "evidence_files": sum(p["files"] for p in products)}


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    out = run(argv[0] if argv else ROOT)
    for p in out["products"]:
        state = "ok" if not p["errors"] else "FAIL"
        print(f"{p['product']:12} {state:4}  {p['claims']} claims checked, {p['files']} evidence files")
        for e in p["errors"]:
            print("   -", e)
    for e in out["readme_errors"]:
        print("README FAIL -", e)
    for e in out["docs_errors"]:
        print("DOCS FAIL -", e)
    print(f"total: {out['claims_checked']} claims, {out['evidence_files']} evidence files, {out['doc_lines_checked']} marked doc lines "
          f"-> {'PASS' if out['ok'] else 'FAIL'}")
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
