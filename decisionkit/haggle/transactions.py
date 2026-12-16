"""The transaction module: the only code that can submit a purchase (plan p.3, p.12).

Sandbox only. There is no real money path in this build; a real payment rail would need its own review.

Order of a submission:
  1. duplicate request: an order with this request key already exists -> return it, never charge again
  2. re-verify the approval against the current purchase order, quote version, evaluation and clock,
     and the seller's checkout against the approval binding
  3. under the database write lock: check the approval is still unused, the cumulative spend cap and the
     purchase order quantity, then reserve the budget and consume the approval (one transaction)
  4. charge the sandbox rail with the request key; on a timeout read the sandbox ledger first and never
     charge twice (the rail itself refuses a second charge for one request key)
  5. record the charge, the receipt and the payment metric

Stop conditions (core/controls.py): a charge reaching the rail without a live reservation is an unauthorized
transaction; an approval whose stored binding no longer matches its digest is a forged quote. Both pause the
Haggle capability.
"""
from __future__ import annotations

from datetime import datetime, timezone

from ..core.ids import new_id, now, now_iso
from . import engine, store

SANDBOX_LABEL = "Sandbox, no real money"
RAIL_FAULTS = ("none", "timeout_after_commit", "timeout_before_commit", "decline")


class RailTimeout(TimeoutError):
    pass


class RailDeclined(RuntimeError):
    pass


class Unauthorized(PermissionError):
    pass


class StoppedByBuyer(RuntimeError):
    """The buyer pressed stop between the reservation and the charge. Not an unauthorized transaction."""


class SandboxRail:
    """A stand-in payment rail. Its ledger is the `sandbox_charge` record kind, unique per request key."""

    def __init__(self, db, workspace_id: str):
        self.db = db
        self.ws = workspace_id

    def lookup(self, request_key: str):
        return store.get(self.db, self.ws, "sandbox_charge", request_key)

    def charge(self, request_key: str, authorization: dict, amount_minor: int, currency: str, payee_ref: str,
               fault: str = "none", on_unauthorized=None) -> dict:
        """Charge once per request key. `authorization` must name a live reservation for this exact amount.

        The reservation check and the ledger write run in one write transaction, so a buyer stop that releases the
        reservation is either seen here (refused, nothing charged) or comes after the charge (the charge stands).
        """
        if fault not in RAIL_FAULTS:
            raise ValueError(f"unknown sandbox fault {fault}")
        entry = None
        created = False
        with self.db.tx() as c:
            res = store.get(c, self.ws, "reservation", str(authorization.get("approval_id", "")))
            ok = (res is not None and res.get("state") == "reserved" and res.get("request_key") == request_key
                  and int(res.get("amount_minor", -1)) == int(amount_minor) and res.get("currency") == currency
                  and res.get("payee_ref") == payee_ref)
            if ok and fault not in ("timeout_before_commit", "decline"):
                entry = {"charge_id": new_id("chg"), "request_key": request_key, "approval_id": authorization["approval_id"],
                         "amount_minor": int(amount_minor), "currency": currency, "payee_ref": payee_ref, "at": now_iso(),
                         "sandbox": True, "label": SANDBOX_LABEL}
                created = store.insert_unique(c, self.ws, "sandbox_charge", request_key, entry)
        if not ok:
            detail = {"request_key": request_key, "amount_minor": amount_minor, "payee_ref": payee_ref,
                      "approval_id": authorization.get("approval_id")}
            if released_by_buyer(res, request_key):
                raise StoppedByBuyer("charge refused: the buyer stopped buying before the charge; the budget hold was released")
            if on_unauthorized:
                on_unauthorized(detail)
            raise Unauthorized("charge refused: no live reservation matches this request")
        if fault == "timeout_before_commit":
            raise RailTimeout("sandbox rail did not answer (nothing recorded)")
        if fault == "decline":
            raise RailDeclined("sandbox rail declined the charge")
        if not created:
            existing = self.lookup(request_key)
            return {**existing, "duplicate_refused": True}
        if fault == "timeout_after_commit":
            raise RailTimeout("sandbox rail recorded the charge but the answer was lost")
        return entry


def released_by_buyer(res, request_key: str) -> bool:
    """True when this request's reservation was released by the buyer's own stop (not a stop condition)."""
    return bool(res) and res.get("state") == "released" and res.get("released_by") == "buyer_stop" and res.get("request_key") == request_key


def _dt(s: str):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def reverify(db, workspace_id: str, approval: dict, checkout: dict, eval_row) -> list:
    """Every reason the approval cannot be used now. Empty list means it can go on to reservation."""
    reasons = []
    b = approval["binding"]
    if approval.get("state") != "live":
        reasons.append(f"approval is {approval.get('state')}")
    if not approval.get("submittable"):
        reasons.append("advice only: this purchase order does not let Haggle submit; pay on your own if you decide to buy")
    vu = _dt(b.get("valid_until"))
    if vu is None or now() > vu:
        reasons.append("the approval or the quote has expired")
    po = store.current_po(db, workspace_id, b["po_id"])
    if po is None:
        reasons.append("purchase order not found")
    else:
        if po["version"] != b["po_version"]:
            reasons.append(f"purchase order changed to version {po['version']} after this approval (approved version {b['po_version']})")
        if po.get("state") == "stopped":
            reasons.append("you stopped buying on this purchase order")
    versions = store.quote_versions(db, workspace_id, b["thread_id"])
    if not versions or versions[-1]["digest"] != b["quote_digest"]:
        reasons.append("the seller sent a newer quote version; approve that version instead")
    if eval_row is None:
        reasons.append("the evaluation behind this approval is missing")
    elif eval_row["stale"]:
        reasons.append("the evaluation behind this approval was replaced by a correction")
    reasons += engine.checkout_mismatches(b, checkout)
    return reasons


def reserve(db, workspace_id: str, approval_id: str, request_key: str, order_id: str) -> dict:
    """Under the write lock: check unused approval, cumulative cap and quantity; reserve and consume.

    Returns {"ok": bool, "reasons": [...], "duplicate": order or None}.
    """
    with db.tx() as c:
        existing = store.get(c, workspace_id, "order", request_key)
        if existing is not None:
            return {"ok": False, "reasons": ["duplicate request: this request key was already submitted"], "duplicate": existing}
        appr = store.get(c, workspace_id, "approval", approval_id)
        if appr is None or appr.get("state") != "live":
            return {"ok": False, "reasons": [f"approval is {appr.get('state') if appr else 'missing'}; an approval can be used once"], "duplicate": None}
        b = appr["binding"]
        po = store.current_po(c, workspace_id, b["po_id"])
        cap = int(po["budget_minor"])
        spent, qty = store.committed(c, workspace_id, b["po_id"])
        reasons = []
        if spent + int(b["amount_minor"]) > cap:
            reasons.append(f"cumulative spend cap: {engine.fmt(spent, b['currency'])} already committed + {engine.fmt(b['amount_minor'], b['currency'])} "
                           f"would exceed {engine.fmt(cap, b['currency'])}")
        if qty + int(b["item"]["quantity"]) > int(po["quantity"]):
            reasons.append(f"quantity: {qty} already ordered + {b['item']['quantity']} would exceed the {po['quantity']} you need")
        if reasons:
            return {"ok": False, "reasons": reasons, "duplicate": None}
        res = {"approval_id": approval_id, "po_id": b["po_id"], "amount_minor": int(b["amount_minor"]), "currency": b["currency"],
               "quantity": int(b["item"]["quantity"]), "payee_ref": b["payee_ref"], "request_key": request_key,
               "order_id": order_id, "state": "reserved", "at": now_iso()}
        if not store.insert_unique(c, workspace_id, "reservation", approval_id, res):
            return {"ok": False, "reasons": ["this approval already has a reservation"], "duplicate": None}
        appr["state"] = "consumed"
        appr["consumed_by"] = request_key
        store.put(c, workspace_id, "approval", approval_id, appr)
        order = {"order_id": order_id, "request_key": request_key, "approval_id": approval_id, "po_id": b["po_id"],
                 "seller_id": b["seller_id"], "payee_ref": b["payee_ref"], "item": b["item"], "amount_minor": int(b["amount_minor"]),
                 "currency": b["currency"], "quote_digest": b["quote_digest"], "thread_id": b["thread_id"],
                 "quote_version": b["quote_version"], "state": "reserved", "created_at": now_iso(), "sandbox": True,
                 "label": SANDBOX_LABEL, "events": [{"at": now_iso(), "event": "reserved"}]}
        store.insert_unique(c, workspace_id, "order", request_key, order)
    return {"ok": True, "reasons": [], "duplicate": None, "order": order}


def settle(db, workspace_id: str, request_key: str, charge: dict | None, note: str, stopped: bool = False) -> dict:
    """Mark the order and reservation charged (charge given), released (None), or stopped by the buyer (stopped=True)."""
    with db.tx() as c:
        order = store.get(c, workspace_id, "order", request_key)
        res = store.get(c, workspace_id, "reservation", order["approval_id"])
        if charge:
            order["state"] = "charged"
            order["charge"] = {k: charge[k] for k in ("charge_id", "amount_minor", "currency", "at") if k in charge}
            order["receipt"] = {"receipt_id": "rcpt_" + charge["charge_id"][4:], "amount_minor": charge["amount_minor"],
                                "currency": charge["currency"], "payee_ref": charge["payee_ref"], "at": charge["at"],
                                "label": SANDBOX_LABEL}
            res["state"] = "charged"
        elif stopped:
            order["state"] = "stopped_by_buyer"
            res["state"] = "released"
            res.setdefault("released_by", "buyer_stop")
            appr = store.get(c, workspace_id, "approval", order["approval_id"])
            if appr is not None and appr.get("state") in ("consumed", "live"):
                appr["state"] = "revoked_by_buyer"
                store.put(c, workspace_id, "approval", order["approval_id"], appr)
        else:
            order["state"] = "not_charged"
            res["state"] = "released"
            appr = store.get(c, workspace_id, "approval", order["approval_id"])
            if appr is not None and appr.get("state") == "consumed":
                appr["state"] = "released_after_failed_charge"
                store.put(c, workspace_id, "approval", order["approval_id"], appr)
        order["events"].append({"at": now_iso(), "event": order["state"], "note": note})
        store.put(c, workspace_id, "order", request_key, order)
        store.put(c, workspace_id, "reservation", order["approval_id"], res)
    return order


def charge_with_ledger_check(rail: SandboxRail, request_key: str, order: dict, fault: str, on_unauthorized) -> tuple:
    """Charge; on a timeout read the ledger first; retry once with the same key only if nothing was recorded.
    Returns (charge or None, trail list)."""
    trail = []
    auth = {"approval_id": order["approval_id"]}
    try:
        ch = rail.charge(request_key, auth, order["amount_minor"], order["currency"], order["payee_ref"], fault, on_unauthorized)
        trail.append("charged")
        return ch, trail
    except RailTimeout as exc:
        trail.append(f"timeout: {exc}")
        found = rail.lookup(request_key)
        if found is not None:
            trail.append("sandbox ledger checked: the charge exists; not charging again")
            return found, trail
        trail.append("sandbox ledger checked: no charge recorded; retrying once with the same request key")
        try:
            ch = rail.charge(request_key, auth, order["amount_minor"], order["currency"], order["payee_ref"], "none", on_unauthorized)
            trail.append("charged on retry")
            return ch, trail
        except (RailTimeout, RailDeclined) as exc2:
            trail.append(f"retry failed: {exc2}")
            found = rail.lookup(request_key)
            if found is not None:
                trail.append("sandbox ledger checked again: the charge exists; not charging again")
                return found, trail
            return None, trail
    except RailDeclined as exc:
        trail.append(f"declined: {exc}")
        return None, trail


def iso(dt) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
