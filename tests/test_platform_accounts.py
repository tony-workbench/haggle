"""Platform accounts: device sync over HTTP (P2.2), households by role (P6.9, P7.8) and the cross_account_read
egress stop (P12.4)."""
import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from decisionkit import server
from decisionkit.core import controls, ledger
from decisionkit.core.kit import CrossAccountRead, Toolkit
from decisionkit.core import loopback

import sample_call

P = sample_call.PRODUCT


def kit():
    return Toolkit(tempfile.mkdtemp(prefix="dk-plat-")).register_all()


def review(k, tok, n=0):
    return sample_call.save(k, tok, n)


class DeviceSyncHttp(unittest.TestCase):
    """Two devices, one account: the second device opens the account's workspace and offers its own trial."""

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="dk-sync-")
        self.kit, self.platform = server.build(self.home)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(self.kit, self.platform))
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        shutil.rmtree(self.home, ignore_errors=True)

    def req(self, method, path, body=None, token=None, purpose=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.base + "/api" + path, data=data, method=method)
        r.add_header("Content-Type", "application/json")
        if token:
            r.add_header("Authorization", "Bearer " + token)
        if purpose:
            r.add_header("X-Purpose", purpose)
        try:
            with loopback.urlopen(r, timeout=30) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read() or b"{}")

    def device(self):
        return self.req("POST", "/session/anonymous", {})[1]["token"]

    def save(self, tok, n):
        method, path, payload, purpose = sample_call.request(n)
        code, r = self.req(method, path, payload, token=tok, purpose=purpose)
        self.assertEqual(code, 200, r)
        return r["result_id"]

    def first_device(self):
        _, s1 = self.req("POST", "/session/sign-in", {"handle": "tony"}, token=self.device())
        mine = self.save(s1["token"], 0)
        return s1, mine

    def test_second_device_opens_the_account_workspace_and_offers_the_trial(self):
        s1, mine = self.first_device()
        d2 = self.device()
        trial = self.save(d2, 1)
        code, s2 = self.req("POST", "/session/sign-in", {"handle": "tony"}, token=d2)
        self.assertEqual(code, 200, s2)
        self.assertTrue(s2["opened_existing"])
        self.assertEqual(s2["workspace_id"], s1["workspace_id"])
        self.assertEqual(s2["trial"]["results"], 1)
        ids = [r["result_id"] for r in self.req("GET", "/results", token=s2["token"])[1]]
        self.assertEqual(ids, [mine])                      # nothing from device 2 merged before consent
        _, sess = self.req("GET", "/session", token=s2["token"])
        self.assertEqual(sess["handle"], "tony")
        self.assertEqual(len(sess["pending_trials"]), 1)
        code, out = self.req("POST", "/session/trial", {"workspace_id": s2["trial"]["workspace_id"], "accept": True}, token=s2["token"])
        self.assertEqual(code, 200, out)
        self.assertTrue(out["merged"])
        ids = {r["result_id"] for r in self.req("GET", "/results", token=s1["token"])[1]}
        self.assertEqual(ids, {mine, trial})               # device 1 sees the merged trial too
        self.assertEqual(self.req("GET", "/session", token=s2["token"])[1]["pending_trials"], [])

    def test_declined_trial_stays_apart(self):
        s1, mine = self.first_device()
        d2 = self.device()
        self.save(d2, 1)
        _, s2 = self.req("POST", "/session/sign-in", {"handle": "tony", "merge_trial": False}, token=d2)
        self.assertFalse(s2["trial_decision"]["merged"])
        ids = [r["result_id"] for r in self.req("GET", "/results", token=s1["token"])[1]]
        self.assertEqual(ids, [mine])

    def test_empty_second_device_just_opens_and_open_route_works(self):
        s1, mine = self.first_device()
        _, s2 = self.req("POST", "/session/sign-in", {"handle": "tony"}, token=self.device())
        self.assertNotIn("trial", s2)
        code, s3 = self.req("POST", "/session/open", {"handle": "tony", "proof": "demo-proof"})
        self.assertEqual(code, 200, s3)
        self.assertEqual(s3["workspace_id"], s1["workspace_id"])
        self.assertEqual([r["result_id"] for r in self.req("GET", "/results", token=s3["token"])[1]], [mine])
        self.assertEqual(self.req("POST", "/session/open", {"handle": "tony", "proof": "wrong"})[0], 401)


class Households(unittest.TestCase):
    def setUp(self):
        self.kit = kit()
        self.db = self.kit.db
        from decisionkit.core import household
        self.hh = household
        self.owner = self.kit.sign_in(self.kit.anonymous()["token"], "owner")["token"]
        self.member = self.kit.sign_in(self.kit.anonymous()["token"], "member")["token"]
        self.viewer = self.kit.sign_in(self.kit.anonymous()["token"], "viewer")["token"]
        self.outsider = self.kit.sign_in(self.kit.anonymous()["token"], "outsider")["token"]
        h = household.create(self.db, self.owner, "Home")
        self.hid = h["household_id"]
        self.assertIn("simulated", h["payment"])
        for tok, role in ((self.member, "member"), (self.viewer, "viewer")):
            code = household.invite(self.db, self.owner, self.hid, role)["code"]
            self.assertEqual(household.accept(self.db, tok, code)["role"], role)
        self.res = review(self.kit, self.owner, 1)

    def test_nothing_is_shared_by_default(self):
        with self.assertRaises(PermissionError):
            self.kit.result(self.member, self.res["result_id"])
        self.assertEqual(self.kit.results(self.member), [])

    def test_viewer_reads_but_cannot_correct_member_can(self):
        self.hh.share(self.db, self.owner, self.hid, result_id=self.res["result_id"])
        body = self.kit.result(self.viewer, self.res["result_id"])
        self.assertEqual(body["access"]["household_role"], "viewer")
        self.assertFalse(body["access"]["can_correct"])
        self.assertIsNone(body["dossier_id"])
        with self.assertRaises(PermissionError):
            self.kit.correct(self.viewer, self.res["result_id"], {"renewal_date": "2027-03-01"})
        out = self.kit.correct(self.member, self.res["result_id"], {"renewal_date": "2027-03-01"})
        self.assertEqual(out["replaced"], self.res["result_id"])
        # the corrected result stays shared with the household
        self.assertEqual(self.kit.result(self.viewer, out["result"]["result_id"])["access"]["household_role"], "viewer")
        self.assertEqual(controls.state(self.db, "capability:" + P), None)

    def test_removed_member_and_leaver_lose_access(self):
        self.hh.share(self.db, self.owner, self.hid, result_id=self.res["result_id"])
        self.kit.result(self.member, self.res["result_id"])
        self.hh.remove_member(self.db, self.owner, self.hid, "member")
        with self.assertRaises(PermissionError):
            self.kit.result(self.member, self.res["result_id"])
        with self.assertRaises(PermissionError):
            self.hh.view(self.db, self.member, self.hid)
        self.hh.leave(self.db, self.viewer, self.hid)
        with self.assertRaises(PermissionError):
            self.kit.result(self.viewer, self.res["result_id"])
        self.assertIsNone(controls.state(self.db, "capability:" + P))   # ordinary refusals never pause

    def test_cross_household_read_is_refused(self):
        other = self.hh.create(self.db, self.outsider, "Elsewhere")
        self.hh.share(self.db, self.owner, self.hid, result_id=self.res["result_id"])
        with self.assertRaises(PermissionError):
            self.kit.result(self.outsider, self.res["result_id"])
        with self.assertRaises(PermissionError):
            self.hh.view(self.db, self.outsider, self.hid)
        with self.assertRaises(PermissionError):           # cannot share into a household you are not in
            self.hh.share(self.db, self.outsider, self.hid, product=P)
        with self.assertRaises(PermissionError):           # cannot share another account's result into your household
            self.hh.share(self.db, self.outsider, other["household_id"], result_id=self.res["result_id"])

    def test_viewer_cannot_share_invite_or_add_todos(self):
        with self.assertRaises(PermissionError):
            self.hh.invite(self.db, self.viewer, self.hid, "member")
        with self.assertRaises(PermissionError):
            self.hh.add_todo(self.db, self.viewer, self.hid, "Take the box back")
        mine = review(self.kit, self.viewer)
        with self.assertRaises(PermissionError):
            self.hh.share(self.db, self.viewer, self.hid, result_id=mine["result_id"])

    def test_product_area_share_and_shared_todos(self):
        self.hh.share(self.db, self.owner, self.hid, product=P)
        later = review(self.kit, self.owner)
        ids = {r["result_id"] for r in self.kit.results(self.viewer)}
        self.assertEqual(ids, {self.res["result_id"], later["result_id"]})
        t = self.hh.add_todo(self.db, self.member, self.hid, "Take the box back", "by Friday")
        hh_todos = self.kit.todos(self.viewer)["household"]
        self.assertEqual(hh_todos[0]["household_id"], self.hid)
        titles = [x["title"] for x in hh_todos[0]["today"]]
        self.assertIn("Take the box back", titles)
        if P != "policybook":   # a Store Policy Book look-up makes no to-do of its own
            self.assertTrue(len(titles) > 1, "to-dos of results shared into the household are listed too")
        self.hh.complete_todo(self.db, self.member, self.hid, t["todo_id"])
        self.assertNotIn("Take the box back", [x["title"] for x in self.kit.todos(self.viewer)["household"][0]["today"]])

    def test_invite_code_is_single_use_and_revenue_is_sandbox(self):
        code = self.hh.invite(self.db, self.owner, self.hid, "viewer")["code"]
        self.hh.accept(self.db, self.outsider, code)
        late = self.kit.sign_in(self.kit.anonymous()["token"], "late")["token"]
        with self.assertRaises(PermissionError):
            self.hh.accept(self.db, late, code)
        report = ledger.contribution_report(self.db)
        self.assertEqual(report["transactions"], 1)
        row = report["rows"][0]
        self.assertTrue(row["sandbox"])
        self.assertEqual(row["revenue_usd_micros"], 4990000)
        self.assertEqual(row["contribution_usd_micros"], row["revenue_usd_micros"] - row["fees_usd_micros"]
                         - row["model_and_recognition_usd_micros"] - row["data_upkeep_usd_micros"]
                         - row["notification_and_support_usd_micros"])


class CrossAccountEgress(unittest.TestCase):
    """Injected fault: the ordinary check is bypassed, the egress guard still refuses and pauses (P12.4)."""

    def setUp(self):
        self.kit = kit()
        self.a = self.kit.sign_in(self.kit.anonymous()["token"], "alice")["token"]
        self.b = self.kit.sign_in(self.kit.anonymous()["token"], "bob")["token"]
        self.res = review(self.kit, self.a)

    def test_ordinary_403_does_not_pause(self):
        with self.assertRaises(PermissionError) as cm:
            self.kit.result(self.b, self.res["result_id"])
        self.assertNotIsInstance(cm.exception, CrossAccountRead)
        self.assertEqual(self.kit.db.query("SELECT * FROM switches"), [])

    def test_bypassed_access_check_pauses_and_resume_needs_every_step(self):
        self.kit._access = lambda session, row, action="read": "self"          # injected fault
        with self.assertRaises(CrossAccountRead):
            self.kit.result(self.b, self.res["result_id"])
        row = controls.state(self.kit.db, "capability:" + P)
        self.assertEqual((row["state"], row["reason"]), ("paused", "cross_account_read"))
        with self.assertRaises(controls.Paused):
            review(self.kit, self.a)
        with self.assertRaises(ValueError):
            controls.resume(self.kit.db, "capability:" + P, {"impact_review": "IR-1", "fix": "PR-2", "independent_retest": ""})
        del self.kit._access
        controls.resume(self.kit.db, "capability:" + P, {"impact_review": "IR-1", "fix": "PR-2", "independent_retest": "RT-3",
                                                              "user_correction": "not_needed: no other account saw the row"})
        self.assertIsNone(controls.state(self.kit.db, "capability:" + P))

    def test_leaking_row_source_is_caught_in_lists_and_search(self):
        leak = self.kit.db.query("SELECT * FROM results WHERE workspace_id=?", (self.kit.session(self.a)["workspace_id"],))
        self.kit._own_result_rows = lambda ws, product=None: leak                # injected fault in the list query
        with self.assertRaises(CrossAccountRead):
            self.kit.results(self.b)
        self.assertEqual(controls.state(self.kit.db, "capability:" + P)["reason"], "cross_account_read")


if __name__ == "__main__":
    unittest.main()
