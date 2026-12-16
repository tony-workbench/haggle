"""Haggle's web page (site/haggle/haggle.js) against what the API actually returns.

The correction diff the API sends is {field, before, after}; the page must show those keys (it used to read path/old/new
and showed "undefined"). The page must also open a saved result from ?result=<id>, take text handed over from the home
page (?from=home), read decimal-comma amounts, and offer the trial and delivery steps the API and CLI support."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JS = (ROOT / "site" / "haggle" / "haggle.js").read_text()


def _load(name):
    import importlib.util
    key = "haggle_eval_" + name
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, str(ROOT / "eval" / "haggle" / f"{name}.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[key] = mod
        spec.loader.exec_module(mod)
    return sys.modules[key]


class CorrectionDiff(unittest.TestCase):
    def test_api_diff_keys_are_the_ones_the_page_reads(self):
        from decisionkit.haggle import samples
        run = _load("run")
        run.pin_clock(run.T0)
        try:
            kit = run.new_kit()
            tok = kit.anonymous()["token"]
            r = run.call(kit, tok, "/quotes/evaluate", "evaluate_quote", samples.evaluate_payload(1))
            key = r["data"]["lines"][0]["key"]
            out = kit.correct(tok, r["result_id"], {f"quote.corrections.{key}": "$20.00"})
        finally:
            run.pin_clock(None)
        self.assertTrue(out["changes"])
        for ch in out["changes"]:
            self.assertEqual(set(ch), {"field", "before", "after"})
        self.assertIn("ch.field", JS)
        self.assertIn("ch.before", JS)
        self.assertIn("ch.after", JS)
        for stale in ("ch.path", "ch.old", "ch.new"):
            self.assertNotIn(stale, JS)


class PageFlows(unittest.TestCase):
    def test_result_and_home_handoff_are_handled_on_load(self):
        self.assertIn('params.get("result")', JS)
        self.assertIn('params.get("from") === "home"', JS)
        self.assertIn("renderOther", JS, "a non-evaluation result opened by ?result= must not break the page")

    def test_trial_and_delivery_steps_are_offered(self):
        for path, purpose in (("/haggle/verify", "verify_acceptance"), ("/haggle/delivery", "record_delivery"), ("/haggle/overview", "view_purchases")):
            self.assertIn(f'"{path}"', JS)
            self.assertIn(f'"{purpose}"', JS)
        for event in ("delivered", "trial_passed", "trial_failed", "undelivered", "refund_received"):
            self.assertIn(f'"{event}"', JS)
        self.assertIn("user_confirmed", JS)
        self.assertIn("stopped_by_buyer", JS)

    def test_definition_lists_are_flattened(self):
        # DK.el flattens its children one level only, so a map that returns [dt, dd] pairs must be .flat()-ed,
        # or the page prints "[object HTMLElement],..." instead of the deal terms and order details
        import re
        maps = re.findall(r'el\("dl", \{ class: "kv" \},.*?\]\)(\.flat\(\))?\)', JS, re.S)
        self.assertTrue(maps)
        self.assertTrue(all(m == ".flat()" for m in maps), maps)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_cents_reads_both_separator_conventions(self):
        i, j = JS.index("  function cents"), JS.index("  const budgetKey")
        cases = {"$30.00": 3000, "30": 3000, "45,00 EUR": 4500, "1.234,50": 123450, "1,234.50": 123450, "1,234": 123400,
                 "$6": 600, "abc": None, "1.2.3,4": None, "12,34.5": None}
        prog = ("const cents = new Function(" + json.dumps(JS[i:j] + "; return cents;") + ")();"
                "process.stdout.write(JSON.stringify(" + json.dumps(list(cases)) + ".map(cents)));")
        res = subprocess.run(["node", "-e", prog], capture_output=True, text=True, timeout=30, env={**os.environ, "NODE_OPTIONS": ""})
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(dict(zip(cases, json.loads(res.stdout))), cases)


if __name__ == "__main__":
    unittest.main()
