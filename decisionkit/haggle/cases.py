"""Haggle's part of the linked cases (plan p.1 and p.8), callable by the integrator.

case_a_step01(kit, token): Haggle blocks the $33 quote; the seller offers $29 all-in; the buyer keeps the
$30 budget and asks for the service terms (proposed hand-off to Fine Print, nothing passes until confirmed).
case_a_step02_haggle(kit, token): the seller's version with the renewal removed is checked; the buyer verifies
the new quote and pays on their own (advice-only approval; Haggle submits nothing).

Every step lists the fields passed, the user's decision and the ways to pause, add evidence or leave.
"""
from __future__ import annotations

from . import samples

USER_OPTIONS = {
    "pause": "POST /haggle/stop stops buying; approvals are revoked and nothing is submitted",
    "add_evidence": "send a new quote version, a trial result (POST /haggle/verify) or a correction",
    "leave": "POST /me/delete deletes the workspace; nothing is kept",
}


def _call(kit, token, path, purpose, payload):
    return kit.call(token, "POST", path, payload, purpose=purpose)


def case_a_step01(kit, token: str) -> dict:
    first = _call(kit, token, "/quotes/evaluate", "evaluate_quote", samples.evaluate_payload(1))
    second = _call(kit, token, "/quotes/evaluate", "evaluate_quote", samples.evaluate_payload(2))
    ask = _call(kit, token, "/haggle/decide", "decide_quote",
                {"evaluation_id": second["result_id"], "decision": "ask_terms", "reason": "need to see whether the service renews"})
    d1, d2 = first["data"], second["data"]
    # The buyer confirms the proposed link; only the listed fields pass to Fine Print.
    linked = kit.decide_link(token, ask["data"]["handoff"]["handoff_id"], True)
    return {
        "step": "01", "product": "haggle", "title": "Haggle blocks the $33 quote",
        "app_result": f"Blocked {d1['total']['display']} (over by {d1['over_by']['display']}); seller's version 2 is "
                      f"{d2['total']['display']} all-in, within the {d2['budget']['display']} budget, renewal not stated.",
        "user_decision": f"Keep the {d1['budget']['display']} budget and ask for the service terms.",
        "results": {"quote_v1": first["result_id"], "quote_v2": second["result_id"], "ask_terms": ask["result_id"]},
        "status": {"quote_v1": first["status"], "quote_v2": second["status"], "ask_terms": ask["status"]},
        "totals_minor": {"quote_v1": d1["total_minor"], "quote_v2": d2["total_minor"], "budget": d1["budget"]["minor"]},
        "budget_changed": d1["budget"] != d2["budget"],
        "handoff": ask["data"]["handoff"],
        "fields_proposed": ask["data"]["handoff"]["fields"],
        "link_confirmed_by_user": linked["state"] == "accepted",
        "fields_passed": linked["fields"],
        "user_can": USER_OPTIONS,
    }


def case_a_step02_haggle(kit, token: str) -> dict:
    third = _call(kit, token, "/quotes/evaluate", "evaluate_quote", samples.evaluate_payload(3))
    out = {"step": "02", "product": "haggle", "quote_v3": third["result_id"], "status": third["status"],
           "approvable": third["data"]["approvable"], "total_minor": third["data"]["total_minor"],
           "user_decision": "Verify the new quote and contract version, then pay on their own.", "user_can": USER_OPTIONS}
    if third["data"]["approvable"] and kit.session(token)["signed_in"]:
        appr = _call(kit, token, "/haggle/approve", "approve_quote", {"evaluation_id": third["result_id"], "confirm": True})
        out["approval"] = {"result_id": appr["result_id"], "status": appr["status"], "submittable": appr["data"]["approval"]["submittable"]}
    return out
