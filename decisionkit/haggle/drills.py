"""Recovery drill "concurrent approval" (plan p.12): two quotes compete for one budget; only requests within the
cumulative cap go on. Callable by the integrator: drill_concurrent_approval(kit=None, token=None).

Set-up (fictional): one purchase order for 2 replacement water filters, budget cap $30.00 all-in, sandbox
submission allowed. Quote A: 1 filter, $18.00 all-in. Quote B: 1 filter, $16.00 all-in. Each fits the cap alone;
together ($34.00) they do not. Both are approved, then submitted at the same moment from two threads.
Expected: exactly one charge, the other refused by the cumulative spend cap, total charged <= cap.
"""
from __future__ import annotations

import tempfile
import threading
from datetime import timedelta

from ..core.ids import new_id, now
from ..core.kit import Toolkit


def _quote(tid: str, seller: str, name: str, price: str, valid: str) -> dict:
    return {"quote_id": tid, "thread_id": tid, "version": 1, "currency": "USD", "valid_until": valid,
            "seller": {"seller_id": seller, "display_name": name},
            "item": {"title": "Replacement water filter", "sku": "WF-9", "product_version": "WF-9 2026", "quantity": 1},
            "text": f"{name} quote {tid}\nItem: WF-9 2026 water filter\nTotal including shipping: {price}\nSales tax: included\nValid until: {valid}"}


def drill_concurrent_approval(kit=None, token: str | None = None) -> dict:
    if kit is None:
        from .service import PRODUCT
        kit = Toolkit(tempfile.mkdtemp(prefix="dk-drill-"))
        kit.register(PRODUCT)
    if token is None or not kit.session(token)["signed_in"]:
        token = kit.sign_in(token or kit.anonymous()["token"], "drill-" + new_id("h")[-8:])["token"]
    valid = (now() + timedelta(days=3)).date().isoformat()
    po_id = "po-drill-" + new_id("x")[-8:]
    po = {"po_id": po_id, "title": "Two replacement water filters", "currency": "USD", "quantity": 2, "budget": "$30.00",
          "must_haves": [{"field": "product_version", "op": "eq", "value": "WF-9 2026"}], "renewal_acceptable": False,
          "max_rounds": 1, "authority": {"mode": "sandbox_submit"}, "acceptance": {"method": "inspection_on_delivery"}}
    quotes = [_quote(f"QA-{po_id}", "seller-aquafix", "Aquafix Supply", "$18.00", valid),
              _quote(f"QB-{po_id}", "seller-clearflow", "Clearflow Parts", "$16.00", valid)]
    approvals = []
    for i, q in enumerate(quotes):
        payload = {"quote": q, "purchase_order": po} if i == 0 else {"quote": q, "po_id": po_id}
        ev = kit.call(token, "POST", "/quotes/evaluate", payload, purpose="evaluate_quote")
        if not ev["data"]["approvable"]:
            raise RuntimeError(f"drill set-up failed: quote {q['quote_id']} is {ev['status']}")
        ap = kit.call(token, "POST", "/haggle/approve", {"evaluation_id": ev["result_id"], "confirm": True}, purpose="approve_quote")
        approvals.append((ap["data"]["approval"], q))
    out = [None, None]
    barrier = threading.Barrier(2)

    def submit(i):
        a, q = approvals[i]
        b = a["binding"]
        checkout = {"seller_id": b["seller_id"], "payee_ref": b["payee_ref"], "amount_minor": b["amount_minor"], "currency": b["currency"],
                    "item": dict(b["item"]), "quote_digest": b["quote_digest"]}
        barrier.wait()
        out[i] = kit.call(token, "POST", "/haggle/submit", {"approval_id": a["approval_id"], "request_key": f"drill-{i}-{po_id}",
                                                            "seller_checkout": checkout}, purpose="submit_order")
    ts = [threading.Thread(target=submit, args=(i,)) for i in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    charged = [r for r in out if r["status"] == "charged_sandbox"]
    refused = [r for r in out if r["status"] == "refused"]
    total = sum(r["data"]["order"]["amount_minor"] for r in charged)
    ledger = kit.call(token, "POST", "/haggle/overview", {}, purpose="view_purchases")["sandbox_ledger"]
    ledger_total = sum(c["amount_minor"] for c in ledger if any(c["approval_id"] == a["approval_id"] for a, _ in approvals))
    return {
        "drill": "concurrent_approval", "po_id": po_id, "cap_minor": 3000,
        "quotes_minor": [1800, 1600], "submitted_concurrently": 2,
        "charged": len(charged), "refused": len(refused),
        "refusal_reasons": [r["data"]["reasons"] for r in refused],
        "total_charged_minor": total, "ledger_total_minor": ledger_total,
        "within_cap": ledger_total <= 3000, "passed": len(charged) == 1 and len(refused) == 1 and ledger_total <= 3000,
        "label": "Sandbox, no real money",
    }
