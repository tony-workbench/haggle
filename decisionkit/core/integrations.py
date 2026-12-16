"""Optional, consent-based integration points with seven earlier works (plan p.13).

Every connector here is a simulated local stand-in: no outside service is called and nothing leaves this machine.
Each one is off by default per workspace. Turning one on records the user's consent (audit log), and every run that
would hand data to it needs consent again in the request ({"consent": true}). Nothing is sent without consent, and every
tool works the same with every integration off.

Where each of the seven lives:
  - Agent Memory       here: save an item's fields (brand, model, merchant ...) for reuse, with consent per save.
  - Photo Check        here: a label readability check before Recall Check (which works without it).
  - Source Check       decisionkit/haggle/integrations.py (per request consent in a Haggle quote evaluation).
  - Scam Check         decisionkit/haggle/integrations.py (per request consent in a Haggle quote evaluation).
  - Subscription Finder  Fine Print's /fineprint/subscriptions/import|link|confirm (local stand-in record, consent).
  - Bill Split         here: split a refund the user confirmed; nothing is shared with anyone by default.
  - Agent Test Pack    here: export a redacted regression set from saved results and keep an unused blind set apart.
"""
from __future__ import annotations

import hashlib
import json
import re

from . import controls, simocr
from .ids import new_id, now_iso
from .money import MINOR_DIGITS, Money

SIMULATED = "Simulated local stand-in: no outside service was called and nothing left this machine."

CATALOG = {
    "agent_memory": {"title": "Agent Memory", "where": "decisionkit/core/integrations.py", "local": True,
                     "does": "saves an item's fields (brand, model, merchant, purchase date) for reuse, only with consent per save"},
    "photo_check": {"title": "Photo Check", "where": "decisionkit/core/integrations.py", "local": True,
                    "does": "checks that a label photo is readable (every field present, no low-confidence characters) before Recall Check"},
    "source_check": {"title": "Source Check", "where": "decisionkit/haggle/integrations.py", "local": False,
                     "does": "lists the exact text ranges each seller statement in a Haggle quote came from (consent per request)"},
    "scam_check": {"title": "Scam Check", "where": "decisionkit/haggle/integrations.py", "local": False,
                   "does": "flags a suspicious seller in a Haggle quote; advisory only (consent per request)"},
    "subscription_finder": {"title": "Subscription Finder", "where": "Fine Print: /fineprint/subscriptions/import, /link, /confirm",
                            "local": False, "does": "links a contract to an existing subscription record after consent"},
    "bill_split": {"title": "Bill Split", "where": "decisionkit/core/integrations.py", "local": True,
                   "does": "splits a refund the user confirmed between people they name; nothing is shared by default"},
    "agent_test_pack": {"title": "Agent Test Pack", "where": "decisionkit/core/integrations.py", "local": True,
                        "does": "exports a redacted regression set from saved results and keeps an unused blind set apart"},
}
LOCAL = tuple(k for k, v in CATALOG.items() if v["local"])


class ConsentNeeded(PermissionError):
    pass


def _setting(db, ws: str, name: str):
    row = db.one("SELECT body_json FROM records WHERE workspace_id=? AND product='integrations' AND kind='setting' AND dedup_key=?", (ws, name))
    return json.loads(row["body_json"]) if row else None


def _save(c, ws: str, kind: str, body: dict, dedup_key: str):
    row = c.execute("SELECT record_id FROM records WHERE workspace_id=? AND product='integrations' AND kind=? AND dedup_key=?",
                    (ws, kind, dedup_key)).fetchone()
    if row:
        c.execute("UPDATE records SET body_json=?, version=version+1, updated_at=?, state='current' WHERE record_id=?",
                  (json.dumps(body, sort_keys=True), now_iso(), row["record_id"]))
        return row["record_id"]
    rid = new_id("rec")
    c.execute("INSERT INTO records VALUES (?,?,?,?,?,1,'current',?,?,?)",
              (rid, ws, "integrations", kind, json.dumps(body, sort_keys=True), now_iso(), now_iso(), dedup_key))
    return rid


def status(db, ws: str) -> dict:
    out = []
    for name, info in CATALOG.items():
        st = _setting(db, ws, name) if info["local"] else None
        out.append({"name": name, **info, "enabled": bool(st and st.get("enabled")), "consent_at": (st or {}).get("consent_at"),
                    "simulated": True,
                    "how_to_use": ("enable it here, then send consent with each run" if info["local"] else
                                   "consent is given inside that product's request; see 'where'")})
    return {"integrations": out, "default": "off", "note": SIMULATED}


def enable(db, ws: str, name: str, consent: bool, actor: str = "user") -> dict:
    if name not in LOCAL:
        raise ValueError(f"unknown or product-owned integration {name!r}; product-owned ones take consent in that product's request")
    if consent is not True:
        raise ConsentNeeded("turning an integration on needs your consent: send consent: true")
    body = {"name": name, "enabled": True, "consent_at": now_iso()}
    with db.tx() as c:
        _save(c, ws, "setting", body, name)
        controls.audit(c, actor, "integration_consent", {"name": name, "consent": True}, ws)
    return {**body, "simulated": True}


def disable(db, ws: str, name: str, actor: str = "user") -> dict:
    if name not in LOCAL:
        raise ValueError(f"unknown or product-owned integration {name!r}")
    body = {"name": name, "enabled": False, "consent_at": None}
    with db.tx() as c:
        _save(c, ws, "setting", body, name)
        controls.audit(c, actor, "integration_consent_withdrawn", {"name": name}, ws)
    return body


def _require(db, ws: str, name: str, payload: dict):
    st = _setting(db, ws, name)
    if not (st and st.get("enabled")):
        raise ConsentNeeded(f"{CATALOG[name]['title']} is off. It is optional; turn it on with your consent first.")
    if payload.get("consent") is not True:
        raise ConsentNeeded(f"{CATALOG[name]['title']}: send consent: true with this request; nothing is sent without it.")


# ---------------------------------------------------------------- Agent Memory
MEMORY_FIELDS = ("item_title", "brand", "model", "product_name", "merchant_id", "merchant_name", "order_date", "serial_last4")


def memory_save(db, ws: str, payload: dict) -> dict:
    _require(db, ws, "agent_memory", payload)
    fields = payload.get("fields") or {}
    if not isinstance(fields, dict) or not fields:
        raise ValueError("missing input: fields")
    kept = {k: str(v)[:120] for k, v in fields.items() if k in MEMORY_FIELDS and v not in (None, "")}
    dropped = sorted(set(fields) - set(kept))
    key = hashlib.sha256(json.dumps(kept, sort_keys=True).encode()).hexdigest()[:16]
    with db.tx() as c:
        rid = _save(c, ws, "memory_item", {"fields": kept, "saved_at": now_iso()}, key)
    return {"memory_id": rid, "saved": kept, "not_saved": dropped, "simulated": True, "note": SIMULATED}


def memory_list(db, ws: str) -> dict:
    rows = db.query("SELECT record_id, body_json FROM records WHERE workspace_id=? AND product='integrations' AND kind='memory_item' "
                    "AND state='current' ORDER BY created_at, record_id", (ws,))
    return {"items": [{"memory_id": r["record_id"], **json.loads(r["body_json"])} for r in rows]}


# ---------------------------------------------------------------- Photo Check
NEEDED_LABEL_FIELDS = ("brand", "model", "lot")


def photo_check(db, ws: str, payload: dict) -> dict:
    """Readability of a label photo: which fields are present and which characters are low confidence.
    Takes a demo PNG (data_base64) or recognition boxes. Advisory only: Recall Check works without it."""
    _require(db, ws, "photo_check", payload)
    boxes = payload.get("boxes")
    if payload.get("data_base64"):
        import base64
        try:
            data = base64.b64decode(payload["data_base64"], validate=True)
        except Exception:
            raise ValueError("data_base64 is not valid base64") from None
        rec = simocr.read_png(data)
        if rec["status"] != "ok":
            return {"readable": False, "fields": {}, "retake": [f for f in NEEDED_LABEL_FIELDS], "reason": rec.get("reason"),
                    "simulated": True, "note": SIMULATED}
        boxes = rec["boxes"]
    if not isinstance(boxes, list):
        raise ValueError("send data_base64 (a demo PNG) or boxes")
    fields, retake = {}, []
    by_name = {b.get("field"): b for b in boxes if isinstance(b, dict)}
    for f in NEEDED_LABEL_FIELDS:
        b = by_name.get(f) or {}
        value = b.get("text") or b.get("value") or ""
        low = [i for i, ch in enumerate(b.get("chars") or []) if isinstance(ch, dict) and float(ch.get("conf", 1)) < 0.9]
        state = "missing" if (not value or b.get("status") == "unreadable") else ("low_confidence" if low else "readable")
        fields[f] = {"state": state, "low_confidence_chars": low}
        if state != "readable":
            retake.append(f)
    return {"readable": not retake, "fields": fields, "retake": retake, "simulated": True,
            "advice": "Retake the photo closer to the fields listed in retake." if retake else "All needed fields are readable.",
            "note": SIMULATED}


# ---------------------------------------------------------------- Bill Split
def bill_split(db, ws: str, payload: dict) -> dict:
    """Split a refund the user confirmed. Equal shares (remainder cents go to the first people listed) or weights.
    The split stays in this workspace; share=True only returns a redacted text the user can pass on themselves."""
    _require(db, ws, "bill_split", payload)
    if payload.get("refund_confirmed") is not True:
        raise ConsentNeeded("only a refund you confirmed you received can be split: send refund_confirmed: true")
    names = payload.get("people")
    if not isinstance(names, list) or any(not isinstance(p, str) or not p.strip() for p in names):
        raise ValueError("people must be a list of non-empty names")
    people = [p.strip()[:40] for p in names]
    if len(people) < 2:
        raise ValueError("name at least two people")
    amount = Money.parse(str(payload.get("amount") or "")) if not isinstance(payload.get("amount_minor"), int) else \
        Money(payload["amount_minor"], payload.get("currency", "USD"))
    if amount.minor <= 0:
        raise ValueError("amount must be positive")
    weights = payload.get("weights", [1] * len(people))
    if not isinstance(weights, list) or len(weights) != len(people) or any(type(w) is not int or w <= 0 for w in weights):
        raise ValueError("weights must be positive whole numbers, one per person")
    total_w = sum(weights)
    shares = [amount.minor * w // total_w for w in weights]
    for i in range(amount.minor - sum(shares)):
        shares[i % len(shares)] += 1
    split = [{"person": p, "amount_minor": m, "currency": amount.currency} for p, m in zip(people, shares)]
    with db.tx() as c:
        rid = _save(c, ws, "bill_split", {"split": split, "total_minor": amount.minor, "result_id": payload.get("result_id"),
                                          "at": now_iso()}, new_id("split"))
    out = {"split_id": rid, "split": split, "total_minor": amount.minor, "shared_with_anyone": False, "simulated": True, "note": SIMULATED}
    if payload.get("share") is True:
        digits = MINOR_DIGITS[amount.currency]

        def format_share(minor):
            whole, fraction = divmod(minor, 10 ** digits)
            return f"{whole}.{fraction:0{digits}d}" if digits else str(whole)

        out["share_text"] = "; ".join(f"{s['person']}: {format_share(s['amount_minor'])} {s['currency']}" for s in split)
        out["share_note"] = "Nothing was sent. Copy this text yourself if you want to pass it on; it holds no order or account details."
    return out


# ---------------------------------------------------------------- Agent Test Pack
_REDACT = [(re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"), "[email]"), (re.compile(r"\b\d{6,}\b"), "[number]"),
           (re.compile(r"\b\d{3}[-. ]\d{3}[-. ]\d{4}\b"), "[phone]")]


def _redact(obj):
    if isinstance(obj, str):
        for pat, rep in _REDACT:
            obj = pat.sub(rep, obj)
        return obj
    if isinstance(obj, dict):
        return {k: _redact(v) for k, v in obj.items() if k not in ("token", "data_base64", "image_ref", "blob_id")}
    if isinstance(obj, list):
        return [_redact(v) for v in obj]
    return obj


def test_pack(db, ws: str, payload: dict) -> dict:
    """Export a redacted regression set from this workspace's current results; a deterministic share of them (by
    result id hash, 1 in blind_every) is held back as a blind set that is never exported and never used to tune."""
    _require(db, ws, "agent_test_pack", payload)
    every = int(payload.get("blind_every") or 4)
    if every < 2:
        raise ValueError("blind_every must be 2 or more")
    rows = db.query("SELECT result_id, product, status, input_json, body_json FROM results WHERE workspace_id=? AND stale=0 "
                    "ORDER BY result_id", (ws,))
    regression, blind = [], []
    for r in rows:
        h = int(hashlib.sha256(r["result_id"].encode()).hexdigest(), 16)
        case = {"case_id": "case-" + hashlib.sha256(r["result_id"].encode()).hexdigest()[:12], "product": r["product"],
                "input": _redact(json.loads(r["input_json"]).get("payload")), "expected_status": r["status"]}
        (blind if h % every == 0 else regression).append(case)
    digest = hashlib.sha256(json.dumps(sorted(c["case_id"] for c in blind)).encode()).hexdigest()
    with db.tx() as c:
        _save(c, ws, "blind_set", {"case_ids": [c2["case_id"] for c2 in blind], "digest": digest, "used": False, "at": now_iso()}, "blind")
    return {"regression_set": regression, "blind_set": {"count": len(blind), "digest": "sha256:" + digest, "exported": False,
                                                        "note": "kept apart in this workspace, unused; never exported"},
            "redaction": "emails, long numbers and phone numbers replaced; files and image references removed",
            "simulated": True, "note": SIMULATED}


RUNNERS = {"agent_memory": memory_save, "photo_check": photo_check, "bill_split": bill_split, "agent_test_pack": test_pack}


def run(db, ws: str, name: str, payload: dict) -> dict:
    if name not in RUNNERS:
        raise ValueError(f"no local runner for {name!r}; see the integration list for where it lives")
    return RUNNERS[name](db, ws, payload or {})
