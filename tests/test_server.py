"""The HTTP service end to end on a free local port: pages, the shared endpoints, product calls and error codes."""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import sample_call
from decisionkit import PRODUCTS, server
from decisionkit.core import dossier, handoff_file, loopback

PAGES = ["/", "/dossier/", "/household/", "/household/household.js", "/help.html", "/status.html",
         "/assets/app.js", "/assets/app.css", "/dossier/dossier.js"] + [f"/{p}/" for p in PRODUCTS]


class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kit, cls.platform = server.build(tempfile.mkdtemp(prefix="dk-http-"))
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(cls.kit, cls.platform))
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def req(self, method, path, body=None, token=None, purpose=None, idem=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.base + path, data=data, method=method)
        r.add_header("Content-Type", "application/json")
        if token:
            r.add_header("Authorization", "Bearer " + token)
        if purpose:
            r.add_header("X-Purpose", purpose)
        if idem:
            r.add_header("Idempotency-Key", idem)
        try:
            with loopback.urlopen(r, timeout=30) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                return resp.status, (json.loads(raw) if ctype.startswith("application/json") else raw.decode())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read() or b"{}")

    def signed(self, handle):
        _, anon = self.req("POST", "/api/session/anonymous", {})
        _, s = self.req("POST", "/api/session/sign-in", {"handle": handle}, token=anon["token"])
        return s["token"]

    def test_every_page_is_served_in_english(self):
        for p in PAGES:
            code, text = self.req("GET", p)
            self.assertEqual(code, 200, p)
            self.assertFalse(any("\u4e00" <= ch <= "\u9fff" for ch in text), p)

    def test_unknown_page_and_path_escape_are_404(self):
        self.assertEqual(self.req("GET", "/nope.html")[0], 404)
        self.assertEqual(self.req("GET", "/../decisionkit/server.py")[0], 404)

    def test_status_lists_versions_and_simulated_parts(self):
        code, st = self.req("GET", "/api/status")
        self.assertEqual(code, 200)
        self.assertIn("app_version", st)
        self.assertIn("rule_versions", st)
        self.assertTrue(st.get("simulated"))

    def test_product_call_with_purpose_and_replay(self):
        tok = self.signed("http-a")
        m, p, body, purpose = sample_call.request(0)
        other_body = sample_call.request(1)[2]
        c1, r1 = self.req(m, "/api" + p, body, token=tok, purpose=purpose, idem="h1")
        c2, r2 = self.req(m, "/api" + p, body, token=tok, purpose=purpose, idem="h1")
        self.assertEqual((c1, c2), (200, 200))
        self.assertEqual(r1["result_id"], r2["result_id"])
        c3, e3 = self.req(m, "/api" + p, other_body, token=tok, purpose=purpose, idem="h1")
        self.assertEqual((c3, e3["error"]), (409, "conflict"))
        code, got = self.req("GET", "/api/results/" + r1["result_id"], token=tok)
        self.assertEqual(code, 200)
        other = self.signed("http-b")
        code, err = self.req("GET", "/api/results/" + r1["result_id"], token=other)
        self.assertEqual((code, err["error"]), (403, "forbidden"))

    def test_error_codes(self):
        tok = self.signed("http-c")
        m, p, body, _ = sample_call.request(0)
        self.assertEqual(self.req(m, "/api" + p, body, token=tok, purpose="wrong")[0], 400)
        self.assertEqual(self.req("GET", "/api/results", token="not-a-token")[0], 401)
        # a missing result and someone else's result answer the same, so ids cannot be probed
        self.assertEqual(self.req("GET", "/api/results/res_missing", token=tok)[0], 403)
        self.assertEqual(self.req("GET", "/api/dossiers/dos_missing", token=tok)[0] in (403, 404), True)
        self.assertEqual(self.req("POST", "/api/nowhere", {}, token=tok)[0], 404)

    def test_dossiers_and_links_over_http(self):
        tok = self.signed("http-d")
        _, d = self.req("POST", "/api/dossiers", {"title": "Coffee machine"}, token=tok)
        P = sample_call.PRODUCT
        out = [(f, t) for (f, t) in dossier.HANDOFF_FIELDS if f == P]
        if out:                                   # this tool's own result, handed on
            m, p, body, purpose = sample_call.request(0)
            _, res = self.req(m, "/api" + p, body, token=tok, purpose=purpose)
            frm, to = out[0]
            values = {k: sample_call._VALUES[k] for k in dossier.HANDOFF_FIELDS[(frm, to)]}
            _, prop = self.req("POST", "/api/links/propose", {"result_id": res["result_id"], "to_product": to,
                                                              "values": values, "dossier_id": d["dossier_id"]}, token=tok)
        else:                                     # a tool that hands nothing on takes a hand-off file in
            frm = [f for (f, t) in dossier.HANDOFF_FIELDS if t == P][0]
            doc = handoff_file.build(frm, P, {k: sample_call._VALUES[k] for k in dossier.HANDOFF_FIELDS[(frm, P)]}, "Coffee machine")
            code, prop = self.req("POST", "/api/handoffs/import", {"file": doc}, token=tok)
            self.assertEqual(code, 200)
        _, lst = self.req("GET", "/api/dossiers", token=tok)
        self.assertEqual(len(lst["pending_links"]), 1)
        code, dec = self.req("POST", f"/api/links/{prop['handoff_id']}/accept", {}, token=tok)
        self.assertEqual((code, dec["state"]), (200, "accepted"))
        code, view = self.req("GET", "/api/dossiers/" + d["dossier_id"], token=tok)
        self.assertEqual(code, 200)

    def test_support_requests_are_kept_per_workspace(self):
        tok = self.signed("http-e")
        code, out = self.req("POST", "/api/support", {"topic": "wrong_result", "message": "The deadline looks one day early."}, token=tok)
        self.assertEqual(code, 200)
        self.assertTrue(out.get("reference"))
        _, lst = self.req("GET", "/api/support", token=tok)
        self.assertEqual(len(lst["requests"]), 1)
        _, other = self.req("GET", "/api/support", token=self.signed("http-f"))
        self.assertEqual(other["requests"], [])
        self.assertEqual(self.req("POST", "/api/support", {"topic": "free_money", "message": "x"}, token=tok)[0], 400)

    def test_delete_everything_needs_the_exact_words(self):
        tok = self.signed("http-g")
        m, p, body, purpose = sample_call.request(0)
        self.req(m, "/api" + p, body, token=tok, purpose=purpose)
        self.assertEqual(self.req("POST", "/api/me/delete", {"confirm": "yes"}, token=tok)[0], 400)
        code, out = self.req("POST", "/api/me/delete", {"confirm": "delete everything"}, token=tok)
        self.assertEqual(code, 200)


if __name__ == "__main__":
    unittest.main()
