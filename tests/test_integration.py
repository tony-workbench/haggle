"""Linked cases, the three drills and the validator (plan p.8, p.9)."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from decisionkit import PRODUCTS, cases, drills, installed, validate

ROOT = Path(__file__).resolve().parent.parent


class LinkedCases(unittest.TestCase):
    def test_case_a_five_handoffs(self):
        out = cases.case_a()
        steps = {s["step"]: s for s in out["steps"]}
        want = [st for st, p in (("01", "haggle"), ("02", "fineprint"), ("03", "policybook"), ("04", "returnby"), ("05", "recallcheck"))
                if installed(p) or (st == "02" and installed("haggle"))]
        self.assertEqual(sorted(steps), want)
        for s in steps.values():
            self.assertEqual(s["user_can"], ["pause", "add evidence", "leave"])
            self.assertTrue(s["user_decision"])
            if "handoff" in s:
                self.assertTrue(s["handoff"]["user_accepted"])
                self.assertEqual(set(s["handoff"]["fields_passed"]), set(s["handoff"]["fields_proposed"]))
        for f in out["handoff_files_written"]:          # each written file is the one the next tool's repository reads
            self.assertIs(f["matches_committed_file"], True, f)
        if installed("haggle"):
            self.assertIn("$33.00", steps["01"]["app_result"])
            self.assertIn("$29.00", steps["01"]["app_result"])
            self.assertEqual(steps["02"]["handoff"]["to_product"], "policybook")
        if installed("fineprint"):
            self.assertIn("removes it: True", steps["02"]["app_result"])
            self.assertEqual(set(steps["02"]["fields_received"]), {"seller_id", "item_title", "quote_version", "contract_ref"}
                             & set(steps["02"]["fields_received"]))
            self.assertTrue(steps["02"]["fields_received"])
        if installed("policybook"):
            self.assertEqual(steps["03"]["third_party_status"], "to_confirm")
            self.assertIn("return_window.start_event", steps["03"]["still_missing"])
        if installed("returnby"):
            self.assertEqual(steps["04"]["deadline"]["final_action"], "request")
            self.assertEqual(steps["04"]["deadline"]["last_date"], "2026-12-19")   # delivered Dec 4, 15 days from Dec 5
            self.assertTrue(steps["04"]["reminder_on"])
            self.assertTrue(steps["04"]["handoff_used"])                          # the accepted Policy Book fields were used
        if installed("recallcheck"):
            self.assertEqual(steps["05"]["final_status"], "matches")
            self.assertEqual(steps["05"]["steps"][1]["status"], "possible")        # lot unreadable before the retake
            self.assertTrue(steps["05"]["official_information"]["fictional_notice"])
            self.assertEqual(steps["05"]["fields_received"]["model"], "CM-4410")
        senders = {"02": "haggle", "03": "haggle", "04": "policybook", "05": "returnby"}
        read = [st for st, frm in senders.items() if st in steps and steps[st]["product"] != "haggle" and not installed(frm)]
        self.assertEqual(len(out["handoff_files_read"]), len(read))            # a missing sender's file was imported

    def test_case_b_contract_on_its_own(self):
        out = cases.case_b()
        if not installed("fineprint"):
            self.assertFalse(out["applies"])
            return
        self.assertIn("written notice", out["cancellation_quote"])
        self.assertEqual(out["reminder_status"], "scheduled")
        self.assertTrue(out["calendar_file"])
        self.assertTrue(out["contract_version_kept"].endswith("@v1"))
        self.assertEqual(out["notice_proofs"], 1)

    def test_interruption(self):
        out = cases.interruption()
        if not (installed("returnby") or installed("recallcheck")):
            self.assertFalse(out["applies"])
            return
        if installed("returnby"):
            self.assertEqual(out["during_outage"]["status"], "incomplete")
            self.assertTrue(out["during_outage"]["saved"])
            self.assertEqual(out["reminders_for_order"], 1)
            self.assertEqual(out["return_reminders_before_recall_done"], out["return_reminders_after_recall_done"])
        if installed("recallcheck"):
            self.assertEqual(out["recall_todo_after_return_finished"], "today")
            self.assertEqual(out["recall_todo_after_done"], "handled")
        if installed("returnby") and installed("recallcheck"):
            self.assertTrue(out["independent"])
        else:
            self.assertIsNone(out["independent"])
            self.assertIn("own repository", out["independence_note"])

    def test_demo_exit_code_follows_the_checks(self):
        self.assertTrue(cases.ok(cases.run_all()))


class Drills(unittest.TestCase):
    def test_stale_source(self):
        out = drills.drill_stale_source()
        relies = [p for p in ("returnby", "policybook", "recallcheck") if installed(p)]
        self.assertEqual(out["applies"], bool(relies))
        self.assertTrue(out["passed"], out)
        if not relies:
            self.assertIn("no outside data source", out["why"])
            return
        self.assertTrue(out["history_kept"])
        for p in relies:                              # every installed tool that relies on an outside source froze
            self.assertTrue(any(a["product"] == p for a in out["affected"]), (p, out))
        if installed("returnby"):
            self.assertTrue(out["return_order_frozen"])
        if installed("recallcheck"):
            self.assertTrue(out["recall_result_frozen"])

    def test_concurrent_approval(self):
        out = drills.drill_concurrent()
        if not installed("haggle"):
            self.assertEqual((out["applies"], out["passed"]), (False, True))
            return
        self.assertEqual((out["charged"], out["refused"]), (1, 1))
        self.assertLessEqual(out["ledger_total_minor"], out["cap_minor"])

    def test_run_all_counts_only_drills_that_apply(self):
        out = drills.run_all()
        self.assertTrue(out["all_passed"], out)
        self.assertEqual(out["user_exit"]["applies"], True)
        want = sorted(([] if any(installed(p) for p in ("returnby", "policybook", "recallcheck")) else ["stale_source"])
                      + ([] if installed("haggle") else ["concurrent_approval"]))
        self.assertEqual(out["not_applicable"], want)

    def test_user_exit(self):
        out = drills.drill_user_exit()
        self.assertTrue(out["passed"], out)
        if {"fineprint", "returnby", "recallcheck"} & set(PRODUCTS):   # the tools that keep uploaded originals
            self.assertGreater(out["before"]["originals"], 0)
        else:   # Haggle and Store Policy Book keep the parsed text in the result, which the exit deletes
            self.assertEqual(out["before"]["originals"], 0)
            self.assertGreater(out["before"]["results"], 0)


class Validator(unittest.TestCase):
    def copy(self):
        d = Path(tempfile.mkdtemp(prefix="dk-val-"))
        shutil.copytree(ROOT / "evidence", d / "evidence")
        if (ROOT / "docs").exists():
            shutil.copytree(ROOT / "docs", d / "docs")
        if (ROOT / "README.md").exists():
            shutil.copy(ROOT / "README.md", d / "README.md")
        else:  # the top-level README is written by the lead; a placeholder keeps these tests about one thing each
            (d / "README.md").write_text("# Consumer Decision Toolkit\n")
        return d

    def test_repository_passes(self):
        out = validate.run(self.copy())
        self.assertTrue(out["ok"], json.dumps(out, indent=1)[:2000])
        self.assertGreater(out["claims_checked"], 100 if len(PRODUCTS) > 1 else 15)

    def _measured_claim(self, d):
        """First claim of an installed tool whose value is a measured number in an evidence file."""
        for product in PRODUCTS:
            claims = json.loads((d / "evidence" / product / "claims.json").read_text())
            claims = claims.get("claims", claims) if isinstance(claims, dict) else claims
            for c in claims:
                v = c.get("value")
                if c.get("path", "").startswith("measured.") and isinstance(v, int) and not isinstance(v, bool):
                    return product, c
        self.skipTest("no measured integer claim")

    def test_changed_demo_number_fails(self):
        d = self.copy()
        product, c = self._measured_claim(d)
        f = d / c["file"]
        data = json.loads(f.read_text())
        field = c["path"].split(".", 1)[1]
        data["measured"][field] = c["value"] + 1
        f.write_text(json.dumps(data))
        out = validate.run(d)
        self.assertFalse(out["ok"])
        self.assertTrue(any(field in e for p in out["products"] for e in p["errors"]))

    def test_zero_samples_fail(self):
        d = self.copy()
        f = next(f for p in PRODUCTS for f in sorted((d / "evidence" / p).glob("*.json"))
                 if isinstance(json.loads(f.read_text()), dict) and "denominator" in json.loads(f.read_text()))
        data = json.loads(f.read_text())
        data["denominator"] = 0
        f.write_text(json.dumps(data))
        self.assertFalse(validate.run(d)["ok"])

    def test_readme_number_typed_by_hand_fails(self):
        d = self.copy()
        r = d / "README.md"
        text = r.read_text() if r.exists() else ""
        product, i, v = self._first_claim(d)
        r.write_text(text + f"\n| x | {v + 1} <!-- claim:{product}#{i} value:{v + 1} --> |\n")
        out = validate.run(d)
        self.assertFalse(out["ok"])
        self.assertTrue(out["readme_errors"])

    def test_missing_readme_fails(self):
        d = self.copy()
        (d / "README.md").unlink()
        out = validate.run(d)
        self.assertFalse(out["ok"])
        self.assertTrue(any("missing" in e for e in out["readme_errors"]))

    def _first_claim(self, d):
        for product in PRODUCTS:
            f = d / "evidence" / product / "claims.json"
            if not f.exists():
                continue
            claims = json.loads(f.read_text())
            claims = claims.get("claims", claims) if isinstance(claims, dict) else claims
            for i, c in enumerate(claims):
                v = c.get("value")
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    return product, i, v
        self.skipTest("no numeric claim")

    def test_docs_marker_with_changed_number_fails(self):
        d = self.copy()
        product, i, v = self._first_claim(d)
        doc = d / "docs" / product / "zz-marker-test.md"
        doc.parent.mkdir(parents=True, exist_ok=True)
        doc.write_text(f"Measured: {v} <!-- claim:{product}#{i} value:{v} -->\n")
        good = validate.run(d)
        self.assertEqual(good["docs_errors"], [], good["docs_errors"])
        self.assertGreaterEqual(good["doc_lines_checked"], 1)
        wrong = v + 1
        doc.write_text(f"Measured: {wrong} <!-- claim:{product}#{i} value:{wrong} -->\n")
        bad = validate.run(d)
        self.assertFalse(bad["ok"])
        self.assertTrue(bad["docs_errors"])
        doc.write_text(f"Measured: {wrong} <!-- claim:{product}#{i} value:{v} -->\n")
        self.assertTrue(validate.run(d)["docs_errors"], "the typed number must match the marker")

    def test_batch_file_without_denominator_fails_but_traces_pass(self):
        d = self.copy()
        p0 = PRODUCTS[0]
        before = validate.run(d)
        before_errors = sum(len(p["errors"]) for p in before["products"])
        (d / f"evidence/{p0}/zz-batch.json").write_text(json.dumps({"measured": {"x": 1}, "sample_source": "s", "simulated_model": True}))
        out = validate.run(d)
        mine = next(p for p in out["products"] if p["product"] == p0)
        self.assertTrue(any("zz-batch.json" in e and "denominator" in e for e in mine["errors"]))
        (d / f"evidence/{p0}/zz-batch.json").unlink()
        (d / f"evidence/{p0}/zz-traces.json").write_text(json.dumps([{"step": 1}]))
        after = validate.run(d)
        self.assertEqual(sum(len(p["errors"]) for p in after["products"]), before_errors)


if __name__ == "__main__":
    unittest.main()
