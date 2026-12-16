"""Haggle records, kept in the shared `records` table so user exit and restore cover them (core/lifecycle.py).

Kinds:
  po_version      one row per purchase order version (dedup "<po_id>:<version>")
  quote_version   one row per quote version in a negotiation thread (dedup "<thread_id>:<version>")
  thread          conversation and rounds for one negotiation thread (dedup "<thread_id>")
  trial           trial call or delivery sample results (dedup "<thread_id>:<n>")
  approval        a sandbox or advice approval bound to seller, item, amount, validity and quote digest
  reservation     budget held for one approval (dedup "<approval_id>": one reservation per approval)
  order           one submission (dedup "<request_key>": one order per request key)
  sandbox_charge  the sandbox ledger (dedup "<request_key>": the rail can charge a request key once)
"""
from __future__ import annotations

import json
import sqlite3

from ..core.ids import new_id, now_iso

PRODUCT = "haggle"


def get(conn_or_db, workspace_id: str, kind: str, dedup_key: str):
    q = "SELECT record_id, body_json, version FROM records WHERE workspace_id=? AND product=? AND kind=? AND dedup_key=?"
    args = (workspace_id, PRODUCT, kind, dedup_key)
    row = conn_or_db.execute(q, args).fetchone() if hasattr(conn_or_db, "execute") and not hasattr(conn_or_db, "one") else conn_or_db.one(q, args)
    if row is None:
        return None
    body = json.loads(row["body_json"])
    body["_record_id"] = row["record_id"]
    return body


def all_of(conn_or_db, workspace_id: str, kind: str) -> list:
    q = "SELECT body_json FROM records WHERE workspace_id=? AND product=? AND kind=? AND state='current' ORDER BY created_at, record_id"
    args = (workspace_id, PRODUCT, kind)
    rows = conn_or_db.execute(q, args).fetchall() if not hasattr(conn_or_db, "one") else conn_or_db.query(q, args)
    return [json.loads(r["body_json"]) for r in rows]


def put(conn, workspace_id: str, kind: str, dedup_key: str, body: dict) -> str:
    """Insert or replace the body for (kind, dedup_key)."""
    body = {k: v for k, v in body.items() if not k.startswith("_")}
    row = conn.execute("SELECT record_id FROM records WHERE workspace_id=? AND product=? AND kind=? AND dedup_key=?",
                       (workspace_id, PRODUCT, kind, dedup_key)).fetchone()
    data = json.dumps(body, sort_keys=True, default=str)
    if row:
        conn.execute("UPDATE records SET body_json=?, version=version+1, updated_at=? WHERE record_id=?", (data, now_iso(), row["record_id"]))
        return row["record_id"]
    rid = new_id("rec")
    conn.execute("INSERT INTO records VALUES (?,?,?,?,?,1,'current',?,?,?)",
                 (rid, workspace_id, PRODUCT, kind, data, now_iso(), now_iso(), dedup_key))
    return rid


def insert_unique(conn, workspace_id: str, kind: str, dedup_key: str, body: dict) -> bool:
    """Insert only if (kind, dedup_key) is new. The table's unique constraint is the backstop. Returns created."""
    try:
        conn.execute("INSERT INTO records VALUES (?,?,?,?,?,1,'current',?,?,?)",
                     (new_id("rec"), workspace_id, PRODUCT, kind, json.dumps(body, sort_keys=True, default=str),
                      now_iso(), now_iso(), dedup_key))
        return True
    except sqlite3.IntegrityError:
        return False


def current_po(db_or_conn, workspace_id: str, po_id: str):
    versions = [p for p in all_of(db_or_conn, workspace_id, "po_version") if p.get("po_id") == po_id]
    if not versions:
        return None
    return max(versions, key=lambda p: p["version"])


def po_versions(db_or_conn, workspace_id: str, po_id: str) -> list:
    return sorted([p for p in all_of(db_or_conn, workspace_id, "po_version") if p.get("po_id") == po_id], key=lambda p: p["version"])


def quote_versions(db_or_conn, workspace_id: str, thread_id: str) -> list:
    return sorted([q for q in all_of(db_or_conn, workspace_id, "quote_version") if q.get("thread_id") == thread_id], key=lambda q: q["version"])


def committed(conn_or_db, workspace_id: str, po_id: str) -> tuple:
    """(minor, quantity) reserved or charged against a purchase order."""
    minor = qty = 0
    for r in all_of(conn_or_db, workspace_id, "reservation"):
        if r.get("po_id") == po_id and r.get("state") in ("reserved", "charged"):
            minor += int(r["amount_minor"])
            qty += int(r["quantity"])
    return minor, qty
