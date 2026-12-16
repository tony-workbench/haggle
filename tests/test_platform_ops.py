"""Platform operations: store-name routing (P2.3), auto dossiers on accept and accepted_fields (P2.5, P2.6), the
source.restored event (P8.3), notification costs and metrics (P9.7, P11.4, P11.5), samples-only mode and jobs (P12.1),
optional integrations (P13.1), the offline agent adapter (P13.3), restore with tombstones, and the case 04 -> 05 fields."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import sample_call
from decisionkit import PEERS, installed
from decisionkit import __main__ as cli
from decisionkit import agentverse, cases, router, server
from decisionkit.core import controls, dossier, integrations, ledger, outbox, reminders
from decisionkit.core.dossier import HandoffError
from decisionkit.core.ids import pin_clock
from decisionkit.core.kit import Toolkit
from decisionkit.core.lifecycle import RestoreRefused


def kit(home=None):
    return Toolkit(home or tempfile.mkdtemp(prefix="dk-ops-")).register_all()


def signed(k, handle):
    return k.sign_in(k.anonymous()["token"], handle)["token"]


def run_cli(home, *argv):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, {"DK_HOME": home}), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class StoreNames(unittest.TestCase):
    def test_store_name_alone_routes_to_policy_book(self):
        for name, mid in (("Loop Market", "loop-market"), ("Harbor and Pine", "harbor-and-pine"), ("harbor & pine", "harbor-and-pine")):
            r = router.classify(name)
            self.assertEqual(r["product_id"], "policybook", name)
            self.assertIn(mid, r["merchants"])
            if installed("policybook"):
                self.assertEqual(r["page"], "/policybook/?merchant=" + mid)
            else:
                self.assertEqual(r["repository"], PEERS["policybook"]["url"])

    def test_names_come_from_the_catalog_files(self):
        names = router.merchant_names()
        # with Store Policy Book its catalog adds every target; without it, only the shared demo policies are there
        self.assertGreater(len(names), 10 if installed("policybook") else 2)
        self.assertIn("loop market", names)

    def test_order_mail_naming_a_store_still_routes_to_return_by(self):
        self.assertEqual(router.classify("Order #123 from Loop Market delivered")["product_id"], "returnby")


@sample_call.needs("policybook", "returnby")
class DossierOnAccept(unittest.TestCase):
    def setUp(self):
        self.kit = kit()
        self.tok = signed(self.kit, "linker")
        self.ws = self.kit.session(self.tok)["workspace_id"]
        self.res = self.kit.call(self.tok, "GET", "/policies", {"merchant": "loop-market", "seller": "third_party", "date": "2026-12-01"},
                                 purpose="look_up_policy")

    def propose(self):
        return self.kit.propose_link(self.tok, self.res["result_id"], "returnby",
                                     {"merchant_id": "loop-market", "policy_version": "2026-09-01", "channel": "online"})

    def test_accept_without_dossier_creates_one_and_attaches_both_results(self):
        prop = self.propose()
        with self.assertRaises(PermissionError):           # not accepted yet: nothing passes
            dossier.accepted_fields(self.kit.db, self.ws, prop["handoff_id"], "returnby")
        dec = self.kit.decide_link(self.tok, prop["handoff_id"], True)
        self.assertTrue(dec["dossier_created"])
        did = dec["dossier_id"]
        view = self.kit.dossier(self.tok, did)
        self.assertIn("Loop Market", view["dossier"]["title"])
        self.assertEqual([i["result_id"] for i in view["items"]], [self.res["result_id"]])
        fields = dossier.accepted_fields(self.kit.db, self.ws, prop["handoff_id"], "returnby")
        self.assertEqual(fields["merchant_id"], "loop-market")
        got = self.kit.call(self.tok, "POST", "/returns/resolve", {"sample": "can-i-return", "handoff_id": prop["handoff_id"]},
                            purpose="resolve_returns")
        items = {i["result_id"]: i for i in self.kit.dossier(self.tok, did)["items"]}
        self.assertEqual(set(items), {self.res["result_id"], got["result_id"]})
        self.assertEqual(items[got["result_id"]]["product"], "returnby")

    def test_accepted_fields_refuses_other_product_workspace_or_declined(self):
        prop = self.propose()
        self.kit.decide_link(self.tok, prop["handoff_id"], True)
        with self.assertRaises(PermissionError):
            dossier.accepted_fields(self.kit.db, self.ws, prop["handoff_id"], "recallcheck")
        other = signed(self.kit, "other")
        with self.assertRaises(PermissionError):
            self.kit.accepted_fields(other, prop["handoff_id"], "returnby")
        p2 = self.propose()
        self.kit.decide_link(self.tok, p2["handoff_id"], False)
        with self.assertRaises(PermissionError):
            dossier.accepted_fields(self.kit.db, self.ws, p2["handoff_id"], "returnby")
        with self.assertRaises(HandoffError):
            self.kit.decide_link(self.tok, p2["handoff_id"], True)

    def test_unlink_reports_measured_originals(self):
        prop = self.propose()
        self.kit.decide_link(self.tok, prop["handoff_id"], True)
        out = self.kit.unlink(self.tok, prop["handoff_id"])
        self.assertGreaterEqual(out["originals_checked"], 1)
        self.assertEqual(out["originals_changed"], 0)
        self.assertEqual(out["changed_results"], [])


@sample_call.needs("returnby")
class SourceRestored(unittest.TestCase):
    def setUp(self):
        pin_clock("2026-12-06T18:00:00Z")
        self.kit = kit()
        self.tok = signed(self.kit, "family")
        self.ws = self.kit.session(self.tok)["workspace_id"]

    def tearDown(self):
        pin_clock(None)

    def test_switch_on_emits_source_restored_and_the_queue_rematches(self):
        controls.switch_off(self.kit.db, "source:policybook", "drill: policy data service down")
        r = self.kit.call(self.tok, "POST", "/returns/resolve", {"sample": "third-party-note", "remind": True}, purpose="resolve_returns")
        self.assertEqual(r["status"], "incomplete")
        live = lambda: [x for x in reminders.live(self.kit.db, self.ws) if x["product"] == "returnby"]  # noqa: E731
        self.assertEqual(live(), [])
        out = controls.switch_on(self.kit.db, "source:policybook")
        self.assertTrue(out["source_restored_event"])
        ev = self.kit.db.one("SELECT type, payload_json FROM events WHERE event_id=?", (out["source_restored_event"],))
        self.assertEqual(ev["type"], "source.restored")
        self.assertEqual(json.loads(ev["payload_json"])["source"], "policybook")
        self.kit.run_queue()
        self.assertEqual(len(live()), 1)
        self.assertTrue(self.kit.result(self.tok, r["result_id"])["stale"])

    def test_switch_on_without_a_switch_emits_nothing(self):
        out = controls.switch_on(self.kit.db, "source:policybook")
        self.assertIsNone(out["source_restored_event"])
        self.assertEqual(self.kit.db.one("SELECT COUNT(*) n FROM events WHERE type='source.restored'")["n"], 0)


class CostsAndMetrics(unittest.TestCase):
    def setUp(self):
        pin_clock("2026-12-06T18:00:00Z")
        self.home = tempfile.mkdtemp(prefix="dk-cost-")
        self.kit, self.platform = server.build(self.home)
        self.tok = signed(self.kit, "family")
        self.ws = self.kit.session(self.tok)["workspace_id"]

    def tearDown(self):
        pin_clock(None)
        self.kit.db.close()
        shutil.rmtree(self.home, ignore_errors=True)

    @sample_call.needs("returnby")
    def test_every_delivery_attempt_records_a_notification_cost(self):
        self.kit.call(self.tok, "POST", "/returns/resolve", {"sample": "third-party-note", "remind": True}, purpose="resolve_returns")
        due = [x for x in reminders.live(self.kit.db, self.ws)]
        self.assertTrue(due)
        before = self.kit.db.one("SELECT COUNT(*) n FROM costs WHERE kind='notification'")["n"]
        out = reminders.deliver_due(self.kit.db, "2027-01-31", channel_ok=False)
        attempts = sum(v for k, v in out.items() if isinstance(v, int))
        after = self.kit.db.one("SELECT COUNT(*) n FROM costs WHERE kind='notification'")["n"]
        self.assertGreaterEqual(attempts, 1)
        self.assertEqual(after - before, attempts)
        usage = self.platform.usage(self.tok)
        self.assertIn("notification", usage["costs"]["by_kind"])
        code, text, _ = run_cli(self.home, "ops", "costs")
        self.assertEqual(code, 0)
        self.assertIn("notification", json.loads(text)["by_kind"])

    def test_record_metric_aliases_and_metrics_report(self):
        P = sample_call.PRODUCT
        ledger.record_metric(self.kit.db, self.ws, P, "task_completed", {"x": 1}, result_id="res_1")
        ledger.record_metric(self.kit.db, self.ws, P, "completion")
        ledger.record_metric(self.kit.db, self.ws, P, "refund", {"amount_minor": 2900, "currency": "USD"})
        with self.assertRaises(ValueError):
            ledger.record_metric(self.kit.db, self.ws, P, "made_up")
        rep = self.platform.metrics(self.tok)
        self.assertEqual(rep["products"][P]["completion"], 2)
        self.assertEqual(rep["products"][P]["refund_amount_minor"], 2900)
        self.assertIn("not measured", rep["contribution"]["note"])
        self.assertIn("traceable", rep["savings_rule"])
        code, text, _ = run_cli(self.home, "ops", "metrics")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(text)["products"][P]["refund"], 1)

    def test_saving_must_stay_traceable(self):
        with self.assertRaises(ValueError):
            ledger.record_metric(self.kit.db, self.ws, "haggle", "saving", {"basis": "list_price", "amount_minor": 500})


class SamplesOnlyAndJobs(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="dk-so-")
        self.kit, self.platform = server.build(self.home)
        self.tok = signed(self.kit, "ops")

    def tearDown(self):
        self.kit.db.close()
        shutil.rmtree(self.home, ignore_errors=True)

    def test_samples_only_refuses_material_but_keeps_samples(self):
        code, _, err = run_cli(self.home, "ops", "on", "samples_only")
        self.assertEqual(code, 2)
        self.assertIn("--reason", err)
        self.assertEqual(run_cli(self.home, "ops", "on", "samples_only", "--reason", "storage incident")[0], 0)
        self.assertTrue(controls.samples_only(self.kit.db))
        fp = installed("fineprint")
        if fp:
            with self.assertRaises(controls.SamplesOnly) as cm:
                self.kit.call(self.tok, "POST", "/clauses/review", {"text": "Auto-renews each year."}, purpose="review_clauses")
            self.assertIn("sample", str(cm.exception).lower())
        with self.assertRaises(controls.SamplesOnly) as cm:
            self.platform.capture({"text": "Order #1 from Loop Market"})
        self.assertIn("sample", str(cm.exception).lower())
        self.assertEqual(sample_call.save(self.kit, self.tok, 0)["product"], sample_call.PRODUCT)
        self.assertTrue(self.platform.status()["samples_only"])
        self.assertEqual(run_cli(self.home, "ops", "off", "samples_only")[0], 0)
        self.assertFalse(controls.samples_only(self.kit.db))
        if fp:
            self.kit.call(self.tok, "POST", "/clauses/review", {"text": "Auto-renews each year."}, purpose="review_clauses")

    def test_jobs_lists_dead_and_retry_runs_it(self):
        with self.kit.db.tx() as c:
            eid = outbox.emit(c, None, "test.noop", {"n": 1}, event_id="evt_dead_1")
            c.execute("UPDATE events SET state='dead', attempts=5, last_error='x: boom' WHERE event_id=?", (eid,))
        code, text, _ = run_cli(self.home, "ops", "jobs")
        self.assertEqual(code, 0)
        self.assertEqual([j["event_id"] for j in json.loads(text)["dead"]], ["evt_dead_1"])
        self.assertNotIn("payload", text)
        code, text, _ = run_cli(self.home, "ops", "retry", "evt_dead_1")
        self.assertEqual(code, 0, text)
        self.assertEqual(json.loads(text)["job"]["state"], "done")
        self.assertEqual(run_cli(self.home, "ops", "retry", "evt_missing")[0], 1)


class Integrations(unittest.TestCase):
    def setUp(self):
        self.kit = kit()
        self.tok = signed(self.kit, "opt")
        self.ws = self.kit.session(self.tok)["workspace_id"]
        self.db = self.kit.db

    def test_off_by_default_and_consent_needed(self):
        st = integrations.status(self.db, self.ws)
        self.assertEqual(st["default"], "off")
        self.assertEqual(len(st["integrations"]), 7)
        self.assertTrue(all(not v["enabled"] and v["simulated"] for v in st["integrations"]))
        for name in integrations.LOCAL:
            with self.assertRaises(integrations.ConsentNeeded):
                integrations.run(self.db, self.ws, name, {"consent": True})
        with self.assertRaises(integrations.ConsentNeeded):
            integrations.enable(self.db, self.ws, "bill_split", consent=False)
        integrations.enable(self.db, self.ws, "bill_split", consent=True)
        with self.assertRaises(integrations.ConsentNeeded):
            integrations.run(self.db, self.ws, "bill_split", {"refund_confirmed": True, "people": ["a", "b"], "amount_minor": 2900})

    def test_split_currency_precision_and_inputs(self):
        integrations.enable(self.db, self.ws, "bill_split", consent=True)
        payload = dict(consent=True, refund_confirmed=True, people=["Ann", "Bo"], share=True, amount_minor=501)
        def split(**changes):
            return integrations.run(self.db, self.ws, "bill_split", {**payload, **changes})
        self.assertEqual(split(currency="JPY")["share_text"], "Ann: 251 JPY; Bo: 250 JPY")
        self.assertEqual(split(currency="USD")["share_text"], "Ann: 2.51 USD; Bo: 2.50 USD")
        for bad in (dict(amount_minor=True), dict(people="AB"), dict(weights=[True, 2]), dict(weights=[])):
            with self.assertRaises(ValueError):
                split(**bad)

    def test_four_local_runners(self):
        for name in integrations.LOCAL:
            integrations.enable(self.db, self.ws, name, consent=True)
        mem = integrations.run(self.db, self.ws, "agent_memory", {"consent": True, "fields": {"brand": "Brewlane", "card_number": "4111"}})
        self.assertEqual(mem["saved"], {"brand": "Brewlane"})
        self.assertEqual(mem["not_saved"], ["card_number"])
        self.assertTrue(mem["simulated"])
        self.assertEqual(len(integrations.memory_list(self.db, self.ws)["items"]), 1)
        boxes = [{"field": "brand", "text": "Brewlane", "chars": []}, {"field": "model", "text": "CM-4410", "chars": []},
                 {"field": "lot", "text": "23?9", "chars": [{"c": "2", "conf": 0.99}, {"c": "3", "conf": 0.98}, {"c": "?", "conf": 0.4}]}]
        pc = integrations.run(self.db, self.ws, "photo_check", {"consent": True, "boxes": boxes})
        self.assertFalse(pc["readable"])
        self.assertEqual(pc["retake"], ["lot"])
        with self.assertRaises(integrations.ConsentNeeded):
            integrations.run(self.db, self.ws, "bill_split", {"consent": True, "people": ["a", "b"], "amount_minor": 2900})
        split = integrations.run(self.db, self.ws, "bill_split", {"consent": True, "refund_confirmed": True, "people": ["Ann", "Bo", "Cy"],
                                                                  "amount_minor": 1000})
        self.assertEqual([s["amount_minor"] for s in split["split"]], [334, 333, 333])
        self.assertFalse(split["shared_with_anyone"])
        sample_call.save(self.kit, self.tok, 0)
        pack = integrations.run(self.db, self.ws, "agent_test_pack", {"consent": True, "blind_every": 2})
        self.assertFalse(pack["blind_set"]["exported"])
        self.assertEqual(len(pack["regression_set"]) + pack["blind_set"]["count"], 1)


class AgentAdapter(unittest.TestCase):
    def test_manifest_is_not_registered_and_chat_maps_to_the_toolkit(self):
        k = kit()
        m = agentverse.manifest(k)
        self.assertFalse(m["registered"])
        self.assertIsNone(m["address"])
        self.assertIn("not registered", json.dumps(m))
        tok = k.anonymous()["token"]
        msg = {"type": "ChatMessage", "msg_id": "m1", "content": [{"type": "text", "text": "Can I return this to Loop Market?"}]}
        ack, reply = agentverse.handle(k, tok, msg)
        self.assertEqual(ack, {"type": "ChatAcknowledgement", "acknowledged_msg_id": "m1"})
        self.assertEqual(reply["in_reply_to"], "m1")
        body = json.loads(reply["content"][0]["text"])
        self.assertEqual(body.get("type"), "route", body)
        self.assertEqual(agentverse.handle(k, tok, msg)[1]["msg_id"], reply["msg_id"])     # deterministic reply id
        start = json.loads(agentverse.handle(k, tok, {"type": "ChatMessage", "msg_id": "m0", "content": [{"type": "start-session"}]})[1]
                           ["content"][0]["text"])
        self.assertIn("registration", start)


class RestoreWithTombstones(unittest.TestCase):
    def test_fresh_home_restore_needs_the_log_and_does_not_resurrect(self):
        base = tempfile.mkdtemp(prefix="dk-rest-")
        k = kit(os.path.join(base, "home"))
        tok = signed(k, "leaver")
        ws = k.session(tok)["workspace_id"]
        sample_call.save(k, tok, 0)
        old = k.lifecycle.backup(os.path.join(base, "b1"))
        k.lifecycle.exit_workspace(ws)
        newest = k.lifecycle.backup(os.path.join(base, "b2"))
        k.db.close()
        fresh = kit(os.path.join(base, "fresh"))
        with self.assertRaises(RestoreRefused):
            fresh.lifecycle.restore(old)
        out = fresh.lifecycle.restore(old, tombstones=[newest])
        self.assertGreaterEqual(out["tombstones_reapplied"], 1)
        self.assertEqual(fresh.db.one("SELECT COUNT(*) n FROM results WHERE workspace_id=?", (ws,))["n"], 0)
        fresh.lifecycle.restore(old)                         # the home now keeps the merged log: still nothing comes back
        self.assertEqual(fresh.db.one("SELECT COUNT(*) n FROM results WHERE workspace_id=?", (ws,))["n"], 0)
        fresh.db.close()
        shutil.rmtree(base, ignore_errors=True)


class CaseFields(unittest.TestCase):
    def test_label_fields(self):
        self.assertEqual(cases.label_fields("Brewlane CM-4410 coffee machine with 2-year service plan"),
                         {"brand": "Brewlane", "model": "CM-4410", "product_name": "coffee machine"})
        self.assertEqual(cases.label_fields("a gift card"), {})

    @sample_call.needs("haggle", "fineprint", "policybook", "returnby", "recallcheck")
    def test_case_a_step04_handoff_carries_brand_model_and_name(self):
        out = cases.case_a(kit())
        h4 = next(s for s in out["steps"] if s["step"] == "04")["handoff"]
        for f in ("brand", "model", "product_name"):
            self.assertIn(f, h4["fields_passed"], h4)


if __name__ == "__main__":
    unittest.main()
