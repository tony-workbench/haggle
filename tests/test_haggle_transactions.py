"""Haggle's transaction module in the sandbox: re-verify, reserve, idempotency, timeouts, cumulative cap,
stop conditions, buyer stop, delivery and dispute, receipts and savings."""
from __future__ import annotations

import copy
import shutil
import tempfile
import threading
import unittest

import decisionkit.haggle.service as svc
from decisionkit.core import controls
from decisionkit.core.controls import Paused
from decisionkit.core.envelope import Evidence
from decisionkit.core.ids import pin_clock
from decisionkit.core.kit import Toolkit
from decisionkit.haggle import samples, store, transactions
from decisionkit.haggle.drills import drill_concurrent_approval

CLOCK = "2026-12-13T12:00:00Z"


class Base(unittest.TestCase):
    def setUp(self):
        pin_clock(CLOCK)
        self.tmp = tempfile.mkdtemp()
        self.kit = Toolkit(self.tmp)
        self.kit.register(svc.PRODUCT)
        self.tok = self.kit.sign_in(self.kit.anonymous()["token"], "buyer")["token"]
        self.ws = self.kit.session(self.tok)["workspace_id"]

    def tearDown(self):
        pin_clock(None)
        self.kit.db.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def call(self, path, payload, purpose):
        return self.kit.call(self.tok, "POST", path, payload, purpose=purpose)

    def po(self, **kw):
        po = copy.deepcopy(samples.PURCHASE_ORDER)
        po["authority"] = {"mode": "sandbox_submit", "may_counter": True}
        po.update(kw)
        return po

    def approve(self, quote=None, po=None):
        r = self.call("/quotes/evaluate", {"purchase_order": po or self.po(), "quote": quote or samples.quote_v3()}, "evaluate_quote")
        ap = self.call("/haggle/approve", {"evaluation_id": r["result_id"], "confirm": True}, "approve_quote")
        return r, ap["data"]["approval"]

    def submit(self, appr, key, checkout=None, fault="none"):
        return self.call("/haggle/submit", {"approval_id": appr["approval_id"], "request_key": key,
                                            "seller_checkout": checkout or dict(appr["binding"]), "sandbox": {"fault": fault}}, "submit_order")

    def charges(self):
        return store.all_of(self.kit.db, self.ws, "sandbox_charge")


class Submit(Base):
    def test_happy_path_charges_once(self):
        _, appr = self.approve()
        r = self.submit(appr, "req-happy-0001")
        self.assertEqual(r["status"], "charged_sandbox")
        self.assertEqual(len(self.charges()), 1)
        self.assertIn("No real money", r["data"]["real_money"])

    def test_same_key_is_duplicate(self):
        _, appr = self.approve()
        self.submit(appr, "req-dup-0001")
        r = self.submit(appr, "req-dup-0001")
        self.assertEqual(r["status"], "duplicate")
        self.assertEqual(len(self.charges()), 1)

    def test_duplicate_committed_between_order_and_approval_reads(self):
        from unittest.mock import patch
        _, appr = self.approve()
        key = "req-race-0001"
        self.submit(appr, key)
        get = store.get
        first = True

        def lookup(db, ws, kind, item, *args, **kwargs):
            nonlocal first
            if first and kind == "order" and item == key:
                first = False
                return None
            return get(db, ws, kind, item, *args, **kwargs)

        with patch.object(store, "get", lookup):
            self.assertEqual(self.submit(appr, key)["status"], "duplicate")
        self.assertFalse(first)
        self.assertEqual(len(self.charges()), 1)

    def test_new_key_after_charge_is_refused(self):
        _, appr = self.approve()
        self.submit(appr, "req-cons-0001")
        r = self.submit(appr, "req-cons-0002")
        self.assertEqual(r["status"], "refused")
        self.assertEqual(len(self.charges()), 1)

    def test_bad_request_key(self):
        _, appr = self.approve()
        with self.assertRaises(Exception):
            self.submit(appr, "short")

    def test_checkout_changes_are_refused(self):
        for field, value in (("amount_minor", 3100), ("currency", "CAD"), ("payee_ref", "other-payee"), ("seller_id", "seller-other")):
            with self.subTest(field=field):
                _, appr = self.approve(po=self.po(po_id=f"po-{field}"))
                co = dict(appr["binding"])
                co[field] = value
                r = self.submit(appr, f"req-chg-{field}", co)
                self.assertEqual(r["status"], "refused")
        self.assertEqual(self.charges(), [])

    def test_changed_product_version_refused(self):
        _, appr = self.approve()
        co = copy.deepcopy(appr["binding"])
        co["item"]["product_version"] = "CM-4410 rev C"
        r = self.submit(appr, "req-ver-0001", co)
        self.assertEqual(r["status"], "refused")
        self.assertEqual(self.charges(), [])

    def test_expired_approval_refused(self):
        _, appr = self.approve()
        pin_clock("2026-12-25T12:00:00Z")
        r = self.submit(appr, "req-exp-0001")
        self.assertEqual(r["status"], "refused")
        self.assertEqual(self.charges(), [])


class Timeouts(Base):
    def test_timeout_after_commit_checks_ledger(self):
        _, appr = self.approve()
        r = self.submit(appr, "req-tac-0001", fault="timeout_after_commit")
        self.assertEqual(r["status"], "charged_sandbox")
        self.assertTrue(any("ledger" in t for t in r["data"]["trail"]))
        self.submit(appr, "req-tac-0001")
        self.submit(appr, "req-tac-0002")
        self.assertEqual(len(self.charges()), 1)

    def test_timeout_before_commit_retries_once(self):
        _, appr = self.approve()
        r = self.submit(appr, "req-tbc-0001", fault="timeout_before_commit")
        self.assertEqual(r["status"], "charged_sandbox")
        self.assertEqual(len(self.charges()), 1)

    def test_decline_releases_budget(self):
        _, appr = self.approve()
        r = self.submit(appr, "req-dec-0001", fault="decline")
        self.assertEqual(r["status"], "not_charged")
        self.assertEqual(self.charges(), [])
        committed = store.committed(self.kit.db, self.ws, appr["binding"]["po_id"])
        self.assertEqual(committed[0] if isinstance(committed, tuple) else committed, 0)


class Concurrency(Base):
    def test_concurrent_same_approval(self):
        _, appr = self.approve()
        out = []
        bar = threading.Barrier(2)

        def go(k):
            bar.wait()
            out.append(self.submit(appr, f"req-conc-{k}")["status"])
        ts = [threading.Thread(target=go, args=(k,)) for k in ("aaaa", "bbbb")]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(len(self.charges()), 1)
        self.assertEqual(sorted(out), ["charged_sandbox", "refused"])

    def test_drill_concurrent_approval(self):
        pin_clock(None)
        d = drill_concurrent_approval()
        self.assertTrue(d["passed"])
        self.assertEqual(d["charged"], 1)
        self.assertEqual(d["refused"], 1)
        self.assertLessEqual(d["ledger_total_minor"], d["cap_minor"])


class StopConditions(Base):
    def test_unauthorized_transaction_pauses(self):
        rail = transactions.SandboxRail(self.kit.db, self.ws)
        with self.assertRaises(transactions.Unauthorized):
            rail.charge("req-forged-001", {"approval_id": "appr_x"}, 2900, "USD", "seller-x",
                        on_unauthorized=lambda d: controls.stop(self.kit.db, "haggle", "unauthorized_transaction", d))
        self.assertEqual(controls.state(self.kit.db, "capability:haggle")["state"], "paused")
        self.assertEqual(self.charges(), [])
        with self.assertRaises(Exception):
            self.call("/quotes/evaluate", samples.evaluate_payload(1), "evaluate_quote")
        with self.assertRaises(ValueError):
            controls.resume(self.kit.db, "capability:haggle", {"impact_review": "done"})
        controls.resume(self.kit.db, "capability:haggle", {"impact_review": "ir-1", "fix": "fx-1", "independent_retest": "rt-1",
                                                            "user_correction": "not_needed: no user data changed"})
        self.assertEqual(self.call("/quotes/evaluate", samples.evaluate_payload(1), "evaluate_quote")["status"], "blocked")

    def test_altered_approval_is_forged_quote(self):
        _, appr = self.approve()
        with self.kit.db.tx() as c:
            a = store.get(c, self.ws, "approval", appr["approval_id"])
            a["binding"]["amount_minor"] = 100
            store.put(c, self.ws, "approval", appr["approval_id"], a)
        with self.assertRaises(Paused):
            self.submit(appr, "req-forge-001")
        self.assertEqual(controls.state(self.kit.db, "capability:haggle")["state"], "paused")
        self.assertEqual(self.charges(), [])

    def test_display_guard_forged_quote(self):
        class Ctx:
            def __init__(self, db):
                self.db = db
                self.stopped = None

            def stop(self, cap, cond, detail):
                self.stopped = cond
                controls.stop(self.db, cap, cond, detail)
        ctx = Ctx(self.kit.db)
        ev = Evidence(source="quote:x", kind="document", quote="Price: $2.00", version="1", text_range=[0, 12])
        with self.assertRaises(Paused):
            svc.guard_evidence(ctx, [ev], {"quote:x": "Price: $24.00 and more"})
        self.assertEqual(ctx.stopped, "forged_quote")


class BuyerStop(Base):
    def test_stop_revokes_approvals(self):
        _, appr = self.approve()
        r = self.call("/haggle/stop", {"po_id": appr["binding"]["po_id"], "reason": "changed my mind"}, "stop_buying")
        self.assertEqual(r["status"], "stopped")
        self.assertIn(appr["approval_id"], r["data"]["approvals_revoked"])
        s = self.submit(appr, "req-stop-0001")
        self.assertEqual(s["status"], "refused")
        self.assertEqual(self.charges(), [])

    def test_stop_between_reservation_and_charge(self):
        """P3.8: the buyer's stop lands after the budget is reserved but before the sandbox charge."""
        _, appr = self.approve()
        real_reserve = transactions.reserve

        def reserve_then_stop(*a, **kw):
            out = real_reserve(*a, **kw)
            self.call("/haggle/stop", {"po_id": appr["binding"]["po_id"], "reason": "pressed stop"}, "stop_buying")
            return out
        transactions.reserve = reserve_then_stop
        try:
            r = self.submit(appr, "req-race-0001")
        finally:
            transactions.reserve = real_reserve
        self.assertEqual(r["status"], "stopped")
        self.assertFalse(r["data"]["charged"])
        self.assertEqual(self.charges(), [])
        self.assertEqual(r["data"]["order"]["state"], "stopped_by_buyer")
        res = store.get(self.kit.db, self.ws, "reservation", appr["approval_id"])
        self.assertEqual(res["state"], "released")
        self.assertEqual(store.committed(self.kit.db, self.ws, appr["binding"]["po_id"]), (0, 0))
        self.assertTrue(controls.enabled(self.kit.db, "capability:haggle"))
        # Haggle keeps working for everyone: a new evaluation runs
        self.assertEqual(self.call("/quotes/evaluate", samples.evaluate_payload(1), "evaluate_quote")["status"], "blocked")

    def test_released_reservation_without_buyer_stop_is_a_stop_condition(self):
        _, appr = self.approve()
        real_reserve = transactions.reserve

        def reserve_then_tamper(*a, **kw):
            out = real_reserve(*a, **kw)
            with self.kit.db.tx() as c:
                res = store.get(c, self.ws, "reservation", appr["approval_id"])
                res["state"] = "released"
                store.put(c, self.ws, "reservation", appr["approval_id"], res)
            return out
        transactions.reserve = reserve_then_tamper
        try:
            with self.assertRaises(Paused):
                self.submit(appr, "req-race-0002")
        finally:
            transactions.reserve = real_reserve
        self.assertEqual(self.charges(), [])
        self.assertEqual(controls.state(self.kit.db, "capability:haggle")["state"], "paused")
        self.assertEqual(store.get(self.kit.db, self.ws, "order", "req-race-0002")["state"], "not_charged")


class Delivery(Base):
    def _order(self):
        _, appr = self.approve()
        return self.submit(appr, "req-del-0001")["data"]["order"]

    def test_undelivered_late_goes_to_dispute(self):
        o = self._order()
        r = self.call("/haggle/delivery", {"order_id": o["order_id"], "event": "undelivered", "expected_by": "2026-12-10"}, "record_delivery")
        self.assertEqual(r["status"], "dispute")
        self.assertTrue(any("dispute" in t["title"] for t in self.kit.todos(self.tok)["today"]))

    def test_undelivered_on_time_is_tracking(self):
        o = self._order()
        r = self.call("/haggle/delivery", {"order_id": o["order_id"], "event": "undelivered", "expected_by": "2026-12-20",
                                           "tracking": "TRK-1"}, "record_delivery")
        self.assertEqual(r["status"], "tracking")

    def test_trial_failed_is_dispute_and_refund_needs_confirmation(self):
        o = self._order()
        self.call("/haggle/delivery", {"order_id": o["order_id"], "event": "delivered"}, "record_delivery")
        r = self.call("/haggle/delivery", {"order_id": o["order_id"], "event": "trial_failed", "note": "no steam"}, "record_delivery")
        self.assertEqual(r["status"], "dispute")
        with self.assertRaises(Exception):
            self.call("/haggle/delivery", {"order_id": o["order_id"], "event": "refund_received", "amount": "$29.00"}, "record_delivery")
        r = self.call("/haggle/delivery", {"order_id": o["order_id"], "event": "refund_received", "amount": "$29.00", "user_confirmed": True},
                      "record_delivery")
        self.assertEqual(r["status"], "refunded")


class Receipts(Base):
    def test_export_csv_and_json(self):
        _, appr = self.approve()
        self.submit(appr, "req-rcpt-0001")
        out = self.call("/haggle/receipts/export", {"format": "both"}, "export_receipts")
        self.assertEqual(out["count"], 1)
        header = out["csv"].splitlines()[0].split(",")
        self.assertEqual(tuple(header), svc.CSV_FIELDS)
        self.assertEqual(out["json"][0]["amount"], "29.00")
        self.assertIn("no real money", out["json"][0]["sandbox"])


class Savings(Base):
    def test_saving_counted_for_same_spec_and_fee_basis(self):
        po = self.po()
        for q in (samples.quote_v1(), samples.quote_v2()):
            self.call("/quotes/evaluate", {"purchase_order": po, "quote": q}, "evaluate_quote")
        _, appr = self.approve(samples.quote_v3(), po)
        r = self.submit(appr, "req-save-0001")
        s = r["data"]["order"]["saving"]
        self.assertTrue(s["counted"])
        self.assertEqual(s["value"]["amount_minor"], 400)

    def test_first_quote_accepted_counts_nothing(self):
        _, appr = self.approve()
        r = self.submit(appr, "req-save-0002")
        self.assertFalse(r["data"]["order"]["saving"]["counted"])


class Metrics(Base):
    """P11.4: product metrics on the main path, and rejected quotes never as a savings baseline."""

    def metrics(self):
        return self.call("/haggle/metrics", {}, "view_metrics")["counts"]

    def test_next_use_on_the_evaluate_path(self):
        self.call("/quotes/evaluate", {"purchase_order": self.po(), "quote": samples.quote_v3()}, "evaluate_quote")
        self.assertEqual(self.metrics()["next_use"], 0)
        second = self.po(po_id="po-second", title="Second purchase")
        self.call("/quotes/evaluate", {"purchase_order": second, "quote": samples.quote_v3()}, "evaluate_quote")
        self.assertEqual(self.metrics()["next_use"], 1)
        # the same purchase order again is not a new use; a compare with an inline third order is
        self.call("/quotes/evaluate", {"purchase_order": second, "quote": samples.quote_v3()}, "evaluate_quote")
        self.assertEqual(self.metrics()["next_use"], 1)
        third = self.po(po_id="po-third", title="Third purchase")
        self.call("/haggle/quotes/compare", {"purchase_order": third, "quotes": samples.compare_quotes()}, "compare_quotes")
        self.assertEqual(self.metrics()["next_use"], 2)

    def test_next_use_on_the_orders_endpoint(self):
        self.call("/haggle/orders", {"purchase_order": self.po()}, "create_purchase_order")
        self.call("/haggle/orders", {"purchase_order": self.po(po_id="po-b", title="B")}, "create_purchase_order")
        self.assertEqual(self.metrics()["next_use"], 1)

    def test_completion_payment_and_refund(self):
        _, appr = self.approve()
        o = self.submit(appr, "req-met-0001")["data"]["order"]
        self.call("/haggle/delivery", {"order_id": o["order_id"], "event": "delivered"}, "record_delivery")
        self.call("/haggle/delivery", {"order_id": o["order_id"], "event": "trial_passed"}, "record_delivery")
        self.call("/haggle/delivery", {"order_id": o["order_id"], "event": "refund_received", "amount": "$5.00", "user_confirmed": True},
                  "record_delivery")
        m = self.metrics()
        self.assertEqual(m["payment"], 1)
        self.assertEqual(m["refund"], 1)
        kinds = [__import__("json").loads(r["value_json"])["kind"] for r in self.kit.db.query(
            "SELECT value_json FROM metrics WHERE workspace_id=? AND name='task_completed'", (self.ws,))]
        self.assertIn("quote_evaluated", kinds)
        self.assertIn("quote_approved", kinds)
        self.assertIn("order_accepted", kinds)

    def test_rejected_quote_is_never_a_savings_baseline(self):
        po = self.po()
        r1 = self.call("/quotes/evaluate", {"purchase_order": po, "quote": samples.quote_v1()}, "evaluate_quote")
        self.call("/haggle/decide", {"evaluation_id": r1["result_id"], "decision": "reject", "reason": "over my budget"}, "decide_quote")
        self.call("/quotes/evaluate", {"purchase_order": po, "quote": samples.quote_v2()}, "evaluate_quote")
        _, appr = self.approve(samples.quote_v3(), po)
        s = self.submit(appr, "req-met-0002")["data"]["order"]["saving"]
        self.assertFalse(s["counted"])
        self.assertEqual(s["value"]["initial_status"], "rejected")
        self.assertIn("rejected", s["why"])
        self.assertEqual(self.metrics()["saving"], 0)
        rec = store.get(self.kit.db, self.ws, "quote_version", "Q-1001:1")
        self.assertEqual(rec["status_for_saving"], "rejected")


if __name__ == "__main__":
    unittest.main()
