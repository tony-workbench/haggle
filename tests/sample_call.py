"""One saving call of the tool this repository runs, for the shared platform tests (accounts, households, egress,
switches, HTTP). The platform is the same in every repository; these calls give it real product results."""
from decisionkit import PRODUCTS
from decisionkit import sample_calls

PRODUCT = "fineprint" if "fineprint" in PRODUCTS else PRODUCTS[0]


def request(n: int = 0):
    """(method, path, payload, purpose) of the n-th sample call."""
    return sample_calls.request(PRODUCT, n)


def save(kit, token, n: int = 0) -> dict:
    method, path, payload, purpose = request(n)
    return kit.call(token, method, path, payload, purpose=purpose)


def requests_for_every_installed_tool():
    """Both sample calls of every tool installed here, for checks that must cover each installed tool."""
    return sample_calls.installed_requests()


def local_result(kit, ws, product, data=None):
    """A stored result row of `product` in workspace `ws`, as an imported hand-off file stores one."""
    import json
    from decisionkit.core.ids import new_id, now_iso
    rid = new_id("res")
    body = {"result_id": rid, "product": product, "status": "complete",
            "data": data or {"item_title": "Brewlane CM-4410 coffee machine"}}
    with kit.db.tx() as c:
        c.execute("INSERT INTO results VALUES (?,?,?,?,?,?,?,?,?,?,0,NULL,0,NULL,?)",
                  (rid, ws, product, "complete", "test", now_iso(), "d", "{}", json.dumps(body), None, 0))
    return rid


_VALUES = {"seller_id": "harbor-pine", "seller_name": "Harbor & Pine", "item_title": "Brewlane CM-4410 coffee machine",
           "quote_version": "v3", "contract_ref": "C-1", "final_total": "189.00", "order_date": "2026-11-20",
           "channel": "online", "merchant_id": "loop-market", "document_ref": "doc-1", "renewal_clause_page": "4",
           "cancel_notice_days": "30", "document_version": "1", "notice_method": "email", "policy_version": "2026-09-01",
           "brand": "Brewlane", "model": "CM-4410", "product_name": "Coffee machine"}


def link_source(kit, token):
    """(result_id, to_product, candidate values) for a hand-off pair that works in this repository: one of this
    tool's own results handed on, or, for a tool that hands nothing on, a stored result handed to it."""
    from decisionkit.core.dossier import HANDOFF_FIELDS
    ws = kit.session(token)["workspace_id"]
    out = [(f, t) for (f, t) in HANDOFF_FIELDS if f == PRODUCT]
    if out:
        rid = save(kit, token, 0)["result_id"]
        frm, to = out[0]
    else:
        frm, to = [(f, t) for (f, t) in HANDOFF_FIELDS if t == PRODUCT][0]
        rid = local_result(kit, ws, frm)
    values = {k: _VALUES[k] for k in HANDOFF_FIELDS[(frm, to)]}
    return rid, frm, to, values


def no_pair_target(from_product):
    from decisionkit.core.dossier import HANDOFF_FIELDS
    for p in ("haggle", "recallcheck", "fineprint", "policybook", "returnby"):
        if (from_product, p) not in HANDOFF_FIELDS and p != from_product:
            return p


def needs(*products):
    """Skip a check that needs several tools in one database. It runs in the toolkit, where all five are installed;
    in a single-tool repository the same hand-off is checked through a hand-off file (tests/test_handoff_file.py)."""
    import unittest
    from decisionkit import installed
    return unittest.skipUnless(all(installed(p) for p in products),
                               "needs " + " + ".join(products) + " in one database: runs in the combined toolkit")
