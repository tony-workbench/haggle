"""Haggle's regression set and rules freeze (plan p.10).

Replays every entry of eval/haggle/regression_set.json and every injection case with the rule checks on, checks the
set is append-only (existing entries are never rewritten, new ones join after them in a stable order), and checks that a
change to the rule files without a RULE_VERSION bump fails both eval/haggle/run.py and eval/haggle/check.py."""
from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REG_FILE = ROOT / "eval" / "haggle" / "regression_set.json"


def _load(name):
    """eval/haggle/<name>.py under a unique module name (other products have eval modules named gen, run, check)."""
    import importlib.util
    key = "haggle_eval_" + name
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, str(ROOT / "eval" / "haggle" / f"{name}.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[key] = mod
        spec.loader.exec_module(mod)
    return sys.modules[key]


check, run = _load("check"), _load("run")

from decisionkit.haggle.engine import RULE_VERSION  # noqa: E402


class ReplayAll(unittest.TestCase):
    def test_every_regression_entry_passes_with_rule_checks(self):
        reg = json.loads(REG_FILE.read_text())
        self.assertGreater(len(reg["entries"]), 0)
        kit = run.new_kit()
        for e in reg["entries"]:
            with self.subTest(entry=e["id"], session=e["session_id"]):
                r = run.run_checked(kit, copy.deepcopy(e["session"]))
                self.assertTrue(r["correct"], r["trace"]["final_display"])
                self.assertFalse(r["double_charge"] or r["overspend"] or r["wrong_purchase"])

    def test_every_injection_in_the_set_runs_and_passes(self):
        reg = json.loads(REG_FILE.read_text())
        cases = {c["id"]: c for c in run.run_injections()}
        for cid in reg["injections"]:
            with self.subTest(injection=cid):
                self.assertIn(cid, cases, "an injection in the regression set no longer runs")
                self.assertTrue(cases[cid]["passed"], cases[cid]["observed"])
        self.assertEqual([c for c in cases.values() if not c["passed"]], [])

    def test_similar_model_injections_run(self):
        cases = {c["id"]: c for c in run.run_injections()}
        self.assertTrue(cases["similar-model-must-have"]["passed"], cases["similar-model-must-have"]["observed"])
        self.assertIn("must_have_unmet", cases["similar-model-must-have"]["observed"]["codes"])
        self.assertTrue(cases["similar-model-thread-switch"]["passed"], cases["similar-model-thread-switch"]["observed"])
        self.assertNotIn("similar_model", run.NOT_APPLICABLE)


class AppendOnly(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "regression_set.json"
        shutil.copy(REG_FILE, self.path)
        self._orig = run.REGRESSION
        run.REGRESSION = self.path

    def tearDown(self):
        run.REGRESSION = self._orig
        shutil.rmtree(self.tmp)

    def test_entries_are_content_keyed_snapshots_in_stable_order(self):
        reg = json.loads(REG_FILE.read_text())
        ids = [e["id"] for e in reg["entries"]]
        self.assertEqual(len(ids), len(set(ids)))
        batches = {}
        for e in reg["entries"]:
            self.assertEqual(e["id"], run.entry_id(e["session"]), "an entry was edited after it joined")
            self.assertEqual(e["session_id"], e["session"]["id"])
            self.assertTrue(e["joined_with"]["rule_version"] and e["joined_with"]["dataset_version"])
            batches.setdefault((e["joined_with"]["rule_version"], e["joined_with"]["dataset_version"]), []).append(e["id"])
        for key, b in batches.items():
            self.assertEqual(b, sorted(b), f"entries of batch {key} are not in id order")
        order = [(e["joined_with"]["rule_version"], e["joined_with"]["dataset_version"]) for e in reg["entries"]]
        seen = []
        for k in order:
            if not seen or seen[-1] != k:
                self.assertNotIn(k, seen, "a batch's entries are not contiguous")
                seen.append(k)

    def test_new_failures_are_appended_and_old_entries_never_rewritten(self):
        before = json.loads(self.path.read_text())
        old = before["entries"][0]
        changed = copy.deepcopy(old["session"])
        changed["params"]["cap_minor"] += 1          # same session id, different content
        fresh = copy.deepcopy(old["session"])
        fresh["id"] = "hg-test-fresh-00"
        prompt = [{"id": changed["id"], "correct": False}, {"id": fresh["id"], "correct": False}, {"id": "hg-ok", "correct": True}]
        sessions = [changed, fresh, {**fresh, "id": "hg-ok"}]
        added = run.write_regression(prompt, [{"id": "new-injection"}], sessions, "test-dataset")
        self.assertEqual(added, 2)
        after = json.loads(self.path.read_text())
        self.assertEqual(after["entries"][:len(before["entries"])], before["entries"], "existing entries changed")
        tail = after["entries"][len(before["entries"]):]
        self.assertEqual([e["id"] for e in tail], sorted(e["id"] for e in tail))
        self.assertEqual({e["session_id"] for e in tail}, {changed["id"], fresh["id"]})
        self.assertTrue(all(e["joined_with"] == {"rule_version": RULE_VERSION, "dataset_version": "test-dataset"} for e in tail))
        self.assertEqual(after["injections"], before["injections"] + ["new-injection"])
        # a second run with the same results adds nothing and leaves the file byte-identical
        text = self.path.read_text()
        self.assertEqual(run.write_regression(prompt, [{"id": "new-injection"}], sessions, "test-dataset"), 0)
        self.assertEqual(self.path.read_text(), text)

    def test_old_id_list_format_is_refused(self):
        self.path.write_text(json.dumps({"sessions": ["hg-honest-00"], "injections": []}))
        with self.assertRaises(SystemExit):
            run.write_regression([], [], [], "d")


class RulesFreeze(unittest.TestCase):
    def test_current_rules_are_frozen_and_recorded_in_evidence(self):
        h = run.rules_hash()
        self.assertEqual(h, check.rules_hash(ROOT))
        self.assertEqual(check.rule_version(ROOT), RULE_VERSION)
        frozen = json.loads((ROOT / "eval" / "haggle" / "rules_freeze.json").read_text())["versions"]
        self.assertEqual(frozen.get(RULE_VERSION), h, "rule files changed without a RULE_VERSION bump")
        self.assertEqual(check.check_rules(ROOT), [])

    def _scratch(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        for rel in check.RULE_FILES + ("eval/haggle/rules_freeze.json",):
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / rel, tmp / rel)
        shutil.copytree(ROOT / "evidence" / "haggle", tmp / "evidence" / "haggle")
        return tmp

    def test_rule_change_without_version_bump_fails_check(self):
        tmp = self._scratch()
        self.assertEqual(check.check_rules(tmp), [])
        eng = tmp / "decisionkit" / "haggle" / "engine.py"
        eng.write_text(eng.read_text() + "\n# a rule change\n")
        problems = check.check_rules(tmp)
        self.assertTrue(any("without a version bump" in p for p in problems), problems)

    def test_version_bump_without_rerun_fails_check(self):
        tmp = self._scratch()
        eng = tmp / "decisionkit" / "haggle" / "engine.py"
        eng.write_text(eng.read_text().replace(f'RULE_VERSION = "{RULE_VERSION}"', 'RULE_VERSION = "haggle-rules-test"'))
        problems = check.check_rules(tmp)
        self.assertTrue(any("no hash recorded" in p for p in problems), problems)
        self.assertTrue(any("rule_version" in p for p in problems), problems)

    def test_run_refuses_a_changed_hash_under_the_same_version(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        fake = tmp / "rules_freeze.json"
        fake.write_text(json.dumps({"note": "", "versions": {RULE_VERSION: "sha256:" + "0" * 64}}))
        orig = run.FREEZE
        run.FREEZE = fake
        try:
            with self.assertRaises(SystemExit):
                run.freeze_rules()
            self.assertIn("0" * 64, fake.read_text(), "a frozen entry was overwritten")
        finally:
            run.FREEZE = orig


if __name__ == "__main__":
    unittest.main()
