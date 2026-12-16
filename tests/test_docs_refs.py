"""Every test and file the top-level docs point to exists in this repository."""
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ["README.md", "docs/verification.md", "docs/checklist.md", "CHANGELOG.md"]
TICK = re.compile(r"`([^`\n]+)`")
TEST_REF = re.compile(r"^(test_[a-z0-9_]+)(?:\.([A-Za-z_][A-Za-z0-9_]*))?(?:\.(test_[A-Za-z0-9_]+))?$")
PATH_REF = re.compile(r"^[A-Za-z0-9_.\-]+(/[A-Za-z0-9_.\-<>{},|*]*)+(:[A-Za-z_.]+)?$|^[A-Za-z0-9_\-]+\.(md|py|json|sh|js|css|html|txt)$")


def _tests():
    found = {}
    for f in (ROOT / "tests").glob("test_*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        classes = {}
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                classes[node.name] = {n.name for n in node.body if isinstance(n, ast.FunctionDef)}
        found[f.stem] = classes
    return found


def _refs():
    for name in DOCS:
        f = ROOT / name
        if not f.exists():
            continue
        for lineno, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            for m in TICK.finditer(line):
                yield name, lineno, m.group(1).strip()


class DocsRefs(unittest.TestCase):
    def test_named_tests_exist(self):
        tests, bad = _tests(), []
        for name, lineno, ref in _refs():
            m = TEST_REF.match(ref)
            if not m:
                continue
            mod, cls, meth = m.groups()
            methods = {t for c in tests.values() for ms in c.values() for t in ms}
            if mod not in tests:
                if not cls and mod in methods:
                    continue            # a bare test name
                bad.append(f"{name}:{lineno}: {ref} (no tests/{mod}.py)")
            elif cls and cls.startswith("test_") and not meth:
                if cls not in {t for ms in tests[mod].values() for t in ms}:
                    bad.append(f"{name}:{lineno}: {ref} (no test {cls})")
            elif cls and cls not in tests[mod]:
                bad.append(f"{name}:{lineno}: {ref} (no class {cls})")
            elif meth and meth not in tests[mod][cls]:
                bad.append(f"{name}:{lineno}: {ref} (no test {meth})")
        self.assertEqual(bad, [])

    def test_named_files_exist(self):
        bad = []
        for name, lineno, ref in _refs():
            if " " in ref or ref.startswith(("/", "~", "./.")) or "://" in ref or not PATH_REF.match(ref):
                continue
            if ref.startswith("decisionkit-handoff/"):
                continue                # the hand-off file format name
            if not _exists(ref):
                bad.append(f"{name}:{lineno}: {ref}")
        self.assertEqual(bad, [])


BASES = ["", "decisionkit", "site", "site/assets", "tests", "scripts", "eval", "docs", "evidence"]


def _exists(ref):
    path = ref.split(":")[0]
    if any(c in path for c in "<>{}|*"):
        path = path.split("<")[0].split("{")[0].split("|")[0].split("*")[0]
        path = path if path.endswith("/") else path.rsplit("/", 1)[0] + "/"
    if path.lstrip("./").startswith(("dk-data", "mac-run")) or path in ("", "/"):
        return True
    candidates = [path.rstrip("/")]
    head, dot, attr = path.rpartition(".")
    if dot and "/" not in attr and attr not in ("py", "md", "json", "sh", "js", "css", "html", "txt"):
        candidates.append(head + ".py")              # module/name.attribute
    for c in candidates:
        for base in BASES:
            if (ROOT / base / c).exists():
                return True
        if "/" not in c and (any(ROOT.rglob(c)) if not c.startswith(".") else False):
            return True                              # a bare file name next to a path named in the same row
        for ev in (ROOT / "evidence").glob("*"):
            if (ev / c).exists():
                return True
    return False

if __name__ == "__main__":
    unittest.main()
