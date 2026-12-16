"""Dossiers and hand-offs between products (plan p.2, p.8).

One purchase gets one dossier. A hand-off proposes the exact fields it would carry to the next
product; nothing passes until the user confirms, only the listed fields pass, and unlinking never
touches the original records.

- A hand-off accepted without a dossier gets one by itself, titled from the item, holding the source result;
  the receiving product's result joins it when that product is called with the `handoff_id` (core/kit.py).
- Receiving products read what crossed with accepted_fields(db, workspace_id, handoff_id, to_product): the fields
  come back only when that hand-off is in this workspace, was accepted and goes to that product.
"""
from __future__ import annotations

import hashlib
import json

from .ids import new_id, now_iso

ROLES = ("quote", "terms", "policy", "order", "item", "evidence")
# the role a product's result plays in a purchase record
PRODUCT_ROLE = {"haggle": "quote", "fineprint": "terms", "policybook": "policy", "returnby": "order", "recallcheck": "item"}
TITLE_FIELDS = ("item_title", "product_name", "title", "document_title", "merchant_name", "seller_name", "merchant_id")

# Fields each hand-off may carry. Anything not listed never crosses.
HANDOFF_FIELDS = {
    ("haggle", "fineprint"): ["seller_id", "item_title", "quote_version", "contract_ref"],
    ("haggle", "returnby"): ["seller_id", "seller_name", "item_title", "final_total", "order_date", "channel", "merchant_id"],
    ("haggle", "policybook"): ["merchant_id", "channel", "order_date"],
    ("fineprint", "returnby"): ["document_ref", "renewal_clause_page", "cancel_notice_days"],
    ("fineprint", "subscriptions"): ["document_ref", "document_version", "notice_method", "cancel_notice_days"],
    ("policybook", "returnby"): ["merchant_id", "policy_version", "channel"],
    ("returnby", "recallcheck"): ["item_title", "brand", "model", "product_name"],
    ("returnby", "policybook"): ["merchant_id", "channel", "order_date"],
}


class HandoffError(ValueError):
    pass


def create(db, workspace_id: str, title: str) -> str:
    did = new_id("dos")
    with db.tx() as c:
        c.execute("INSERT INTO dossiers VALUES (?,?,?,?)", (did, workspace_id, title[:120], now_iso()))
    return did


def attach(conn, workspace_id: str, dossier_id: str, product: str, role: str | None, result_id: str) -> str:
    role = role or PRODUCT_ROLE.get(product, "evidence")
    if role not in ROLES:
        raise HandoffError(f"unknown role {role}")
    own = conn.execute("SELECT 1 FROM dossiers WHERE dossier_id=? AND workspace_id=?", (dossier_id, workspace_id)).fetchone()
    if own is None:
        raise PermissionError("no such dossier in this workspace")
    item = new_id("ditem")
    conn.execute("INSERT INTO dossier_items VALUES (?,?,?,?,?,?,?,NULL)",
                 (item, dossier_id, workspace_id, product, role, result_id, now_iso()))
    conn.execute("UPDATE results SET dossier_id=? WHERE result_id=? AND workspace_id=?", (dossier_id, result_id, workspace_id))
    return item


def propose(db, workspace_id: str, from_result: dict, to_product: str, values: dict, dossier_id: str | None = None) -> dict:
    """Show the user what would be carried. `values` are candidate fields from the source result."""
    allowed = HANDOFF_FIELDS.get((from_result["product"], to_product))
    if allowed is None:
        raise HandoffError(f"no hand-off from {from_result['product']} to {to_product}")
    fields = {k: values[k] for k in allowed if k in values and values[k] not in (None, "")}
    hid = new_id("hand")
    with db.tx() as c:
        c.execute("INSERT INTO handoffs VALUES (?,?,?,?,?,?,?,NULL,?,NULL)",
                  (hid, workspace_id, from_result["result_id"], to_product, json.dumps(fields, sort_keys=True),
                   "proposed", now_iso(), dossier_id))
    return {"handoff_id": hid, "question": f"Link this {from_result['product']} record to {to_product}?",
            "fields": fields, "not_carried": sorted(set(values) - set(fields))}


def _title_for(conn, from_result: str, fields: dict) -> str:
    """A purchase title from the item: a name in the passed fields, then in the source result, then the merchant id."""
    named = [k for k in TITLE_FIELDS if k != "merchant_id"]
    for k in named:
        if isinstance(fields.get(k), str) and fields[k].strip():
            return fields[k].strip()
    row = conn.execute("SELECT product, body_json FROM results WHERE result_id=?", (from_result,)).fetchone()
    data = ((json.loads(row["body_json"]) or {}).get("data") or {}) if row is not None else {}
    for k in named:
        if isinstance(data.get(k), str) and data[k].strip():
            return data[k].strip()
    mid = fields.get("merchant_id") or data.get("merchant_id")
    if isinstance(mid, str) and mid.strip():
        return "Purchase from " + mid.strip().replace("-", " ").title()
    return f"Purchase from a {row['product']} result" if row is not None else "Purchase"


def decide(db, workspace_id: str, handoff_id: str, accept: bool) -> dict:
    """Record the user's yes or no. A yes without a dossier creates one, titled from the item, holding the source result."""
    created = None
    with db.tx() as c:
        row = c.execute("SELECT * FROM handoffs WHERE handoff_id=? AND workspace_id=?", (handoff_id, workspace_id)).fetchone()
        if row is None:
            raise PermissionError("no such hand-off in this workspace")
        if row["state"] != "proposed":
            raise HandoffError(f"hand-off already {row['state']}")
        state = "accepted" if accept else "declined"
        c.execute("UPDATE handoffs SET state=?, decided_at=? WHERE handoff_id=?", (state, now_iso(), handoff_id))
        fields = json.loads(row["fields_json"])
        dossier_id = row["dossier_id"]
        if accept:
            src = c.execute("SELECT product, dossier_id FROM results WHERE result_id=? AND workspace_id=?",
                            (row["from_result"], workspace_id)).fetchone()
            if dossier_id is None and src is not None and src["dossier_id"]:
                dossier_id = src["dossier_id"]          # the source result already belongs to a purchase
            if dossier_id is None:
                dossier_id = new_id("dos")
                c.execute("INSERT INTO dossiers VALUES (?,?,?,?)", (dossier_id, workspace_id, _title_for(c, row["from_result"], fields)[:120], now_iso()))
                created = dossier_id
            c.execute("UPDATE handoffs SET dossier_id=? WHERE handoff_id=?", (dossier_id, handoff_id))
            if src is not None:
                have = c.execute("SELECT 1 FROM dossier_items WHERE dossier_id=? AND result_id=? AND unlinked_at IS NULL",
                                 (dossier_id, row["from_result"])).fetchone()
                if have is None:
                    attach(c, workspace_id, dossier_id, src["product"], None, row["from_result"])
    out = {"handoff_id": handoff_id, "state": state, "fields": fields if accept else {}}
    if accept:
        out["dossier_id"] = dossier_id
        out["dossier_created"] = created is not None
    return out


def accepted_fields(db, workspace_id: str, handoff_id: str, to_product: str) -> dict:
    """The fields a receiving product may use. Raises PermissionError unless the hand-off is in this workspace, its
    state is 'accepted' and it goes to `to_product`. `db` may be the Database or an open connection."""
    q = "SELECT to_product, state, fields_json FROM handoffs WHERE handoff_id=? AND workspace_id=?"
    row = db.execute(q, (handoff_id or "", workspace_id)).fetchone() if hasattr(db, "execute") else db.one(q, (handoff_id or "", workspace_id))
    if row is None:
        raise PermissionError("no such hand-off in this workspace")
    if row["to_product"] != to_product:
        raise PermissionError(f"this hand-off goes to {row['to_product']}, not {to_product}")
    if row["state"] != "accepted":
        raise PermissionError(f"this hand-off is {row['state']}; only fields the user accepted can be used")
    return json.loads(row["fields_json"])


def attach_received(conn, workspace_id: str, handoff_id: str, to_product: str, result_id: str) -> str | None:
    """Put the receiving product's result into the hand-off's dossier (called by the gateway after the result is stored)."""
    row = conn.execute("SELECT dossier_id, to_product, state FROM handoffs WHERE handoff_id=? AND workspace_id=?",
                       (handoff_id, workspace_id)).fetchone()
    if row is None or row["state"] != "accepted" or row["to_product"] != to_product or not row["dossier_id"]:
        return None
    return attach(conn, workspace_id, row["dossier_id"], to_product, None, result_id)


def _originals(conn, workspace_id: str, handoff_id: str, from_result: str) -> dict:
    """Hash of every original result tied to a hand-off: the source and every result produced with its handoff_id."""
    rows = conn.execute("SELECT result_id, status, stale, stale_reason, frozen, body_json, input_json FROM results WHERE workspace_id=? "
                        "AND (result_id=? OR input_json LIKE ?) ORDER BY result_id", (workspace_id, from_result, f'%"{handoff_id}"%')).fetchall()
    return {r["result_id"]: hashlib.sha256("|".join(str(r[k]) for k in ("status", "stale", "stale_reason", "frozen", "body_json",
                                                                         "input_json")).encode()).hexdigest() for r in rows}


def unlink(db, workspace_id: str, handoff_id: str) -> dict:
    """Unlink an accepted hand-off. originals_changed is measured: the original results are hashed before and after."""
    with db.tx() as c:
        row = c.execute("SELECT from_result FROM handoffs WHERE handoff_id=? AND workspace_id=? AND state='accepted'",
                        (handoff_id, workspace_id)).fetchone()
        if row is None:
            raise HandoffError("only an accepted hand-off can be unlinked")
        before = _originals(c, workspace_id, handoff_id, row["from_result"])
        c.execute("UPDATE handoffs SET state='unlinked', unlinked_at=? WHERE handoff_id=? AND workspace_id=? AND state='accepted'",
                  (now_iso(), handoff_id, workspace_id))
        after = _originals(c, workspace_id, handoff_id, row["from_result"])
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    return {"handoff_id": handoff_id, "state": "unlinked", "originals_checked": len(before), "originals_changed": len(changed),
            "changed_results": changed}


def unlink_item(db, workspace_id: str, item_id: str):
    with db.tx() as c:
        c.execute("UPDATE dossier_items SET unlinked_at=? WHERE item_id=? AND workspace_id=?", (now_iso(), item_id, workspace_id))


def view(db, workspace_id: str, dossier_id: str) -> dict:
    d = db.one("SELECT * FROM dossiers WHERE dossier_id=? AND workspace_id=?", (dossier_id, workspace_id))
    if d is None:
        raise PermissionError("no such dossier in this workspace")
    items = [dict(r) for r in db.query("SELECT * FROM dossier_items WHERE dossier_id=? AND workspace_id=? ORDER BY linked_at",
                                       (dossier_id, workspace_id))]
    hands = [dict(r) for r in db.query("SELECT * FROM handoffs WHERE dossier_id=? AND workspace_id=? ORDER BY created_at",
                                       (dossier_id, workspace_id))]
    for h in hands:
        h["fields"] = json.loads(h.pop("fields_json"))
    return {"dossier": dict(d), "items": items, "handoffs": hands}


def list_all(db, workspace_id: str) -> dict:
    """Every dossier of the workspace, with item counts, and every hand-off still waiting for the user's decision."""
    rows = db.query("SELECT d.dossier_id, d.title, d.created_at, "
                    "(SELECT COUNT(*) FROM dossier_items i WHERE i.dossier_id=d.dossier_id AND i.unlinked_at IS NULL) AS items "
                    "FROM dossiers d WHERE d.workspace_id=? ORDER BY d.created_at DESC", (workspace_id,))
    pend = [dict(r) for r in db.query("SELECT h.*, r.product AS from_product FROM handoffs h LEFT JOIN results r ON r.result_id=h.from_result "
                                      "WHERE h.workspace_id=? AND h.state='proposed' ORDER BY h.created_at", (workspace_id,))]
    for h in pend:
        h["fields"] = json.loads(h.pop("fields_json"))
    return {"dossiers": [dict(r) for r in rows], "pending_links": pend}
