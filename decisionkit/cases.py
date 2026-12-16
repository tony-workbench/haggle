"""The linked cases from the plan (page 8), run end to end on one toolkit.

Case A: a coffee machine with a service plan, bought from an independent seller on a fictional resale
platform. Five hand-offs; each one lists the fields it passes and the user's decision, and every step
lets the user pause, add evidence or leave. Case B: a gym contract on its own. Interruption: the policy
data service is down at step 3.

Each step runs only when its tool is installed. A step whose tool is installed but whose sender is not (a
single-tool repository) takes the sender's accepted hand-off from the committed file in `handoffs/`, imports
it and the user accepts it again before anything passes. A step that hands a record on exports the accepted
hand-off and compares it byte for byte with the committed file, so the five repositories chain exactly as the
toolkit does.

All merchants, sellers, amounts, notices and policies are fictional, and the parts listed in
decisionkit.SIMULATED for the tools installed here are simulated. Run it with `python3 -m decisionkit demo`.
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path

from . import installed, simulated_sentence
from .core import handoff_file, reminders
from .core.kit import Toolkit

USER_CAN = ["pause", "add evidence", "leave"]
ORDER_DATE = "2026-11-27"
HANDOFFS = Path(__file__).resolve().parent.parent / "handoffs"
CASE_A_FILES = {"01": "case-a-01-haggle-to-fineprint.json", "02": "case-a-02-haggle-to-policybook.json",
                "03": "case-a-03-policybook-to-returnby.json", "04": "case-a-04-returnby-to-recallcheck.json"}


def _export(kit, token, handoff_id: str, step: str) -> dict:
    """Write out the accepted hand-off and compare it with the committed file the next tool's repository reads."""
    text = handoff_file.dumps(kit.export_handoff(token, handoff_id))
    committed = HANDOFFS / CASE_A_FILES[step]
    return {"file": "handoffs/" + CASE_A_FILES[step], "bytes": len(text.encode()),
            "matches_committed_file": committed.read_text(encoding="utf-8") == text if committed.exists() else None}


def _import(kit, token, dossier_id: str, step: str) -> dict:
    """The sender is not installed here: read its committed hand-off file; the user accepts it again before it passes."""
    doc = json.loads((HANDOFFS / CASE_A_FILES[step]).read_text(encoding="utf-8"))
    imp = kit.import_handoff(token, doc, dossier_id)
    dec = kit.decide_link(token, imp["handoff_id"], True)
    return {"from_result": imp["imported_result_id"], "to_product": imp["to_product"], "handoff_id": imp["handoff_id"],
            "fields_proposed": imp["fields"], "user_accepted": dec["state"] == "accepted",
            "fields_passed": dec.get("fields", {}) if dec["state"] == "accepted" else {},
            "from_file": "handoffs/" + CASE_A_FILES[step]}


def _kit(kit: Toolkit | None) -> Toolkit:
    if kit is not None:
        return kit
    k = Toolkit(tempfile.mkdtemp(prefix="dk-cases-"))
    k.register_all()
    return k


def _user(kit: Toolkit, handle: str) -> str:
    return kit.sign_in(kit.anonymous()["token"], handle)["token"]


def _handoff(kit, token, dossier_id, result_id, to_product, values, accept=True) -> dict:
    """Propose a hand-off with the listed fields only, then record the user's decision."""
    prop = kit.propose_link(token, result_id, to_product, values, dossier_id)
    dec = kit.decide_link(token, prop["handoff_id"], accept)
    return {"from_result": result_id, "to_product": to_product, "handoff_id": prop["handoff_id"], "fields_proposed": prop["fields"],
            "user_accepted": dec["state"] == "accepted", "fields_passed": dec.get("fields", {}) if dec["state"] == "accepted" else {}}


def label_fields(item_title: str) -> dict:
    """Brand, model and product name from an order line such as "Brewlane CM-4410 coffee machine with 2-year service
    plan": the identifiers Recall Check reads from a Return By hand-off (brand, model, product_name)."""
    m = re.match(r"\s*([A-Z][A-Za-z]+)\s+([A-Z]{1,5}-?\d[\w-]*)\s+(.+)", item_title or "")
    if not m:
        return {}
    name = re.split(r"\s+(with|for|in|-)\s+", m.group(3).strip())[0].strip()
    return {"brand": m.group(1), "model": m.group(2), "product_name": name}


def case_a(kit: Toolkit | None = None, token: str | None = None) -> dict:
    kit = _kit(kit)
    token = token or _user(kit, "case-a")
    dossier_id = kit.new_dossier(token, "Coffee machine with a 2-year service plan")
    steps, files_out, files_in = [], [], []
    s1 = h2 = h3 = h4 = None

    # 01 Haggle: the $33 quote is blocked; the seller's $29 all-in version fits; the user asks for the service terms.
    if installed("haggle"):
        from .haggle import cases as hg_cases
        s1 = hg_cases.case_a_step01(kit, token)
        for role, rid in (("quote", s1["results"]["quote_v1"]), ("quote", s1["results"]["quote_v2"]), ("quote", s1["results"]["ask_terms"])):
            kit.attach(token, dossier_id, rid, role)
        files_out.append(_export(kit, token, s1["handoff"]["handoff_id"], "01"))
        steps.append({"step": "01", "product": "haggle", "app_result": s1["app_result"], "user_decision": s1["user_decision"],
                      "handoff": {"to_product": "fineprint", "fields_proposed": s1["fields_proposed"],
                                  "user_accepted": s1["link_confirmed_by_user"], "fields_passed": s1["fields_passed"]},
                      "status": s1["status"], "user_can": USER_CAN})

    # 02 Fine Print: renewal clause found; the seller's revised version removes it; the two versions are compared.
    #    Haggle: the revised quote (v3) and its hand-off to Policy Book.
    step2 = None
    if installed("fineprint"):
        from .fineprint import cases as fp_cases
        if s1 is not None:
            f1 = s1["fields_passed"]
        else:
            h1 = _import(kit, token, dossier_id, "01")
            files_in.append(h1["from_file"])
            f1 = h1["fields_passed"]
        s2 = fp_cases.case_a_step02(kit, token, handoff_fields=f1)
        kit.attach(token, dossier_id, s2["review_result_id"], "terms")
        kit.attach(token, dossier_id, s2["compare_result_id"], "terms")
        step2 = {"step": "02", "product": "fineprint",
                 "app_result": f"Renewal clause found on page {s2['renewal_page']}; revised version removes it: {s2['renewal_removed_in_revised']}.",
                 "user_decision": "Verify the new quote and the contract version, then pay on their own.",
                 "renewal_quote": s2["renewal_quote"], "changes": s2["changes"], "fields_received": f1, "user_can": USER_CAN}
    if installed("haggle"):
        s2h = hg_cases.case_a_step02_haggle(kit, token)
        kit.attach(token, dossier_id, s2h["quote_v3"], "quote")
        h2 = _handoff(kit, token, dossier_id, s2h["quote_v3"], "policybook",
                      {"merchant_id": "loop-market", "channel": "online", "order_date": ORDER_DATE})
        files_out.append(_export(kit, token, h2["handoff_id"], "02"))
        part = {"quote_v3_status": s2h["status"], "approval": s2h.get("approval"), "handoff": h2}
        if step2 is not None:
            step2.update(part)
        else:
            step2 = {"step": "02", "product": "haggle", "app_result": "Revised quote v3 within budget; its store details go to Policy Book.",
                     "user_decision": "Verify the new quote and the contract version, then pay on their own.", **part, "user_can": USER_CAN}
    if step2 is not None:
        steps.append(step2)

    # 03 Policy Book: first-party and third-party scopes are separate; the third-party policy lacks a start event.
    if installed("policybook"):
        if h2 is None:
            h2 = _import(kit, token, dossier_id, "02")
            files_in.append(h2["from_file"])
        f3 = h2["fields_passed"]
        look = kit.call(token, "GET", "/policies", {"merchant": f3["merchant_id"], "channel": f3["channel"], "seller": "third_party",
                                                    "date": f3["order_date"]}, purpose="look_up_policy")
        first_party = kit.call(token, "GET", "/policies", {"merchant": f3["merchant_id"], "channel": f3["channel"], "seller": "first_party",
                                                           "date": f3["order_date"]}, purpose="look_up_policy")
        from .shared.case_a import CASE_A_SELLER_NOTE
        note = kit.call(token, "POST", "/policies/seller-note", {"merchant": f3["merchant_id"], "channel": f3["channel"], "date": f3["order_date"],
                                                                "note_text": CASE_A_SELLER_NOTE, "order_ref": "LM-55102"},
                        purpose="apply_seller_note")
        for r in (look, note):
            kit.attach(token, dossier_id, r["result_id"], "policy")
        h3 = _handoff(kit, token, dossier_id, look["result_id"], "returnby",
                      {"merchant_id": f3["merchant_id"], "policy_version": look["data"]["record_version"], "channel": f3["channel"]})
        files_out.append(_export(kit, token, h3["handoff_id"], "03"))
        steps.append({"step": "03", "product": "policybook",
                      "app_result": "First-party and third-party terms are separate; the third-party policy still lacks a start event.",
                      "first_party_scope": first_party["data"].get("channel_scope"), "third_party_scope": look["data"].get("channel_scope"),
                      "third_party_status": look["status"], "still_missing": [m["field"] for m in look["missing"]],
                      "user_decision": "Provide the seller's order-specific return note.", "seller_note_status": note["status"],
                      "fields_received": f3, "handoff": h3, "user_can": USER_CAN})

    # 04 Return By: request within 15 days counted from the day after receipt; evidence and deadline kept; reminder on.
    if installed("returnby"):
        from .returnby import cases as rb_cases
        if h3 is None:
            h3 = _import(kit, token, dossier_id, "03")
            files_in.append(h3["from_file"])
        s4 = rb_cases.case_a_step04(kit, token, handoff=h3["fields_passed"], handoff_id=h3["handoff_id"])
        kit.attach(token, dossier_id, s4["result"]["result_id"], "order")
        fields4 = {**s4["fields_for_recall_check"], **label_fields(s4["fields_for_recall_check"].get("item_title", ""))}
        h4 = _handoff(kit, token, dossier_id, s4["result"]["result_id"], "recallcheck", fields4)
        files_out.append(_export(kit, token, h4["handoff_id"], "04"))
        steps.append({"step": "04", "product": "returnby",
                      "app_result": f"{s4['deadline']['final_action'].capitalize()} by {s4['deadline']['last_date']} ({s4['deadline']['label']}).",
                      "deadline": s4["deadline"], "evidence_kept": s4["evidence_kept"], "reminder_on": s4["reminder_on"],
                      "handoff_used": s4["result"]["data"].get("handoff", {}).get("used"),
                      "user_decision": "Turn on the reminder; not decided whether to return.", "handoff": h4, "user_can": USER_CAN})

    # 05 Recall Check: a notice for the same model; the lot is unreadable; after a retake the official information is listed.
    if installed("recallcheck"):
        from .recallcheck import cases as rc_cases
        if h4 is None:
            h4 = _import(kit, token, dossier_id, "04")
            files_in.append(h4["from_file"])
        s5 = rc_cases.case_a_step05(kit, token, handoff=h4["fields_passed"], handoff_id=h4["handoff_id"], follow_remedy=True)
        kit.attach(token, dossier_id, s5["steps"][-1]["result_id"], "item")
        steps.append({"step": "05", "product": "recallcheck", "steps": [{k: v for k, v in st.items() if k != "changes"} for st in s5["steps"]],
                      "final_status": s5["final_status"], "official_information": s5["official_information"],
                      "remedy_todo": s5["remedy_todo"], "fields_received": s5["fields_passed"],
                      "user_decision": "Follow the official remedy; track the merchant return separately.", "user_can": USER_CAN})

    view = kit.dossier(token, dossier_id)
    return {"case": "A", "dossier_id": dossier_id, "steps": steps, "dossier_items": len(view.get("items", [])),
            "handoffs": len(view.get("handoffs", [])), "handoff_files_written": files_out, "handoff_files_read": files_in,
            "fictional": True,
            "simulated": simulated_sentence() + " Every merchant, seller, notice and amount is fictional."}


def case_b(kit: Toolkit | None = None, token: str | None = None) -> dict:
    if not installed("fineprint"):
        return {"case": "B", "applies": False, "why": "Case B is a gym contract on its own; it runs in Fine Print."}
    from .fineprint import cases as fp_cases
    kit = _kit(kit)
    token = token or _user(kit, "case-b")
    out = fp_cases.case_b(kit, token, anniversary="2027-06-15", confirm=True,
                          subscription_record={"service_name": "Northfield Fitness membership", "billing_cycle": "monthly"},
                          consent=True, accept_link=True, notice_text="Written cancellation notice sent by letter.")
    card = out["cancellation_card"]
    link = out.get("link", {}).get("decision", {}).get("link", {})
    return {"case": "B", "applies": True, "cancellation_quote": card["quote"], "page": card["page"], "asks": out["asks"],
            "anniversary_added": "2027-06-15", "rules_only_rerun": out["correction"]["rules_only_rerun"],
            "reminder_status": out["reminder"]["data"]["reminder"]["status"], "calendar_file": "BEGIN:VEVENT" in out["reminder"]["data"]["ics"],
            "link_fields": out.get("link", {}).get("proposal", {}).get("fields"), "contract_version_kept": link.get("contract_version_kept"),
            "notice_proofs": len(out.get("link", {}).get("notice_proof", {}).get("link", {}).get("notice_proofs", [])),
            "user_decisions": ["add the anniversary", "confirm the reminder", "consent to link the subscription record"]}


def interruption(kit: Toolkit | None = None, token: str | None = None) -> dict:
    """P8.3: outage at step 3, save and add evidence, recover, rematch once (Return By); a recall remedy and a return
    stay independent (Return By and Recall Check in one database; in separate repositories they share nothing)."""
    has_rb, has_rc = installed("returnby"), installed("recallcheck")
    if not (has_rb or has_rc):
        return {"case": "interruption", "applies": False,
                "why": "The interruption case concerns Return By (the outage) and Recall Check (the remedy)."}
    kit = _kit(kit)
    token = token or _user(kit, "interruption")
    ws = kit.session(token)["workspace_id"]
    out = {"case": "interruption", "applies": True}
    rb = rc = remedy_key = None
    if has_rb:
        from .returnby import cases as rb_cases
        rb = rb_cases.interruption(kit, token)
        out.update({"during_outage": rb["during_outage"], "rematch_first": rb["after_recovery"], "rematch_second": rb["second_rematch"],
                    "reminders_for_order": len(rb["live_reminders"])})
    if has_rc:
        from .recallcheck import cases as rc_cases
        rc = rc_cases.case_a_step05(kit, token, follow_remedy=True)
        remedy_key = rc["remedy_todo"]["todo"]

    def todo_state(key):
        t = kit.todos(token)
        for bucket in ("today", "handled"):
            if any(x["dedup_key"] == key for x in t.get(bucket, [])):
                return bucket
        return None

    def return_reminders():
        return [r for r in reminders.live(kit.db, ws) if r["product"] == "returnby"]

    out["return_reminders_before"] = len(return_reminders())
    if has_rb:   # finish the normal return
        okey = rb["order_key"]
        line = "brewlane-cm-4410-coffee-machine-with-2-year-service-plan"
        for stage, extra in (("requested", {}), ("shipped_back", {"tracking_number": "TRK123456789"}), ("received", {}),
                             ("refunded_full", {"refund_amount": "$29.00", "user_confirmed": True})):
            kit.call(token, "POST", "/returns/refund", {"order_key": okey, "line_key": line, "stage": stage, **extra}, purpose="track_refund")
    if has_rc:
        out["recall_todo_after_return_finished"] = todo_state(remedy_key)
    if has_rb:   # a second order's return reminder
        kit.call(token, "POST", "/returns/resolve", {"sample": "can-i-return", "remind": True}, purpose="resolve_returns")
    mid = len(return_reminders())
    if has_rc:   # finish the recall remedy
        kit.call(token, "POST", "/recalls/remedy", {"notice_number": rc["official_information"]["notice_number"],
                                                    "item_key": remedy_key.split(":")[-1], "state": "done"}, purpose="track_recall_remedy")
        out["recall_todo_after_done"] = todo_state(remedy_key)
    after = len(return_reminders())
    out["return_reminders_before_recall_done"] = mid
    out["return_reminders_after_recall_done"] = after
    if has_rb and has_rc:
        out["independent"] = out["recall_todo_after_return_finished"] == "today" and mid == after
    elif has_rb:
        out["independent"] = None
        out["independence_note"] = "Recall Check is in its own repository and database here, so a recall remedy cannot change these reminders."
    else:
        out["independent"] = None
        out["independence_note"] = ("Return By is in its own repository and database here, so finishing a return cannot close this remedy; "
                                    "the remedy to-do stayed open until the user marked it done.")
    return out


def run_all(kit: Toolkit | None = None) -> dict:
    kit = _kit(kit)
    return {"case_a": case_a(kit), "case_b": case_b(kit), "interruption": interruption(kit)}


def ok(out: dict) -> bool:
    """Every hand-off accepted, every written hand-off file equal to the committed one, case B and the interruption
    case as the plan says where they apply here."""
    a, b, i = out["case_a"], out["case_b"], out["interruption"]
    good = (all(s["handoff"]["user_accepted"] for s in a["steps"] if "handoff" in s)
            and all(f["matches_committed_file"] is True for f in a["handoff_files_written"]) and a["steps"])
    if b.get("applies"):
        good = good and b["reminder_status"] == "scheduled"
    if i.get("applies"):
        if "reminders_for_order" in i:
            good = good and i["reminders_for_order"] == 1
        if i["independent"] is not None:
            good = good and i["independent"]
        if "recall_todo_after_done" in i:
            good = good and i["recall_todo_after_done"] == "handled"
    return bool(good)


def main(argv=None) -> int:
    out = run_all()
    json.dump(out, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")
    return 0 if ok(out) else 1


if __name__ == "__main__":
    raise SystemExit(main())
