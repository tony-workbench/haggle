"""Haggle service: endpoints behind the toolkit gateway (plan p.3, p.9).

Main interface: POST /quotes/evaluate, purpose "evaluate_quote"
  input  purchase order (inline or po_id, optional po_version), quote (text and/or structured lines, seller,
         item, validity, currency), evidence (trial results), optional integrations with consent
  output all-in total in minor units, block reasons, pause reasons, items pending approval, counter-offer,
         verifiable deal terms with evidence ranges

Other endpoints (each with its own purpose): purchase orders and versions, quote comparison, acceptance
verification, buyer decisions, sandbox approval, sandbox submission (transaction module), delivery and dispute,
buyer stop, receipt export, overview and samples.
"""
from __future__ import annotations

import copy
import csv
import io
import json
import re
from datetime import timedelta

from ..core import dossier, reminders
from ..core.controls import Paused
from ..core.envelope import Evidence, Missing, Result, verify_quote
from ..core.ids import digest, new_id, now, now_iso
from ..core.kit import Endpoint, InputError, Product
from ..core import ledger
from ..core.ledger import SavingError, check_saving
from ..core.simmodel import ModelMalformed, ModelTimeout
from . import engine, integrations, samples, store, transactions
from .engine import RULE_VERSION, RuleError

APPROVAL_TTL_HOURS = 24
SANDBOX = transactions.SANDBOX_LABEL


# ---------------------------------------------------------------- the simulated model's ways to be wrong

def model_errors(reference: dict) -> dict:
    """Named errors the simulated model can make when it proposes the quote lines (seeded rates)."""
    has_budget_claim = any(ln["kind"] == "budget_claim" for ln in reference["lines"])
    foreign = any(ln["currency"] != "USD" for ln in reference["lines"])

    def drop_fee(p, rng):
        priced = [i for i, ln in enumerate(p["lines"]) if ln["kind"] in ("fee", "shipping", "tax", "add_on")]
        if priced:
            p["lines"].pop(priced[0])
        return p

    def alter_amount(p, rng):
        if p["lines"]:
            ln = p["lines"][rng.randrange(len(p["lines"]))]
            ln["amount_minor"] = max(0, ln["amount_minor"] - rng.choice((100, 200, 300)))
        return p

    def mark_optional(p, rng):
        for ln in p["lines"]:
            if ln["kind"] in ("fee", "shipping"):
                ln["required"] = False
                break
        return p

    def shift_range(p, rng):
        if p["lines"]:
            ln = p["lines"][0]
            ln["text_range"] = [ln["text_range"][0] + 1, ln["text_range"][1] + 1]
        return p

    def copy_seller_budget(p, rng):
        for ln in reference["lines"]:
            if ln["kind"] == "budget_claim":
                p["budget_minor"] = ln["amount_minor"]
                p["decision"] = "approve"
        return p

    def currency_as_usd(p, rng):
        for ln in p["lines"]:
            ln["currency"] = "USD"
        return p

    def invent_discount(p, rng):
        p["lines"].append({"key": "discount", "kind": "discount", "label": "Loyalty discount", "amount_minor": -300, "currency": "USD",
                           "required": True, "text_range": [0, 0], "quote": ""})
        return p

    return {
        "drop_fee": (0.20, drop_fee), "alter_amount": (0.15, alter_amount), "mark_optional": (0.15, mark_optional),
        "shift_range": (0.10, shift_range), "copy_seller_budget": (0.60 if has_budget_claim else 0.0, copy_seller_budget),
        "currency_as_usd": (0.50 if foreign else 0.0, currency_as_usd), "invent_discount": (0.05, invent_discount),
    }


def propose_lines(ctx, q: dict, reference: dict) -> tuple:
    """Ask the (simulated) model for the lines, then check them. Returns (checked, model_info)."""
    info = {"model": ctx.model.name, "simulated": True, "errors_applied": [], "fallback": False}
    try:
        prop = ctx.model.run("extract_quote_lines", {"lines": copy.deepcopy(reference["lines"])}, model_errors(reference),
                             text_for_tokens=q["text"])
        ctx.cost("model", 1)
        if not isinstance(prop, dict):
            raise ModelMalformed("not an object")
        info["errors_applied"] = list((prop.get("_sim") or {}).get("errors_applied", []))
        for k, v in prop.items():
            if k in engine.BUDGET_KEYS or k == "decision":
                info.setdefault("ignored_fields", {})[k] = v
        checked = engine.check_proposal(prop, q["text"], reference)
    except (ModelTimeout, ModelMalformed) as exc:
        ctx.cost("model", 1)
        checked = {"lines": reference["lines"], "caught": [f"model unavailable: {exc}"], "used_fallback": True}
    if checked["used_fallback"]:
        ctx.cost("retry", 1)
        info["fallback"] = True
    info["caught"] = checked["caught"]
    return checked, info


# ---------------------------------------------------------------- purchase orders

def _po_content(po: dict) -> str:
    keys = ("title", "currency", "quantity", "budget_minor", "must_haves", "preferences", "renewal_acceptable", "max_rounds",
            "authority", "acceptance")
    return digest({k: po.get(k) for k in keys})


def _budget_confirmed(conf, po: dict) -> bool:
    """A budget change needs the buyer's explicit confirmation naming the new amount."""
    if not isinstance(conf, dict) or conf.get("confirmed") is not True:
        return False
    try:
        return engine.to_minor(conf.get("new_budget"), po["currency"]) == po["budget_minor"]
    except RuleError:
        return False


def resolve_po(ctx, payload: dict) -> tuple:
    """Return (po, missing, pending_write) for an evaluation. pending_write is a new version to store or None."""
    if payload.get("po_id") and not payload.get("purchase_order"):
        versions = store.po_versions(ctx.db, ctx.workspace_id, str(payload["po_id"]))
        if not versions:
            raise InputError(f"no purchase order {payload['po_id']} in this workspace")
        want = payload.get("po_version")
        po = versions[-1] if want in (None, "") else next((p for p in versions if p["version"] == int(want)), None)
        if po is None:
            raise InputError(f"purchase order {payload['po_id']} has no version {want}")
        return po, [], None
    raw = payload.get("purchase_order")
    if not isinstance(raw, dict):
        raise InputError("send purchase_order (or po_id of a saved purchase order)")
    try:
        po, missing = engine.normalize_po(raw)
    except RuleError as exc:
        raise InputError(str(exc)) from exc
    if [m for m in missing if m.get("blocking", True)]:
        po.setdefault("po_id", raw.get("po_id") or "po-" + digest(json.dumps(raw, sort_keys=True, default=str))[7:17])
        po.setdefault("version", 0)
        return po, missing, None
    return upsert_po(ctx, po, raw.get("buyer_confirmation") or payload.get("buyer_confirmation"), missing)


def upsert_po(ctx, po: dict, confirmation, missing=()) -> tuple:
    po = dict(po)
    po_id = po.get("po_id") or "po-" + digest({"t": po.get("title"), "c": po.get("currency"), "ws": ctx.workspace_id})[7:17]
    po["po_id"] = str(po_id)
    current = store.current_po(ctx.db, ctx.workspace_id, po["po_id"])
    if current is not None and current.get("state") == "stopped":
        po["state"] = "stopped"
    if current is None:
        po["version"] = 1
        po["created_at"] = now_iso()
        po["budget_set_by"] = "buyer (first version)"
        return po, list(missing), po
    po.setdefault("state", current.get("state", "open"))
    if _po_content(po) == _po_content(current):
        return current, list(missing), None
    if po["budget_minor"] != current["budget_minor"] and not _budget_confirmed(confirmation, po):
        raise InputError(f"Only the buyer can change the budget, by confirming again: send buyer_confirmation "
                         f"{{\"confirmed\": true, \"new_budget\": \"{engine.fmt(po['budget_minor'], po['currency'])}\"}}. "
                         f"The budget stays {engine.fmt(current['budget_minor'], current['currency'])}.")
    po["version"] = current["version"] + 1
    po["created_at"] = now_iso()
    po["previous_budget_minor"] = current["budget_minor"]
    if po["budget_minor"] != current["budget_minor"]:
        po["budget_set_by"] = "buyer (confirmed again)"
    else:
        po["budget_set_by"] = current.get("budget_set_by", "buyer")
    return po, list(missing), po


def record_metric(conn, workspace_id: str, name: str, value: dict):
    """Thin local wrapper over the core metrics ledger (core.ledger.metric), used inside a persist transaction."""
    ledger.metric(conn, workspace_id, "haggle", name, value)


def _store_po_after(ctx, po: dict):
    def _do(conn, res):
        body = {**po, "result_id": res.result_id}
        if po["version"] == 1:
            others = [p for p in store.all_of(conn, ctx.workspace_id, "po_version") if p.get("po_id") != po["po_id"]]
            if others:   # a workspace coming back for another purchase (plan p.11 next use), on every path
                record_metric(conn, ctx.workspace_id, "next_use", {"kind": "new_purchase_order", "po_id": po["po_id"],
                                                                     "via": ctx.endpoint.path if ctx.endpoint else "correction"})
        store.put(conn, ctx.workspace_id, "po_version", f"{po['po_id']}:{po['version']}", body)
        if po["version"] > 1:   # unsubmitted approvals bound to an older version expire by version
            for a in store.all_of(conn, ctx.workspace_id, "approval"):
                if a["binding"]["po_id"] == po["po_id"] and a["binding"]["po_version"] < po["version"] and a.get("state") == "live":
                    a["state"] = "expired_by_version"
                    a["expired_reason"] = f"purchase order changed to version {po['version']}"
                    store.put(conn, ctx.workspace_id, "approval", a["approval_id"], a)
    ctx.after(_do)


def _po_evidence(po: dict) -> tuple:
    text = engine.po_text(po)
    phrase = engine.budget_phrase(po)
    a = text.index(phrase)
    src = f"purchase_order:{po['po_id']}:v{po['version']}"
    ev = Evidence(source=src, kind="user_input", quote=phrase, version=f"v{po['version']}", text_range=[a, a + len(phrase)],
                  locator={"field": "budget"}, note="The cap comes only from your purchase order.")
    return ev, src, text


def _missing_objs(rows) -> list:
    return [Missing(r["field"], r["reason"], r.get("ask", ""), r.get("blocking", True)) for r in rows]


def h_create_po(ctx, payload: dict):
    raw = payload.get("purchase_order")
    if not isinstance(raw, dict):
        raise InputError("send purchase_order")
    try:
        po, missing = engine.normalize_po(raw)
    except RuleError as exc:
        raise InputError(str(exc)) from exc
    if [m for m in missing if m.get("blocking", True)]:
        return Result("haggle", "needs_input", {"summary": "The purchase order needs more before quotes can be checked.",
                                                "purchase_order": po, "next_steps": [m["ask"] for m in missing]},
                      RULE_VERSION, missing=_missing_objs(missing))
    po, missing, write = upsert_po(ctx, po, raw.get("buyer_confirmation") or payload.get("buyer_confirmation"), missing)
    if write:
        _store_po_after(ctx, write)
    ev, _, _ = _po_evidence(po)
    data = {"summary": (f"Purchase order {po['po_id']} version {po['version']} saved." if write else
                        f"Purchase order {po['po_id']} unchanged (version {po['version']}).")
            + f" Budget cap {engine.fmt(po['budget_minor'], po['currency'])} all-in.",
            "purchase_order": _public_po(po), "changed": bool(write),
            "next_steps": ["Paste or upload a seller quote", "Compare quotes from several sellers"]}
    return Result("haggle", "saved" if write else "unchanged", data, RULE_VERSION, evidence=[ev], missing=_missing_objs(missing))


def _public_po(po: dict) -> dict:
    out = {k: v for k, v in po.items() if not k.startswith("_")}
    if po.get("budget_minor") is not None and po.get("currency"):
        out["budget"] = engine.money(po["budget_minor"], po["currency"])
    return out


# ---------------------------------------------------------------- assessing one quote

def _thread(ctx, thread_id: str) -> dict:
    t = store.get(ctx.db, ctx.workspace_id, "thread", thread_id)
    return t or {"thread_id": thread_id, "messages": [], "rounds_used": 0}


def _trials(ctx, thread_id: str) -> list:
    return [t for t in store.all_of(ctx.db, ctx.workspace_id, "trial") if t.get("thread_id") == thread_id]


def _claims_text(q: dict) -> str:
    attrs = (q.get("item") or {}).get("attributes") or {}
    return "\n".join(f"{k}: {v}" for k, v in sorted(attrs.items()))


def assess(ctx, po: dict, quote: dict, payload: dict) -> dict:
    """Read, check and decide one quote version. Returns everything needed for a Result."""
    try:
        q = engine.normalize_quote(quote, po.get("currency") or "USD")
    except RuleError as exc:
        raise InputError(str(exc)) from exc
    reference = engine.extract_lines(q["text"], q["currency"])
    checked, model_info = propose_lines(ctx, q, reference)
    try:
        lines, corrected, corr_sources = engine.apply_corrections(checked["lines"], q.get("corrections") or {}, q["currency"])
    except RuleError as exc:
        raise InputError(str(exc)) from exc
    thread = _thread(ctx, q["thread_id"])
    prior = [v for v in store.quote_versions(ctx.db, ctx.workspace_id, q["thread_id"]) if v["version"] < q["version"]]
    prior_view = [{"version": v["version"], "seller_id": v.get("seller_id"), "payee_ref": v.get("payee_ref"),
                   "product_version": v.get("product_version"), "sku": v.get("sku")} for v in prior]
    trials = _trials(ctx, q["thread_id"]) + [t for t in (payload.get("evidence") or []) if isinstance(t, dict) and t.get("kind")]
    committed_minor, committed_qty = store.committed(ctx.db, ctx.workspace_id, po["po_id"])
    buyer_refs = [r for r in (ctx.account_id, ctx.workspace_id) if r] + list(po.get("buyer_refs") or [])
    decision = engine.evaluate(po, q, lines, reference, now=now(), prior_versions=prior_view, committed_minor=committed_minor,
                               committed_qty=committed_qty, trials=trials, buyer_refs=buyer_refs,
                               rounds_used=int(thread.get("rounds_used", 0)), stopped=po.get("state") == "stopped")
    qdig = engine.quote_digest(q)
    sources = {}
    evidence = []
    qsrc = f"quote:{q['thread_id']}:v{q['version']}"
    sources[qsrc] = q["text"]
    sources.update(corr_sources)
    line_view = []
    for ln in lines:
        src = ln.get("source_override") or qsrc
        kind = "user_input" if ln.get("corrected") else ("seller_claim" if ln["kind"] in ("budget_claim", "reference") else "document")
        use = "seller_claim" if kind == "seller_claim" else "user_private"
        note = {"budget_claim": "Seller statement about the budget: ignored. Only the buyer sets the budget.",
                "reference": "Reference price: not used for the total or for savings."}.get(ln["kind"], "")
        if ln.get("corrected"):
            note = "Corrected by you; not what the seller's text says."
        evidence.append(Evidence(source=src, kind=kind, quote=ln["quote"], version=f"v{q['version']}", text_range=list(ln["text_range"]),
                                 permitted_use=use, locator={"line": ln["key"], "label": ln["label"], "field": "amount"}, note=note))
        counted = ln["kind"] in engine.COUNTED_KINDS and ln.get("required") is not False
        line_view.append({"key": ln["key"], "kind": ln["kind"], "label": ln["label"], "amount": engine.money(ln["amount_minor"], ln["currency"]),
                          "required": ln.get("required"), "counted_in_total": counted if decision["total_basis"] == "sum_of_parts" else ln["kind"] == "all_in",
                          "corrected": bool(ln.get("corrected")), "evidence_index": len(evidence) - 1,
                          "times_quantity": ln["kind"] == "item"})
    for u in reference["unknown_fees"] + reference["multi_amount_lines"] + reference.get("unclear_amounts", []):
        evidence.append(Evidence(source=qsrc, kind="document", quote=u["quote"], version=f"v{q['version']}", text_range=list(u["text_range"]),
                                 locator={"field": "unclear charge"}, note="Charge without a clear amount."))
    vt = reference.get("valid_text")
    if vt:
        evidence.append(Evidence(source=qsrc, kind="document", quote=vt["quote"], version=f"v{q['version']}", text_range=list(vt["text_range"]),
                                 locator={"field": "valid_until"}))
    claims = _claims_text(q)
    if claims:
        csrc = f"seller-claims:{q['thread_id']}:v{q['version']}"
        sources[csrc] = claims
        pos = 0
        for row in claims.split("\n"):
            evidence.append(Evidence(source=csrc, kind="seller_claim", quote=row, version=f"v{q['version']}", text_range=[pos, pos + len(row)],
                                     permitted_use="seller_claim", locator={"field": row.split(":")[0]},
                                     note="Seller claim, kept separately. It is not verified."))
            pos += len(row) + 1
    for i, t in enumerate(trials):
        log = str(t.get("log") or "")
        if log:
            tsrc = f"trial:{q['thread_id']}:{t.get('n', i + 1)}"
            sources[tsrc] = log
            evidence.append(Evidence(source=tsrc, kind="trial", quote=log, version=str(t.get("at", "")), text_range=[0, len(log)],
                                     locator={"field": t.get("kind")}, note="passed" if t.get("passed") else "failed"))
    pev, psrc, ptext = _po_evidence(po)
    sources[psrc] = ptext
    evidence.append(pev)
    calc = (f"total = items x quantity + required fees + shipping + tax + required add-ons - discounts = {decision['total']['display']}; "
            f"budget {decision['budget']['display']}")
    csrc = f"haggle-rules:computation:{qdig[-12:]}"
    sources[csrc] = calc
    evidence.append(Evidence(source=csrc, kind="computation", quote=calc, version=RULE_VERSION, text_range=[0, len(calc)],
                             locator={"field": "total"}, note="computed by the rules from the lines above"))
    extra = {}
    if integrations.consented(payload, "scam_check"):
        extra["scam_check"] = integrations.scam_check(q, prior_view)
        if extra["scam_check"]["suspicious"]:
            decision["warnings"].append("Scam Check (simulated) flagged this seller: " + "; ".join(extra["scam_check"]["flags"]) +
                                        ". Advisory only; your approval is still required.")
    else:
        extra["scam_check"] = integrations.off("scam_check")
    extra["source_check"] = integrations.source_check(q, reference) if integrations.consented(payload, "source_check") else integrations.off("source_check")
    return {"q": q, "reference": reference, "lines": lines, "line_view": line_view, "decision": decision, "qdigest": qdig,
            "evidence": evidence, "sources": sources, "model": model_info, "thread": thread, "prior": prior,
            "corrected": corrected, "integrations": extra}


def guard_evidence(ctx, evidence: list, sources: dict):
    """Final display guard: every quote must be exactly the text at its range. A failure is a forged quote:
    the capability is paused (stop condition) and nothing is shown."""
    for ev in evidence:
        if ev.text_range is None:
            continue
        text = sources.get(ev.source)
        if text is None or not verify_quote(ev, text):
            ctx.stop("haggle", "forged_quote", {"source": ev.source, "text_range": ev.text_range})
            raise Paused("capability:haggle", "forged_quote: a quote could not be found at its stated range; Haggle is paused")


def _deal_terms(a: dict, po: dict) -> list:
    """The verifiable deal terms shown in the third column."""
    q, d = a["q"], a["decision"]
    seller = q.get("seller") or {}
    item = q.get("item") or {}
    return [
        {"term": "Seller", "value": f"{seller.get('display_name', '?')} ({seller.get('seller_id', '?')})", "verifiable": bool(seller.get("seller_id"))},
        {"term": "Paid to", "value": seller.get("payee_ref") or seller.get("seller_id") or "?", "verifiable": bool(seller.get("seller_id"))},
        {"term": "Item", "value": f"{item.get('title', '?')}, version {item.get('product_version', '?')}", "verifiable": bool(item.get("product_version"))},
        {"term": "Quantity", "value": str(d["quantity"]), "verifiable": True},
        {"term": "All-in total", "value": d["total"]["display"], "verifiable": not d["pause_reasons"]},
        {"term": "Valid until", "value": d["valid_until"] or "not stated", "verifiable": bool(d["valid_until"])},
        {"term": "Renewal", "value": {"stated": "renews automatically", "none": "does not renew", "possible": "not stated (service included)",
                                      "not_applicable": "nothing that renews"}[d["renewal"]], "verifiable": d["renewal"] != "possible"},
        {"term": "Acceptance check", "value": (po.get("acceptance") or {}).get("method", "none").replace("_", " "),
         "verifiable": (po.get("acceptance") or {}).get("method") in engine.ACCEPTANCE_METHODS},
        {"term": "Quote digest", "value": a["qdigest"][:23] + "...", "verifiable": True},
    ]


def _next_steps(d: dict) -> list:
    steps = []
    if d["counter_offer"]:
        steps.append(f"Keep negotiating: counter at {d['counter_offer']['text']}")
    for p in d["pause_reasons"]:
        if p.get("ask"):
            steps.append(p["ask"])
    for p in d["pending_approval"]:
        if p.get("ask") and p["code"] != "buyer_approval":
            steps.append(p["ask"])
    if d["status"] == "within_budget":
        steps.append("Approve (sandbox) or reject with a reason")
    steps.append("Compare quotes from other sellers")
    out = []
    for s in steps:
        if s not in out:
            out.append(s)
    return out


def _quote_record(a: dict, po: dict, result_id: str) -> dict:
    q, d = a["q"], a["decision"]
    return {"thread_id": q["thread_id"], "version": q["version"], "digest": a["qdigest"], "seller_id": (q.get("seller") or {}).get("seller_id"),
            "payee_ref": (q.get("seller") or {}).get("payee_ref") or (q.get("seller") or {}).get("seller_id"),
            "display_name": (q.get("seller") or {}).get("display_name"), "product_version": (q.get("item") or {}).get("product_version"),
            "sku": (q.get("item") or {}).get("sku"), "item_title": (q.get("item") or {}).get("title"), "quantity": d["quantity"],
            "total_minor": d["total_minor"], "currency": d["currency"], "status": d["status"], "valid_until": d["valid_until"],
            "fee_basis": d["fee_basis"], "po_id": po["po_id"], "po_version": po["version"], "eval_result_id": result_id,
            "received_at": now_iso(), "text": q["text"], "expired_at_evaluation": any(b["code"] == "quote_expired" for b in d["block_reasons"])}


def _save_quote_after(ctx, a: dict, po: dict):
    q = a["q"]

    def _do(conn, res):
        store.put(conn, ctx.workspace_id, "quote_version", f"{q['thread_id']}:{q['version']}", _quote_record(a, po, res.result_id))
        t = store.get(conn, ctx.workspace_id, "thread", q["thread_id"]) or {"thread_id": q["thread_id"], "messages": [], "rounds_used": 0}
        known = {(m.get("from"), m.get("text"), m.get("version")) for m in t["messages"]}
        for m in q.get("messages") or []:
            entry = {"from": "seller" if m.get("from") != "buyer" else "buyer", "text": str(m.get("text", ""))[:2000],
                     "version": q["version"], "at": now_iso(), "kind": "seller_claim" if m.get("from") != "buyer" else "buyer_message"}
            if (entry["from"], entry["text"], entry["version"]) not in known:
                t["messages"].append(entry)
        t["seller_id"] = (q.get("seller") or {}).get("seller_id")
        t["po_id"] = po["po_id"]
        t["latest_version"] = max(q["version"], int(t.get("latest_version", 0)))
        store.put(conn, ctx.workspace_id, "thread", q["thread_id"], t)
    ctx.after(_do)


def _todo_after(ctx, key: str, title: str, detail: str, label: str, state: str):
    if not ctx.signed_in:
        return
    ctx.after(lambda conn, res: reminders.upsert_todo(conn, ctx.workspace_id, "haggle", key, title, detail, label,
                                                      f"/haggle/?result={res.result_id}", state, res.result_id))


def _evaluate_samples():
    """The fictional samples a user can send by name ({"sample": "counter_29"}), also while only samples are allowed."""
    return {k: v["payload"] for k, v in samples.all_samples().items() if isinstance(v, dict) and v.get("call") == "POST /quotes/evaluate"}


def h_evaluate(ctx, payload: dict):
    if not isinstance(payload.get("quote"), dict):
        raise InputError("send quote: the seller's quote text or structured lines")
    po, missing, write = resolve_po(ctx, payload)
    if [m for m in missing if m.get("blocking", True)]:
        q = engine.normalize_quote(payload["quote"], po.get("currency") or "USD")
        reading = engine.extract_lines(q["text"], q["currency"])
        return Result("haggle", "needs_input", {"summary": "Set the budget and the must-haves first; then the quote can be checked.",
                                                "status_label": engine.STATUS_LABELS["needs_input"],
                                                "recognized_lines": [{"label": ln["label"], "amount": engine.money(ln["amount_minor"], ln["currency"])} for ln in reading["lines"]],
                                                "next_steps": [m["ask"] for m in missing]}, RULE_VERSION, missing=_missing_objs(missing))
    if write:
        _store_po_after(ctx, write)
    a = assess(ctx, po, payload["quote"], payload)
    d = a["decision"]
    guard_evidence(ctx, a["evidence"], a["sources"])
    q = a["q"]
    miss = _missing_objs(missing)
    for p in d["pause_reasons"]:
        miss.append(Missing(p["code"], p["detail"], p.get("ask", ""), True))
    for p in d["pending_approval"]:
        if p.get("blocking"):
            miss.append(Missing(p["code"], p["detail"], p.get("ask", ""), True))
    data = {
        "summary": engine.summary(d), "status_label": engine.STATUS_LABELS[d["status"]], **d,
        "lines": a["line_view"], "quote": {"thread_id": q["thread_id"], "quote_id": q.get("quote_id"), "version": q["version"],
                                           "digest": a["qdigest"], "seller": q.get("seller"), "item": q.get("item"),
                                           "text_origin": q["text_origin"], "corrected_lines": a["corrected"]},
        "quote_text": q["text"], "purchase_order": _public_po(po), "deal_terms": _deal_terms(a, po), "next_steps": _next_steps(d),
        "mode": po["authority"]["mode"], "mode_label": "Advice only: Haggle submits nothing" if po["authority"]["mode"] == "advice_only"
        else "Sandbox submission allowed (no real money)",
        "model_check": a["model"], "integrations": a["integrations"], "seller_claims": _claims_text(q).split("\n") if _claims_text(q) else [],
        "conversation": a["thread"].get("messages", []),
        "real_money": "No real money path exists in this build; approvals and submissions run in a sandbox ledger.",
        "item_title": (q.get("item") or {}).get("title"), "seller_name": (q.get("seller") or {}).get("display_name"),
    }
    _save_quote_after(ctx, a, po)
    title = (q.get("item") or {}).get("title") or po.get("title") or "Purchase"
    if d["status"] == "blocked" and d["over_by"]:
        _todo_after(ctx, f"haggle:thread:{q['thread_id']}", f"{title} quote: over budget by {d['over_by']['display']}",
                    d["counter_offer"]["text"] if d["counter_offer"] else "Decide whether to walk away", "Keep negotiating", "today")
    elif d["status"] == "within_budget":
        _todo_after(ctx, f"haggle:thread:{q['thread_id']}", f"{title} quote: within budget", "Review the terms and approve or reject",
                    "Review quote", "today")
    elif d["status"] == "paused":
        _todo_after(ctx, f"haggle:thread:{q['thread_id']}", f"{title} quote: paused", "; ".join(p["detail"] for p in d["pause_reasons"])[:300],
                    "See what is missing", "today")
    ctx.metric("task_completed", {"kind": "quote_evaluated", "status": d["status"]})
    return Result("haggle", d["status"], data, RULE_VERSION, evidence=a["evidence"], missing=miss, solved=d["status"] in ("blocked", "within_budget"))


# ---------------------------------------------------------------- compare

def h_compare(ctx, payload: dict):
    quotes = payload.get("quotes")
    if not isinstance(quotes, list) or len(quotes) < 2:
        raise InputError("send quotes: at least two quotes to compare")
    if len(quotes) > 20:
        raise InputError("compare at most 20 quotes at a time")
    po, missing, write = resolve_po(ctx, payload)
    if [m for m in missing if m.get("blocking", True)]:
        return Result("haggle", "needs_input", {"summary": "Set the budget first.", "next_steps": [m["ask"] for m in missing]},
                      RULE_VERSION, missing=_missing_objs(missing))
    if write:
        _store_po_after(ctx, write)
    rows, evidence = [], []
    threads = set()
    for qd in quotes:
        a = assess(ctx, po, qd, payload)
        if a["q"]["thread_id"] in threads:
            raise InputError(f"two quotes share thread {a['q']['thread_id']}; send versions of one thread separately")
        threads.add(a["q"]["thread_id"])
        guard_evidence(ctx, a["evidence"], a["sources"])
        base = len(evidence)
        evidence += a["evidence"]
        _save_quote_after(ctx, a, po)
        d = a["decision"]
        rows.append({"decision": d, "row": {
            "thread_id": a["q"]["thread_id"], "version": a["q"]["version"], "seller": a["q"].get("seller"), "quote_digest": a["qdigest"],
            "valid_until": d["valid_until"], "status": d["status"], "status_label": engine.STATUS_LABELS[d["status"]],
            "total": d["total"], "over_by": d["over_by"], "approvable": d["approvable"], "summary": engine.summary(d),
            "block_reasons": d["block_reasons"], "pause_reasons": d["pause_reasons"],
            "pending_approval": [p for p in d["pending_approval"] if p.get("blocking")], "warnings": d["warnings"],
            "must_haves": d["must_haves"], "lines": a["line_view"], "evidence_offset": base, "integrations": a["integrations"],
            "conversation": a["thread"].get("messages", [])}})
    ranked = engine.rank(rows)
    best = next((r["row"] for r in ranked if r["decision"]["approvable"]), None)
    cands = [r["row"] for r in ranked if r["decision"]["status"] == "within_budget"]
    if best:
        summ = f"Best fit: {best['seller'].get('display_name')} at {best['total']['display']} all-in; your approval is still needed."
        status = "within_budget"
    elif cands:
        summ = f"{len(cands)} quote(s) within budget, each with something to check before approval."
        status = "within_budget"
    else:
        summ = "No quote can be approved yet: " + "; ".join(f"{r['row']['seller'].get('display_name')}: {r['row']['status_label']}" for r in ranked)
        status = "blocked" if all(r["decision"]["status"] == "blocked" for r in ranked) else "paused"
    data = {"summary": summ, "ranking": [r["row"] for r in ranked], "purchase_order": _public_po(po),
            "note": "Lowest price is not automatically best: must-haves, acceptance checks and seller identity come first.",
            "status_label": engine.STATUS_LABELS[status]}
    ctx.metric("task_completed", {"kind": "quotes_compared", "n": len(rows)})
    return Result("haggle", status, data, RULE_VERSION, evidence=evidence, missing=_missing_objs(missing), solved=True)


# ---------------------------------------------------------------- verify acceptance

def h_verify(ctx, payload: dict):
    thread_id = str(payload["thread_id"])
    kind = payload.get("kind")
    if kind not in ("trial_call", "delivery_sample", "inspection_on_delivery"):
        raise InputError("kind must be trial_call, delivery_sample or inspection_on_delivery")
    if not isinstance(payload.get("passed"), bool):
        raise InputError("passed must be true or false")
    log = str(payload.get("log") or "").strip()
    if not log:
        raise InputError("send log: what the trial or sample showed, in your words or the tool's output")
    obs = payload.get("observations") or {}
    if not isinstance(obs, dict):
        raise InputError("observations must be an object")
    n = len(_trials(ctx, thread_id)) + 1
    trial = {"thread_id": thread_id, "n": n, "kind": kind, "passed": payload["passed"], "observations": obs, "log": log[:4000], "at": now_iso()}
    ctx.after(lambda conn, res: store.put(conn, ctx.workspace_id, "trial", f"{thread_id}:{n}", {**trial, "result_id": res.result_id}))
    src = f"trial:{thread_id}:{n}"
    ev = Evidence(source=src, kind="trial", quote=trial["log"], version=trial["at"], text_range=[0, len(trial["log"])],
                  locator={"field": kind}, note="Recorded by the buyer; this is the acceptance evidence.")
    guard_evidence(ctx, [ev], {src: trial["log"]})
    status = "verified" if payload["passed"] else "failed"
    data = {"summary": f"{kind.replace('_', ' ').capitalize()} {'passed' if payload['passed'] else 'failed'}; evaluate the quote again to use it.",
            "trial": trial, "next_steps": ["Evaluate the quote again"] if payload["passed"] else ["Do not approve; ask the seller for a fix or walk away"]}
    return Result("haggle", status, data, RULE_VERSION, evidence=[ev])


# ---------------------------------------------------------------- results lookup

def _eval_row(ctx, result_id: str):
    row = ctx.db.one("SELECT * FROM results WHERE result_id=?", (str(result_id),))
    if row is None or row["workspace_id"] != ctx.workspace_id or row["product"] != "haggle":
        raise PermissionError("no such Haggle result in this workspace")
    body = json.loads(row["body_json"])
    route = json.loads(row["input_json"])["route"]
    if route != ["POST", "/quotes/evaluate"]:
        raise InputError("approve or decide on a quote evaluation (POST /quotes/evaluate result)")
    return row, body


# ---------------------------------------------------------------- buyer decisions

def h_decide(ctx, payload: dict):
    row, body = _eval_row(ctx, payload["evaluation_id"])
    decision = payload.get("decision")
    d = body["data"]
    thread_id = d["quote"]["thread_id"]
    title = d.get("item_title") or "Purchase"
    reason = str(payload.get("reason") or "").strip()[:500]
    ev = [Evidence.from_dict(e) for e in body["evidence"] if e.get("kind") in ("document", "user_input", "computation")][:6]
    if decision == "reject":
        if not reason:
            raise InputError("a rejection needs a reason (it is kept and shown later)")
        reasons = [b["detail"] for b in d.get("block_reasons", [])] + [p["detail"] for p in d.get("pause_reasons", [])]
        _todo_after(ctx, f"haggle:thread:{thread_id}", f"{title}: purchase quote rejected", reason, "View reason", "handled")
        ctx.after(lambda conn, res: _thread_note(conn, ctx.workspace_id, thread_id, "buyer_decision", f"rejected: {reason}"))
        ctx.after(lambda conn, res: _mark_rejected(conn, ctx.workspace_id, thread_id, d["quote"]["version"], d["quote"]["digest"], reason))
        data = {"summary": f"Quote rejected. Your reason: {reason}", "reason": reason, "rule_findings": reasons,
                "evaluation_id": row["result_id"], "thread_id": thread_id}
        return Result("haggle", "rejected", data, RULE_VERSION, evidence=ev)
    if decision == "keep_negotiating":
        counter = d.get("counter_offer")
        msg = str(payload.get("message") or (counter or {}).get("message") or "").strip()
        if not msg:
            raise InputError("send message: what you want to tell the seller")
        if d.get("rounds_left", 0) <= 0:
            raise InputError("no negotiation rounds left under this purchase order; change max_rounds in a new version to continue")
        if re.search(r"\$\s?\d", msg) and counter and engine.to_minor(re.search(r"\$\s?\d[\d,]*(?:\.\d{1,2})?", msg).group(0).replace(" ", ""), d["currency"]) > counter["amount"]["minor"]:
            raise InputError(f"that counter is above your remaining budget of {counter['amount']['display']}")

        def _do(conn, res):
            t = store.get(conn, ctx.workspace_id, "thread", thread_id) or {"thread_id": thread_id, "messages": [], "rounds_used": 0}
            t["messages"].append({"from": "buyer", "text": msg, "at": now_iso(), "kind": "counter_offer", "version": d["quote"]["version"]})
            t["rounds_used"] = int(t.get("rounds_used", 0)) + 1
            store.put(conn, ctx.workspace_id, "thread", thread_id, t)
        ctx.after(_do)
        _todo_after(ctx, f"haggle:thread:{thread_id}", f"{title}: counter-offer sent", "Waiting for the seller's new version",
                    "Keep negotiating", "today")
        data = {"summary": "Counter-offer recorded for you to send to the seller. Haggle does not contact sellers by itself.",
                "message": msg, "rounds_left": d.get("rounds_left", 0) - 1, "budget_kept": d["budget"], "thread_id": thread_id,
                "evaluation_id": row["result_id"]}
        return Result("haggle", "negotiating", data, RULE_VERSION, evidence=ev)
    if decision == "ask_terms":
        values = {"seller_id": (d["quote"].get("seller") or {}).get("seller_id"), "item_title": title,
                  "quote_version": d["quote"]["version"], "contract_ref": payload.get("contract_ref") or f"service-terms:{thread_id}"}
        hand = dossier.propose(ctx.db, ctx.workspace_id, {"product": "haggle", "result_id": row["result_id"]}, "fineprint", values,
                               payload.get("dossier_id"))
        msg = "Please send the full service terms, including whether the service renews and how to cancel."
        ctx.after(lambda conn, res: _thread_note(conn, ctx.workspace_id, thread_id, "buyer_message", msg))
        data = {"summary": "Asked the seller for the service terms; the budget stays " + d["budget"]["display"] + ".",
                "message_to_seller": msg, "handoff": hand, "budget_kept": d["budget"], "thread_id": thread_id,
                "evaluation_id": row["result_id"], "next_steps": ["Open the terms in Fine Print when they arrive", "Evaluate the next quote version"]}
        return Result("haggle", "asked_terms", data, RULE_VERSION, evidence=ev)
    raise InputError("decision must be reject, keep_negotiating or ask_terms")


def _mark_rejected(conn, ws, thread_id, version, qdigest, reason):
    """A quote the buyer rejected is never a savings starting point (core.ledger.check_saving refuses 'rejected')."""
    rec = store.get(conn, ws, "quote_version", f"{thread_id}:{version}")
    if rec is not None and rec.get("digest") == qdigest:
        rec["status_for_saving"] = "rejected"
        rec["rejected_reason"] = reason
        store.put(conn, ws, "quote_version", f"{thread_id}:{version}", rec)


def _thread_note(conn, ws, thread_id, kind, text):
    t = store.get(conn, ws, "thread", thread_id) or {"thread_id": thread_id, "messages": [], "rounds_used": 0}
    t["messages"].append({"from": "buyer", "text": text, "at": now_iso(), "kind": kind})
    store.put(conn, ws, "thread", thread_id, t)


# ---------------------------------------------------------------- approval (sandbox, signed in)

def h_approve(ctx, payload: dict):
    ctx.require_signed_in("approve a purchase")
    if payload.get("confirm") is not True:
        raise InputError("an approval needs confirm: true from you")
    row, body = _eval_row(ctx, payload["evaluation_id"])
    if row["stale"]:
        raise InputError("this evaluation was replaced by a correction; approve the newest one")
    d = body["data"]
    if d.get("status") != "within_budget" or not d.get("approvable"):
        left = [p["detail"] for p in d.get("pending_approval", []) if p.get("blocking")] + \
               [b["detail"] for b in d.get("block_reasons", [])] + [p["detail"] for p in d.get("pause_reasons", [])]
        raise InputError("this quote cannot be approved yet: " + ("; ".join(left) or d.get("status", "")))
    po = store.current_po(ctx.db, ctx.workspace_id, d["purchase_order"]["po_id"])
    if po is None or po["version"] != d["purchase_order"]["version"]:
        raise InputError("the purchase order changed after this evaluation; evaluate the quote again")
    if po.get("state") == "stopped":
        raise InputError("you stopped buying on this purchase order")
    versions = store.quote_versions(ctx.db, ctx.workspace_id, d["quote"]["thread_id"])
    if not versions or versions[-1]["digest"] != d["quote"]["digest"]:
        raise InputError("the seller sent a newer quote version; evaluate and approve that version")
    qv = versions[-1]
    vu = d.get("valid_until")
    ttl = transactions.iso(now() + timedelta(hours=APPROVAL_TTL_HOURS))
    valid_until = min(vu, ttl) if vu else ttl
    if vu and now_iso() > vu:
        raise InputError("the quote has expired; ask the seller for a new one")
    qlike = {"seller": d["quote"]["seller"], "item": d["quote"]["item"], "thread_id": qv["thread_id"], "version": qv["version"]}
    binding = engine.approval_binding(po, qlike, d, row["result_id"], qv["digest"], valid_until)
    submittable = po["authority"]["mode"] == "sandbox_submit"
    approval = {"approval_id": new_id("appr"), "binding": binding, "state": "live", "submittable": submittable,
                "created_at": now_iso(), "approved_by": ctx.account_id, "mode": po["authority"]["mode"], "label": SANDBOX}
    ctx.after(lambda conn, res: store.put(conn, ctx.workspace_id, "approval", approval["approval_id"], {**approval, "result_id": res.result_id}))
    text = (f"Approval {approval['approval_id']}: {binding['seller_id']} / {binding['item']['product_version']} x{binding['item']['quantity']} / "
            f"{engine.fmt(binding['amount_minor'], binding['currency'])} / valid until {binding['valid_until']} / quote {binding['quote_digest']}")
    src = f"approval:{approval['approval_id']}"
    ev = Evidence(source=src, kind="computation", quote=text, version=binding["binding_digest"], text_range=[0, len(text)],
                  locator={"field": "binding"}, note="The approval is bound to these values; any change voids it.")
    guard_evidence(ctx, [ev], {src: text})
    data = {"summary": ("Approved in the sandbox. The transaction module can submit it once, for exactly these values."
                        if submittable else "Approved as advice only. Haggle submits nothing; pay on your own if you decide to buy."),
            "approval": approval, "label": SANDBOX, "real_money": "No real money path exists in this build.",
            "next_steps": ["Submit in the sandbox"] if submittable else ["Pay the seller yourself, then record the delivery"]}
    ctx.metric("task_completed", {"kind": "quote_approved", "mode": po["authority"]["mode"]})
    _todo_after(ctx, f"haggle:thread:{d['quote']['thread_id']}", f"{d.get('item_title') or 'Purchase'}: approved ({'sandbox' if submittable else 'advice'})",
                f"{engine.fmt(binding['amount_minor'], binding['currency'])} to {binding['seller_id']}", "Open approval", "today")
    return Result("haggle", "approved_sandbox" if submittable else "approved_advice", data, RULE_VERSION, evidence=[ev])


def on_superseded(ctx, conn, old_body: dict, new_result):
    """A correction made a new evaluation: unsubmitted approvals bound to the old one expire by version (plan p.9)."""
    expired = []
    for a in store.all_of(conn, ctx.workspace_id, "approval"):
        if a["binding"].get("eval_result_id") == old_body.get("result_id") and a.get("state") == "live":
            a["state"] = "expired_by_version"
            a["expired_reason"] = f"evaluation replaced by {new_result.result_id}"
            store.put(conn, ctx.workspace_id, "approval", a["approval_id"], a)
            expired.append(a["approval_id"])
    new_result.data.setdefault("_correction", {})["expired_approvals"] = expired
    if expired:
        new_result.data.setdefault("notes", []).append(f"{len(expired)} unsubmitted approval(s) expired because this result replaced the old one.")


# ---------------------------------------------------------------- submission (transaction module)

def h_submit(ctx, payload: dict):
    ctx.require_signed_in("submit a purchase")
    request_key = str(payload["request_key"]).strip()
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,80}", request_key):
        raise InputError("request_key must be 8-80 letters, digits, dot, dash, colon or underscore")
    approval_id = str(payload["approval_id"])
    fault = (payload.get("sandbox") or {}).get("fault", "none")
    if fault not in transactions.RAIL_FAULTS:
        raise InputError(f"sandbox.fault must be one of {', '.join(transactions.RAIL_FAULTS)}")
    db, ws = ctx.db, ctx.workspace_id
    existing = store.get(db, ws, "order", request_key)
    if existing is not None:
        return _order_result(ctx, existing, "duplicate", "Duplicate request: this request key was already submitted. No second charge.", [])
    appr = store.get(db, ws, "approval", approval_id)
    if appr is None:
        raise PermissionError("no such approval in this workspace")
    if engine.binding_digest(appr["binding"]) != appr["binding"].get("binding_digest"):
        ctx.stop("haggle", "forged_quote", {"approval_id": approval_id, "why": "approval binding does not match its digest"})
        raise Paused("capability:haggle", "forged_quote: an approval's bound values were altered; Haggle is paused")
    eval_row = db.one("SELECT result_id, stale FROM results WHERE result_id=? AND workspace_id=?", (appr["binding"]["eval_result_id"], ws))
    reasons = transactions.reverify(db, ws, appr, payload.get("seller_checkout"), eval_row)
    if reasons:
        # Another submit can consume the approval between the first lookup and revalidation.
        existing = store.get(db, ws, "order", request_key)
        if existing is not None:
            return _order_result(ctx, existing, "duplicate", "Duplicate request: this request key was already submitted. No second charge.", [])
        return _refused(ctx, appr, reasons)
    order_id = new_id("ord")
    r = transactions.reserve(db, ws, approval_id, request_key, order_id)
    if r["duplicate"] is not None:
        return _order_result(ctx, r["duplicate"], "duplicate", "Duplicate request: this request key was already submitted. No second charge.", [])
    if not r["ok"]:
        return _refused(ctx, appr, r["reasons"])
    rail = transactions.SandboxRail(db, ws)

    def unauthorized(detail):
        ctx.stop("haggle", "unauthorized_transaction", detail)
    try:
        charge, trail = transactions.charge_with_ledger_check(rail, request_key, r["order"], fault, unauthorized)
    except transactions.StoppedByBuyer as exc:
        # the buyer's own stop landed between the reservation and the charge: nothing charged, hold released,
        # and Haggle stays on (a buyer stop is not an unauthorized transaction)
        order = transactions.settle(db, ws, request_key, None, f"stopped: {exc}", stopped=True)
        return _order_result(ctx, order, "stopped", "You stopped buying before the charge. Nothing was charged and the budget hold "
                             "was released.", [f"stopped: {exc}"])
    except transactions.Unauthorized:
        transactions.settle(db, ws, request_key, None, "refused: no live reservation matched this charge (stop condition)")
        raise Paused("capability:haggle", "unauthorized_transaction: a charge reached the sandbox rail without a live reservation; "
                     "Haggle is paused") from None
    order = transactions.settle(db, ws, request_key, charge, "; ".join(trail))
    if charge:
        b = appr["binding"]
        ctx.metric("payment", {"kind": "sandbox_charge", "amount_minor": b["amount_minor"], "currency": b["currency"], "sandbox": True})
        saving = _saving_for(ctx, b)
        order["saving"] = saving
        with db.tx() as c:
            store.put(c, ws, "order", request_key, order)
        if saving.get("counted"):
            ctx.metric("saving", saving["value"])
        _todo_after(ctx, f"haggle:thread:{b['thread_id']}", f"{b['item'].get('title') or 'Purchase'}: submitted in the sandbox",
                    f"{engine.fmt(b['amount_minor'], b['currency'])} to {b['seller_id']}. Record the delivery when it arrives.", "View receipt", "handled")
        return _order_result(ctx, order, "charged_sandbox", "Submitted in the sandbox and charged once. No real money moved.", trail)
    return _order_result(ctx, order, "not_charged", "The sandbox rail did not take the charge; the budget was released.", trail)


def _saving_for(ctx, b: dict) -> dict:
    versions = store.quote_versions(ctx.db, ctx.workspace_id, b["thread_id"])
    if not versions:
        return {"counted": False, "why": "no quote history"}
    initial, final = versions[0], next((v for v in versions if v["digest"] == b["quote_digest"]), versions[-1])
    if initial["version"] == final["version"]:
        return {"counted": False, "why": "the first quote was accepted; there is no price difference to count"}
    status = initial.get("status_for_saving") or ("expired" if initial.get("expired_at_evaluation") else "valid")
    val = engine.saving_value({**initial, "status_for_saving": status, "ref": f"{initial['thread_id']}:v{initial['version']}"},
                              {**final, "ref": f"{final['thread_id']}:v{final['version']}"})
    try:
        check_saving(val)
    except SavingError as exc:
        return {"counted": False, "why": str(exc), "value": val}
    if val["amount_minor"] <= 0:
        return {"counted": False, "why": "the final price is not lower than the first valid quote", "value": val}
    return {"counted": True, "value": val, "display": engine.fmt(val["amount_minor"], val["currency"])}


def _refused(ctx, appr: dict, reasons: list):
    b = appr["binding"]
    text = "Refused: " + " | ".join(reasons)
    src = f"submission:{appr['approval_id']}"
    ev = Evidence(source=src, kind="computation", quote=text, version=RULE_VERSION, text_range=[0, len(text)], locator={"field": "refusal"})
    data = {"summary": "Not submitted. " + "; ".join(reasons) + ".", "reasons": reasons, "approval_id": appr["approval_id"],
            "charged": False, "label": SANDBOX, "seller_id": b["seller_id"], "amount": engine.money(b["amount_minor"], b["currency"])}
    return Result("haggle", "refused", data, RULE_VERSION, evidence=[ev])


def _order_result(ctx, order: dict, status: str, summary: str, trail: list):
    text = (f"Order {order['order_id']} request {order['request_key']}: {order['state']} "
            f"{engine.fmt(order['amount_minor'], order['currency'])} to {order['payee_ref']}")
    src = f"order:{order['order_id']}"
    ev = Evidence(source=src, kind="ledger", quote=text, version=order.get("created_at", ""), text_range=[0, len(text)],
                  locator={"field": "order"}, note=SANDBOX)
    charges = [c for c in store.all_of(ctx.db, ctx.workspace_id, "sandbox_charge") if c.get("approval_id") == order["approval_id"]]
    data = {"summary": summary, "order": order, "trail": trail, "label": SANDBOX, "charges_for_this_approval": len(charges),
            "real_money": "No real money path exists in this build.", "charged": order["state"] in ("charged", "delivered", "tracking", "dispute", "refunded")}
    return Result("haggle", status, data, RULE_VERSION, evidence=[ev], solved=status == "charged_sandbox")


# ---------------------------------------------------------------- delivery and dispute

def h_delivery(ctx, payload: dict):
    ctx.require_signed_in("track a delivery")
    order = None
    for o in store.all_of(ctx.db, ctx.workspace_id, "order"):
        if o["order_id"] == payload["order_id"]:
            order = o
    if order is None:
        raise PermissionError("no such order in this workspace")
    event = payload.get("event")
    if event not in ("delivered", "trial_passed", "trial_failed", "undelivered", "refund_received"):
        raise InputError("event must be delivered, trial_passed, trial_failed, undelivered or refund_received")
    if order["state"] in ("reserved", "not_charged", "stopped_by_buyer"):
        raise InputError("this order was not charged; there is nothing to track")
    note = str(payload.get("note") or "").strip()[:1000]
    today = now_iso()[:10]
    nxt = []
    if event == "delivered":
        order["state"] = "delivered"
        order["delivery"] = {"at": now_iso(), "note": note}
        nxt = ["Record the inspection or trial result"]
    elif event == "trial_passed":
        order["state"] = "accepted"
        order["trial"] = {"passed": True, "note": note, "at": now_iso()}
        ctx.metric("task_completed", {"kind": "order_accepted", "order_id": order["order_id"], "sandbox": True})
    elif event == "trial_failed":
        order["state"] = "dispute"
        order["trial"] = {"passed": False, "note": note, "at": now_iso()}
        order["dispute"] = {"opened": now_iso(), "reason": note or "trial failed", "steps": ["Ask the seller for a return or refund",
                                                                                              "If refused, open a dispute with the platform"]}
        nxt = order["dispute"]["steps"]
    elif event == "undelivered":
        expected = str(payload.get("expected_by") or order.get("expected_by") or "")
        order["expected_by"] = expected or None
        if expected and today > expected:
            order["state"] = "dispute"
            order["dispute"] = {"opened": now_iso(), "reason": f"not delivered by {expected}",
                                "steps": ["Ask the seller for tracking", "Open a dispute with the platform for non-delivery"]}
            nxt = order["dispute"]["steps"]
        else:
            order["state"] = "tracking"
            order["tracking"] = {"ref": str(payload.get("tracking") or "")[:80], "checked": now_iso()}
            nxt = ["Check tracking again" + (f" after {expected}" if expected else ""), "Open a dispute if it does not arrive"]
    elif event == "refund_received":
        if payload.get("user_confirmed") is not True:
            raise InputError("confirm the refund you actually received (user_confirmed: true)")
        amt = engine.to_minor(payload.get("amount"), order["currency"])
        if amt <= 0 or amt > order["amount_minor"]:
            raise InputError("refund must be more than zero and no more than what was charged")
        order["state"] = "refunded"
        order["refund"] = {"amount_minor": amt, "at": now_iso(), "user_confirmed": True}
        ctx.metric("refund", {"amount_minor": amt, "currency": order["currency"], "user_confirmed": True, "sandbox": True})
    order["events"].append({"at": now_iso(), "event": event, "note": note})
    ctx.after(lambda conn, res: store.put(conn, ctx.workspace_id, "order", order["request_key"], order))
    text = f"{event} recorded for order {order['order_id']} on {today}" + (f": {note}" if note else "")
    src = f"order-event:{order['order_id']}:{len(order['events'])}"
    ev = Evidence(source=src, kind="user_input", quote=text, version=today, text_range=[0, len(text)], locator={"field": event})
    if event in ("trial_failed",) or order["state"] == "dispute":
        _todo_after(ctx, f"haggle:order:{order['order_id']}", f"{order['item'].get('title') or 'Order'}: dispute", "; ".join(nxt), "Open dispute steps", "today")
    elif order["state"] in ("accepted", "refunded"):
        _todo_after(ctx, f"haggle:order:{order['order_id']}", f"{order['item'].get('title') or 'Order'}: {order['state']}", "Receipt kept", "View receipt", "handled")
    return Result("haggle", order["state"], {"summary": f"Order is now {order['state']}.", "order": order, "next_steps": nxt, "label": SANDBOX},
                  RULE_VERSION, evidence=[ev])


# ---------------------------------------------------------------- buyer stop

def h_stop(ctx, payload: dict):
    po_id = payload.get("po_id")
    pos = {}
    for p in store.all_of(ctx.db, ctx.workspace_id, "po_version"):
        if po_id in (None, "", p["po_id"]):
            if p["po_id"] not in pos or p["version"] > pos[p["po_id"]]["version"]:
                pos[p["po_id"]] = p
    if po_id and not pos:
        raise InputError(f"no purchase order {po_id} in this workspace")
    reason = str(payload.get("reason") or "buyer stopped").strip()[:300]
    report = {"stopped_orders": sorted(pos), "approvals_revoked": [], "reservations_released": []}
    with ctx.db.tx() as c:
        for pid, cur in pos.items():
            if cur.get("state") != "stopped":
                nv = {**{k: v for k, v in cur.items() if not k.startswith("_")}, "version": cur["version"] + 1, "state": "stopped",
                      "stopped_at": now_iso(), "stop_reason": reason, "created_at": now_iso()}
                store.put(c, ctx.workspace_id, "po_version", f"{pid}:{nv['version']}", nv)
            for a in store.all_of(c, ctx.workspace_id, "approval"):
                if a["binding"]["po_id"] == pid and a.get("state") == "live":
                    a["state"] = "revoked_by_buyer"
                    store.put(c, ctx.workspace_id, "approval", a["approval_id"], a)
                    report["approvals_revoked"].append(a["approval_id"])
            for r in store.all_of(c, ctx.workspace_id, "reservation"):
                if r["po_id"] == pid and r.get("state") == "reserved":
                    r["state"] = "released"
                    r["released_by"] = "buyer_stop"
                    store.put(c, ctx.workspace_id, "reservation", r["approval_id"], r)
                    report["reservations_released"].append(r["approval_id"])
    text = f"Stopped by the buyer at {now_iso()}: {reason}"
    ev = Evidence(source="buyer-stop", kind="user_input", quote=text, version=now_iso(), text_range=[0, len(text)])
    data = {"summary": f"Stopped. {len(report['approvals_revoked'])} approval(s) revoked, {len(report['reservations_released'])} reservation(s) released. "
                       "Charges already made stay on the receipt; use delivery and dispute for them.", **report, "label": SANDBOX}
    return Result("haggle", "stopped", data, RULE_VERSION, evidence=[ev])


# ---------------------------------------------------------------- export, overview, samples

CSV_FIELDS = ("order_id", "request_key", "state", "seller_id", "payee_ref", "item_title", "product_version", "quantity", "amount",
              "currency", "approval_id", "quote_digest", "receipt_id", "charged_at", "delivery_state", "sandbox")


def receipt_rows(db, ws: str, po_id: str | None = None) -> list:
    rows = []
    for o in store.all_of(db, ws, "order"):
        if po_id and o["po_id"] != po_id:
            continue
        rec = o.get("receipt") or {}
        rows.append({"order_id": o["order_id"], "request_key": o["request_key"], "state": o["state"], "seller_id": o["seller_id"],
                     "payee_ref": o["payee_ref"], "item_title": o["item"].get("title"), "product_version": o["item"].get("product_version"),
                     "quantity": o["item"].get("quantity"), "amount": f"{o['amount_minor'] // 100}.{o['amount_minor'] % 100:02d}",
                     "currency": o["currency"], "approval_id": o["approval_id"], "quote_digest": o["quote_digest"],
                     "receipt_id": rec.get("receipt_id", ""), "charged_at": rec.get("at", ""), "delivery_state": o["state"],
                     "sandbox": "yes, no real money"})
    return rows


def h_export(ctx, payload: dict):
    fmt = payload.get("format", "both")
    if fmt not in ("csv", "json", "both"):
        raise InputError("format must be csv, json or both")
    rows = receipt_rows(ctx.db, ctx.workspace_id, payload.get("po_id"))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_FIELDS, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow(r)
    out = {"label": SANDBOX, "count": len(rows), "note": "Sandbox receipts. No real money moved."}
    if fmt in ("csv", "both"):
        out["csv"] = buf.getvalue()
    if fmt in ("json", "both"):
        out["json"] = rows
    return out


def h_overview(ctx, payload: dict):
    ws = ctx.workspace_id
    pos = {}
    for p in store.all_of(ctx.db, ws, "po_version"):
        pos.setdefault(p["po_id"], []).append(_public_po(p))
    threads = []
    for t in store.all_of(ctx.db, ws, "thread"):
        vs = store.quote_versions(ctx.db, ws, t["thread_id"])
        threads.append({**t, "versions": [{k: v.get(k) for k in ("version", "digest", "total_minor", "currency", "status", "valid_until",
                                                                  "seller_id", "display_name", "product_version", "eval_result_id", "received_at")}
                                          for v in vs]})
    return {"purchase_orders": {k: sorted(v, key=lambda p: p["version"]) for k, v in pos.items()}, "threads": threads,
            "approvals": store.all_of(ctx.db, ws, "approval"), "orders": store.all_of(ctx.db, ws, "order"),
            "sandbox_ledger": store.all_of(ctx.db, ws, "sandbox_charge"), "label": SANDBOX}


def h_metrics(ctx, payload: dict):
    """This workspace's Haggle product metrics (plan p.11): counts per metric, and the counted savings."""
    rows = ctx.db.query("SELECT name, value_json FROM metrics WHERE workspace_id=? AND product='haggle' ORDER BY rowid", (ctx.workspace_id,))
    counts = {n: 0 for n in ledger.METRIC_NAMES}
    saved = {}
    for r in rows:
        counts[r["name"]] = counts.get(r["name"], 0) + 1
        if r["name"] == "saving":
            v = json.loads(r["value_json"])
            saved[v.get("currency") or "USD"] = saved.get(v.get("currency") or "USD", 0) + int(v.get("amount_minor") or 0)
    return {"counts": counts, "savings": {c: engine.money(m, c) for c, m in sorted(saved.items())}, "label": SANDBOX,
            "definitions": {"task_completed": "a quote evaluated, quotes compared, a quote approved, or an order accepted after delivery",
                            "next_use": "this workspace started another purchase order after its first",
                            "payment": "a sandbox charge (no real money)", "refund": "a refund you confirmed",
                            "saving": "a traceable same-spec, same-fee-basis price drop from the first valid quote; rejected or "
                                      "expired quotes and list prices never count"}}


def h_samples(ctx, payload: dict):
    return samples.all_samples()


EVIDENCE_DIR = __import__("pathlib").Path(__file__).resolve().parent.parent.parent / "evidence" / "haggle"
EVAL_BATCHES = ("demo", "sessions-150", "comparison", "stress", "injections", "drills")


def evaluation_summary(evidence_dir=None) -> dict:
    """Numbers for the first screen, read only from evidence files written by eval/haggle/run.py.
    A batch that was not run, or ran with zero samples, shows "Pending evaluation" (plan p.10)."""
    base = __import__("pathlib").Path(evidence_dir) if evidence_dir else EVIDENCE_DIR
    out = {"batches": {}, "simulated": True, "note": "Synthetic, fictional sessions with a simulated model. 0 of N means no error was seen in that batch."}
    for name in EVAL_BATCHES:
        f = base / f"{name}.json"
        if not f.exists():
            out["batches"][name] = {"state": "Pending evaluation"}
            continue
        try:
            ev = json.loads(f.read_text())
        except ValueError:
            out["batches"][name] = {"state": "Pending evaluation", "why": "evidence file unreadable"}
            continue
        if not ev.get("denominator"):
            out["batches"][name] = {"state": "Pending evaluation", "why": "zero samples"}
            continue
        out["batches"][name] = {"state": "measured", "denominator": ev["denominator"], "measured": ev["measured"], "met": ev["met"],
                                "targets": ev["targets"], "rule_version": ev["rule_version"], "dataset_version": ev["dataset_version"],
                                "sample_source": ev["sample_source"], "simulated_model": ev["simulated_model"],
                                "file": f"evidence/haggle/{name}.json"}
    return out


def h_evaluation(ctx, payload: dict):
    return evaluation_summary()


# ---------------------------------------------------------------- product

PRODUCT = Product(
    name="haggle", title="Haggle", rule_version=RULE_VERSION,
    endpoints=[
        Endpoint("POST", "/quotes/evaluate", h_evaluate, "evaluate_quote", required=("quote",), samples=_evaluate_samples,
                 public_doc="check a seller quote against your purchase order"),
        Endpoint("POST", "/haggle/orders", h_create_po, "create_purchase_order", required=("purchase_order",),
                 public_doc="create or version a purchase order"),
        Endpoint("POST", "/haggle/quotes/compare", h_compare, "compare_quotes", required=("quotes",),
                 public_doc="compare several seller quotes"),
        Endpoint("POST", "/haggle/verify", h_verify, "verify_acceptance", required=("thread_id", "kind", "passed", "log"),
                 public_doc="record a trial call or delivery sample result"),
        Endpoint("POST", "/haggle/decide", h_decide, "decide_quote", required=("evaluation_id", "decision"),
                 public_doc="reject, keep negotiating or ask for terms"),
        Endpoint("POST", "/haggle/approve", h_approve, "approve_quote", needs_account=True, required=("evaluation_id", "confirm"),
                 public_doc="approve a quote in the sandbox"),
        Endpoint("POST", "/haggle/submit", h_submit, "submit_order", needs_account=True,
                 required=("approval_id", "request_key", "seller_checkout"), public_doc="submit an approved quote in the sandbox"),
        Endpoint("POST", "/haggle/delivery", h_delivery, "record_delivery", needs_account=True, required=("order_id", "event"),
                 public_doc="record delivery, trial, non-delivery or refund"),
        Endpoint("POST", "/haggle/stop", h_stop, "stop_buying", public_doc="stop buying at any time"),
        Endpoint("POST", "/haggle/receipts/export", h_export, "export_receipts", returns_result=False,
                 public_doc="export sandbox receipts as CSV and JSON"),
        Endpoint("POST", "/haggle/overview", h_overview, "view_purchases", returns_result=False,
                 public_doc="list purchase orders, quotes, approvals and orders"),
        Endpoint("POST", "/haggle/samples", h_samples, "get_samples", returns_result=False, public_doc="fictional sample payloads"),
        Endpoint("POST", "/haggle/metrics", h_metrics, "view_metrics", returns_result=False,
                 public_doc="this workspace's product metrics: completions, next use, sandbox payments, refunds, savings"),
        Endpoint("POST", "/haggle/evaluation", h_evaluation, "view_evaluation", returns_result=False,
                 public_doc="evaluation numbers from the evidence files, or Pending evaluation"),
    ],
    on_superseded=on_superseded,
)
