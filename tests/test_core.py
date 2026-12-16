"""The shared base (plan p.9 milestone A): workspaces, permissions, envelopes, hand-offs, retries, reminders,
switches and stop conditions, deletion, routing and the structured chat protocol."""
import tempfile
import unittest

import sample_call
from decisionkit import PEERS, chat, installed, router
from decisionkit.core import accounts, controls, envelope, ledger, outbox, reminders, simocr
from decisionkit.core.dossier import HandoffError
from decisionkit.core.kit import Conflict, InputError, NeedsSignIn, Toolkit
from decisionkit.sdk import Client


def kit():
    return Toolkit(tempfile.mkdtemp(prefix="dk-core-")).register_all()


class ConnectionLifetime(unittest.TestCase):
    def test_thread_exit_closes_only_that_threads_connection(self):
        import gc
        import sqlite3
        import threading
        from decisionkit.core.db import Database
        db = Database(":memory:")
        self.addCleanup(db.close)
        worker_connections = []
        worker = threading.Thread(target=lambda: worker_connections.append(db._conn()))
        worker.start()
        worker.join()
        gc.collect()
        with self.assertRaises(sqlite3.ProgrammingError):
            worker_connections[0].execute("SELECT 1")
        self.assertEqual(db.one("SELECT 1")[0], 1)


class Workspaces(unittest.TestCase):
    def setUp(self):
        self.kit = kit()

    def test_anonymous_trial_then_sign_in_keeps_results(self):
        anon = self.kit.anonymous()
        r = sample_call.save(self.kit, anon["token"], 0)
        signed = self.kit.sign_in(anon["token"], "keeper")
        self.assertEqual(signed["workspace_id"], anon["workspace_id"])
        self.assertEqual(self.kit.result(signed["token"], r["result_id"])["result_id"], r["result_id"])
        with self.assertRaises(accounts.AuthError):
            self.kit.session(anon["token"])          # the anonymous token is revoked after sign-in

    def test_saving_needs_an_account(self):
        tok = self.kit.anonymous()["token"]
        saving = [(m, p, ep) for (m, p), (_, ep) in self.kit.routes.items() if ep.needs_account]
        self.assertTrue(saving, "every tool has at least one call that saves to an account")
        for m, p, ep in saving:
            with self.subTest(call=(m, p)):
                with self.assertRaises(NeedsSignIn):
                    self.kit.call(tok, m, p, {k: "x" for k in ep.required}, purpose=ep.purpose)

    def test_no_cross_account_read(self):
        a = self.kit.sign_in(self.kit.anonymous()["token"], "alice")["token"]
        b = self.kit.sign_in(self.kit.anonymous()["token"], "bob")["token"]
        r = sample_call.save(self.kit, a, 0)
        with self.assertRaises(PermissionError):
            self.kit.result(b, r["result_id"])
        with self.assertRaises(PermissionError):
            self.kit.correct(b, r["result_id"], {"x": 1})
        self.assertEqual(self.kit.results(b), [])
        row = self.kit.db.one("SELECT text FROM search_index WHERE result_id=?", (r["result_id"],))
        term = max((w for w in (row["text"] if row else "").split() if w.isalpha()), key=len, default="result")
        if row:
            self.assertTrue(self.kit.search(a, term), term)
        self.assertEqual(self.kit.search(b, term), [])

    def test_purpose_must_match_the_interface(self):
        tok = self.kit.anonymous()["token"]
        m, p, body, _ = sample_call.request(0)
        with self.assertRaises(InputError):
            self.kit.call(tok, m, p, body, purpose="some_other_purpose")

    def test_idempotency_key_replays_and_refuses_a_different_body(self):
        tok = self.kit.anonymous()["token"]
        m, p, body, purpose = sample_call.request(0)
        _, _, other, _ = sample_call.request(1)
        one = self.kit.call(tok, m, p, body, purpose=purpose, idem_key="k1")
        two = self.kit.call(tok, m, p, body, purpose=purpose, idem_key="k1")
        self.assertEqual(one["result_id"], two["result_id"])
        self.assertTrue(two["_replayed"])
        with self.assertRaises(Conflict):
            self.kit.call(tok, m, p, other, purpose=purpose, idem_key="k1")


class Envelope(unittest.TestCase):
    def test_every_product_result_has_the_shared_envelope(self):
        k = kit()
        tok = k.sign_in(k.anonymous()["token"], "env")["token"]
        calls = [c[1:] for c in sample_call.requests_for_every_installed_tool()]
        if installed("policybook"):
            calls.append(("GET", "/policies", {"merchant": "loop-market", "date": "2026-12-01"}, "look_up_policy"))
        if installed("recallcheck"):
            calls.append(("POST", "/recalls/recognize", {"sample": "coffee-machine"}, "recognize_label"))
        for m, p, body, purpose in calls:
            out = k.call(tok, m, p, body, purpose=purpose)
            self.assertEqual(envelope.check_envelope(out), [], p)
            for e in out["evidence"]:
                self.assertTrue(e["permitted_use"], p)

    def test_quote_must_match_the_source(self):
        ev = envelope.Evidence(source="s", kind="document", quote="within 15 days", version="v1", text_range=[7, 21])
        self.assertTrue(envelope.verify_quote(ev, "return within 15 days of delivery"))
        bad = envelope.Evidence(source="s", kind="document", quote="within 30 days", version="v1", text_range=[7, 21])
        self.assertFalse(envelope.verify_quote(bad, "return within 15 days of delivery"))


class Handoffs(unittest.TestCase):
    def setUp(self):
        self.kit = kit()
        self.tok = self.kit.sign_in(self.kit.anonymous()["token"], "linker")["token"]
        self.ws = self.kit.session(self.tok)["workspace_id"]
        self.rid, self.frm, self.to, self.values = sample_call.link_source(self.kit, self.tok)

    def test_only_listed_fields_pass_and_only_after_yes(self):
        did = self.kit.new_dossier(self.tok, "Coffee machine")
        prop = self.kit.propose_link(self.tok, self.rid, self.to, {**self.values, "card_number": "4111"}, did)
        self.assertNotIn("card_number", prop["fields"])
        self.assertEqual(set(prop["fields"]), set(self.values))
        pend = self.kit.dossiers(self.tok)["pending_links"]
        self.assertEqual(len(pend), 1)
        dec = self.kit.decide_link(self.tok, prop["handoff_id"], False)
        self.assertEqual(dec["state"], "declined")
        self.assertEqual(self.kit.dossiers(self.tok)["pending_links"], [])

    def test_unlink_keeps_the_original_records(self):
        did = self.kit.new_dossier(self.tok, "Coffee machine")
        self.kit.attach(self.tok, did, self.rid, None)
        prop = self.kit.propose_link(self.tok, self.rid, self.to, self.values, did)
        self.kit.decide_link(self.tok, prop["handoff_id"], True)
        self.kit.unlink(self.tok, prop["handoff_id"])
        self.assertEqual(self.kit.result(self.tok, self.rid)["result_id"], self.rid)
        view = self.kit.dossier(self.tok, did)
        self.assertEqual(view["handoffs"][0]["state"], "unlinked")

    def test_unknown_pair_is_refused(self):
        with self.assertRaises(HandoffError):
            self.kit.propose_link(self.tok, self.rid, sample_call.no_pair_target(self.frm), self.values)


class Jobs(unittest.TestCase):
    def test_outbox_retries_then_runs_each_handler_once(self):
        k = kit()
        calls = []

        def flaky(db, ev):
            calls.append(ev["event_id"])
            if len(calls) == 1:
                raise RuntimeError("temporary failure")
        with k.db.tx() as c:
            eid = outbox.emit(c, None, "test.event", {"n": 1}, event_id="evt-fixed")
            outbox.emit(c, None, "test.event", {"n": 1}, event_id="evt-fixed")       # duplicate delivery
        handlers = {"test.event": [("t.flaky", flaky)]}
        self.assertEqual(outbox.run_pending(k.db, handlers)["retried"], 1)
        outbox.retry_now(k.db, eid)
        self.assertEqual(outbox.run_pending(k.db, handlers)["done"], 1)
        outbox.retry_now(k.db, eid)
        outbox.run_pending(k.db, handlers)
        self.assertEqual(len(calls), 2)

    def test_one_live_reminder_per_key(self):
        k = kit()
        ws = k.anonymous()["workspace_id"]
        with k.db.tx() as c:
            a = reminders.schedule(c, ws, "returnby", "r1", "rb:o1:l1", "Return the lamp", "2027-01-10", "2027-01-07", "confirmed")
            b = reminders.schedule(c, ws, "returnby", "r1", "rb:o1:l1", "Return the lamp", "2027-01-10", "2027-01-07", "confirmed")
            d = reminders.schedule(c, ws, "returnby", "r2", "rb:o1:l1", "Return the lamp", "2027-01-12", "2027-01-09", "confirmed")
        self.assertTrue(a["created"])
        self.assertFalse(b["created"])
        self.assertEqual(d["replaced"]["due_date"], "2027-01-10")
        self.assertEqual(len(reminders.live(k.db, ws)), 1)

    def test_failed_notification_stays_in_app(self):
        k = kit()
        ws = k.anonymous()["workspace_id"]
        with k.db.tx() as c:
            reminders.schedule(c, ws, "returnby", "r1", "rb:o2:l1", "Ship the jacket", "2027-01-10", "2027-01-07", "conservative")
        out = reminders.deliver_due(k.db, "2027-01-07", channel_ok=lambda: False)
        self.assertTrue(any(v for v in out.values()) if isinstance(out, dict) else out)
        self.assertEqual(len(reminders.live(k.db, ws)), 1)


class Controls(unittest.TestCase):
    def test_switch_off_one_source_and_back(self):
        k = kit()
        tok = k.anonymous()["token"]
        P = sample_call.PRODUCT
        kept = sample_call.save(k, tok, 0)
        controls.switch_off(k.db, "capability:" + P, "wrong rule")
        with self.assertRaises(controls.Paused):
            sample_call.save(k, tok, 1)
        for other in [x for x in sample_call.requests_for_every_installed_tool() if x[0] != P][:1]:
            k.call(tok, *other[1:4], purpose=other[4])                  # other tools keep running
        self.assertEqual(k.result(tok, kept["result_id"])["result_id"], kept["result_id"])   # saved results stay readable
        controls.switch_on(k.db, "capability:" + P)
        sample_call.save(k, tok, 1)

    def test_stop_condition_needs_every_resume_step(self):
        k = kit()
        P = sample_call.PRODUCT
        controls.stop(k.db, P, "forged_quote", {"quote": "Q-1"})
        with self.assertRaises(controls.Paused):
            controls.switch_on(k.db, "capability:" + P)
        with self.assertRaises(ValueError):
            controls.resume(k.db, "capability:" + P, {"impact_review": "IR-1", "fix": "commit"})
        out = controls.resume(k.db, "capability:" + P, {"impact_review": "IR-1", "fix": "commit", "independent_retest": "run 7",
                                                         "user_correction": "not_needed: no user saw it"})
        self.assertEqual(out["state"], "on")


class Money(unittest.TestCase):
    def test_savings_only_traceable(self):
        with self.assertRaises(ValueError):
            ledger.check_saving({"kind": "list_price_difference", "amount_minor": 500})

    def test_contribution_formula(self):
        self.assertEqual(ledger.contribution(399, 42, 30, 10, 20), 297)


class Routing(unittest.TestCase):
    def test_each_kind_of_input_goes_to_its_product(self):
        cases = {"Quote Q-1 total $33.00 including the required service fee, valid until Friday": "haggle",
                 "This agreement renews automatically unless you cancel 30 days before the term ends": "fineprint",
                 "What is the return policy at Harbor & Pine for headphones?": "policybook",
                 "Your order has been delivered. Order #123. 1 x Lamp $40.00": "returnby",
                 "Model CM-4410 Lot 26A-1183 Mfd 2026-03 serial label": "recallcheck"}
        for text, want in cases.items():
            out = router.classify(text)
            self.assertEqual(out["product_id"], want, text)
            self.assertEqual(out["installed"], installed(want), text)
            if installed(want):
                self.assertTrue(out["page"], text)
            else:                                    # a tool kept in its own repository: say where it is
                self.assertIsNone(out["page"], text)
                self.assertEqual(out["repository"], PEERS[want]["url"], text)

    def test_nothing_recognized_gives_choices(self):
        out = router.classify("hello")
        self.assertIsNone(out.get("product_id"))
        self.assertGreaterEqual(len(out.get("options", [])), 5)

    def test_simulated_recognition_round_trip(self):
        png = simocr.make_png("Model CM-4410\nLot 26A-1183")
        self.assertIn("CM-4410", simocr.read_png(png)["text"])


class ChatAndSdk(unittest.TestCase):
    def test_structured_messages(self):
        k = kit()
        tok = k.anonymous()["token"]
        d = chat.handle(k, tok, {"id": "1", "type": "describe"})
        self.assertEqual(d["in_reply_to"], "1")
        m, p, body, purpose = sample_call.request(0)
        r = chat.handle(k, tok, {"id": "2", "type": "request", "call": f"{m} {p}", "payload": body, "purpose": purpose})
        self.assertEqual(r["type"], "result")
        e = chat.handle(k, tok, {"id": "3", "type": "request", "call": f"{m} {p}", "payload": {}, "purpose": "wrong"})
        self.assertEqual(e["type"], "error")

    def test_sdk_in_process(self):
        c = Client(home=tempfile.mkdtemp(prefix="dk-sdk-"))
        m, p, body, purpose = sample_call.request(0)
        out = c.call(m, p, body, purpose=purpose)
        self.assertEqual(c.result(out["result_id"])["result_id"], out["result_id"])


if __name__ == "__main__":
    unittest.main()
