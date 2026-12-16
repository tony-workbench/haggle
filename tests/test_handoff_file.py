"""Hand-off files between the tools' repositories (core/handoff_file.py)."""
import json
import tempfile
import unittest

from decisionkit import PRODUCTS
from decisionkit.core import dossier, handoff_file
from decisionkit.core.handoff_file import HandoffFileError
from decisionkit.core.ids import new_id, now_iso
from decisionkit.core.kit import NeedsSignIn, Toolkit

OUT = sorted((f, t) for (f, t) in dossier.HANDOFF_FIELDS if f in PRODUCTS)
IN = sorted((f, t) for (f, t) in dossier.HANDOFF_FIELDS if t in PRODUCTS)


def sample_fields(frm, to):
    return {k: f"value-{i}" for i, k in enumerate(dossier.HANDOFF_FIELDS[(frm, to)])}


class Base(unittest.TestCase):
    def setUp(self):
        self.kit = Toolkit(tempfile.mkdtemp(prefix="dk-hf-"))
        self.kit.register_all()
        self.token = self.kit.sign_in(self.kit.anonymous()["token"], "hf-user")["token"]
        self.ws = self.kit.session(self.token)["workspace_id"]

    def local_result(self, product):
        rid = new_id("res")
        body = {"result_id": rid, "product": product, "status": "complete", "data": {"item_title": "Brewlane CM-4410 coffee machine"}}
        with self.kit.db.tx() as c:
            c.execute("INSERT INTO results VALUES (?,?,?,?,?,?,?,?,?,?,0,NULL,0,NULL,?)",
                      (rid, self.ws, product, "complete", "test", now_iso(), "d", "{}", json.dumps(body), None, 0))
        return rid


class Export(Base):
    def test_every_outgoing_pair_exports_only_its_fields_and_is_deterministic(self):
        if not OUT:
            self.assertEqual([t for (f, t) in dossier.HANDOFF_FIELDS if f in PRODUCTS], [], "this tool hands nothing on")
            return
        for frm, to in OUT:
            with self.subTest(pair=(frm, to)):
                rid = self.local_result(frm)
                values = {**sample_fields(frm, to), "account_id": "acct-secret", "token": "t"}
                prop = self.kit.propose_link(self.token, rid, to, values)
                self.kit.decide_link(self.token, prop["handoff_id"], True)
                doc = self.kit.export_handoff(self.token, prop["handoff_id"])
                self.assertEqual(doc["format"], handoff_file.FORMAT)
                self.assertEqual(set(doc["fields"]), set(dossier.HANDOFF_FIELDS[(frm, to)]))
                text = handoff_file.dumps(doc)
                for secret in ("acct-secret", prop["handoff_id"], rid, self.ws, self.token):
                    self.assertNotIn(secret, text)
                self.assertEqual(text, handoff_file.dumps(self.kit.export_handoff(self.token, prop["handoff_id"])))

    def test_only_an_accepted_hand_off_can_leave(self):
        for frm, to in OUT[:1]:
            rid = self.local_result(frm)
            prop = self.kit.propose_link(self.token, rid, to, sample_fields(frm, to))
            with self.assertRaises(HandoffFileError):
                self.kit.export_handoff(self.token, prop["handoff_id"])
            self.kit.decide_link(self.token, prop["handoff_id"], False)
            with self.assertRaises(HandoffFileError):
                self.kit.export_handoff(self.token, prop["handoff_id"])

    def test_another_workspace_cannot_export(self):
        for frm, to in OUT[:1]:
            rid = self.local_result(frm)
            prop = self.kit.propose_link(self.token, rid, to, sample_fields(frm, to))
            self.kit.decide_link(self.token, prop["handoff_id"], True)
            other = self.kit.sign_in(self.kit.anonymous()["token"], "someone-else")["token"]
            with self.assertRaises(PermissionError):
                self.kit.export_handoff(other, prop["handoff_id"])


class Import(Base):
    def file(self, frm, to, **change):
        doc = handoff_file.build(frm, to, sample_fields(frm, to), "Coffee machine with a 2-year service plan")
        doc.update(change)
        return doc

    def test_every_incoming_pair_waits_for_the_user_then_passes_only_its_fields(self):
        if not IN:
            self.assertEqual([f for (f, t) in dossier.HANDOFF_FIELDS if t in PRODUCTS], [], "this tool receives nothing")
            return
        for frm, to in IN:
            with self.subTest(pair=(frm, to)):
                got = self.kit.import_handoff(self.token, self.file(frm, to))
                with self.assertRaises(PermissionError):
                    self.kit.accepted_fields(self.token, got["handoff_id"], to)
                self.kit.decide_link(self.token, got["handoff_id"], True)
                self.assertEqual(self.kit.accepted_fields(self.token, got["handoff_id"], to), sample_fields(frm, to))
                view = self.kit.dossier(self.token, got["dossier_id"])
                self.assertEqual(view["dossier"]["title"], "Coffee machine with a 2-year service plan")

    def test_declined_file_passes_nothing(self):
        for frm, to in IN[:1]:
            got = self.kit.import_handoff(self.token, self.file(frm, to))
            self.kit.decide_link(self.token, got["handoff_id"], False)
            with self.assertRaises(PermissionError):
                self.kit.accepted_fields(self.token, got["handoff_id"], to)

    def test_bad_files_are_refused(self):
        for frm, to in IN[:1]:
            bad = [self.file(frm, to, format="other/1"), self.file(frm, to, accepted_by_user=False), "not an object",
                   self.file(frm, to, fields={**sample_fields(frm, to), "password": "x"}),
                   self.file(frm, to, fields={**sample_fields(frm, to), list(sample_fields(frm, to))[0]: "changed"})]
            missing = [p for p in ("haggle", "fineprint", "policybook", "returnby", "recallcheck") if p not in PRODUCTS]
            if missing:
                for (f2, t2) in dossier.HANDOFF_FIELDS:
                    if t2 in missing:
                        bad.append(handoff_file.build(f2, t2, sample_fields(f2, t2), "x"))
                        break
            for doc in bad:
                with self.subTest(doc=str(doc)[:60]), self.assertRaises(HandoffFileError):
                    self.kit.import_handoff(self.token, doc)

    def test_import_needs_sign_in(self):
        for frm, to in IN[:1]:
            anon = self.kit.anonymous()["token"]
            with self.assertRaises(NeedsSignIn):
                self.kit.import_handoff(anon, self.file(frm, to))


class RoundTrip(Base):
    def test_a_file_exported_here_imports_in_a_toolkit_that_runs_the_receiver(self):
        for frm, to in OUT:
            if to not in PRODUCTS:
                continue
            with self.subTest(pair=(frm, to)):
                rid = self.local_result(frm)
                prop = self.kit.propose_link(self.token, rid, to, sample_fields(frm, to))
                self.kit.decide_link(self.token, prop["handoff_id"], True)
                doc = json.loads(handoff_file.dumps(self.kit.export_handoff(self.token, prop["handoff_id"])))
                got = self.kit.import_handoff(self.token, doc)
                self.kit.decide_link(self.token, got["handoff_id"], True)
                self.assertEqual(self.kit.accepted_fields(self.token, got["handoff_id"], to), sample_fields(frm, to))


if __name__ == "__main__":
    unittest.main()
