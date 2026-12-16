"""Transactional outbox and background queue (plan p.9).

emit() is called inside the same transaction as the business change, so an event exists if and
only if the change committed. The worker runs handlers at most once per (event, handler) pair
and retries failures with backoff.
"""
from __future__ import annotations

import json
from datetime import timedelta

from .ids import new_id, now, now_iso

MAX_ATTEMPTS = 5


def emit(conn, workspace_id: str | None, etype: str, payload: dict, event_id: str | None = None) -> str:
    eid = event_id or new_id("evt")
    conn.execute(
        "INSERT INTO events (event_id, workspace_id, type, payload_json, created_at, state, attempts, next_at) "
        "VALUES (?,?,?,?,?,?,0,?) ON CONFLICT (event_id) DO NOTHING",
        (eid, workspace_id, etype, json.dumps(payload, sort_keys=True), now_iso(), "pending", now_iso()))
    return eid


def run_pending(db, handlers: dict, limit: int = 100) -> dict:
    """Process due events. handlers maps event type to a list of (name, fn(db, event_dict))."""
    stats = {"done": 0, "retried": 0, "dead": 0, "skipped_duplicate": 0}
    rows = db.query("SELECT * FROM events WHERE state='pending' AND next_at<=? ORDER BY created_at LIMIT ?", (now_iso(), limit))
    for row in rows:
        ev = dict(row)
        ev["payload"] = json.loads(ev.pop("payload_json"))
        failed = None
        for name, fn in handlers.get(ev["type"], []):
            if db.one("SELECT 1 FROM processed_events WHERE event_id=? AND handler=?", (ev["event_id"], name)):
                stats["skipped_duplicate"] += 1
                continue
            try:
                with db.tx() as c:
                    fn(db, ev)
                    c.execute("INSERT INTO processed_events VALUES (?,?,?)", (ev["event_id"], name, now_iso()))
            except Exception as exc:  # noqa: BLE001 - handler failures are recorded and retried
                failed = f"{name}: {exc}"
                break
        with db.tx() as c:
            if failed is None:
                c.execute("UPDATE events SET state='done' WHERE event_id=?", (ev["event_id"],))
                stats["done"] += 1
            else:
                attempts = ev["attempts"] + 1
                if attempts >= MAX_ATTEMPTS:
                    c.execute("UPDATE events SET state='dead', attempts=?, last_error=? WHERE event_id=?",
                              (attempts, failed, ev["event_id"]))
                    stats["dead"] += 1
                else:
                    nxt = (now() + timedelta(seconds=2 ** attempts)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
                    c.execute("UPDATE events SET attempts=?, last_error=?, next_at=? WHERE event_id=?",
                              (attempts, failed, nxt, ev["event_id"]))
                    stats["retried"] += 1
    return stats


def retry_now(db, event_id: str) -> bool:
    """Make a waiting or dead event due immediately (manual task retry: `python3 -m decisionkit ops retry ID`).
    Returns False when no such waiting or dead event exists."""
    with db.tx() as c:
        n = c.execute("UPDATE events SET next_at=?, state='pending' WHERE event_id=? AND state IN ('pending','dead')",
                      (now_iso(), event_id)).rowcount
    return bool(n)


def jobs(db, include_waiting: bool = True) -> dict:
    """Failed and dead jobs for the operator: dead events (gave up after MAX_ATTEMPTS) and pending events that failed
    at least once (waiting for their next retry). Payloads are not shown, only ids, types and the last error."""
    cols = "event_id, type, state, attempts, next_at, last_error, created_at"
    dead = [dict(r) for r in db.query(f"SELECT {cols} FROM events WHERE state='dead' ORDER BY created_at, event_id")]
    failing = [dict(r) for r in db.query(f"SELECT {cols} FROM events WHERE state='pending' AND attempts>0 ORDER BY next_at, event_id")]
    out = {"dead": dead, "failing": failing}
    if include_waiting:
        out["pending"] = db.one("SELECT COUNT(*) n FROM events WHERE state='pending'")["n"]
    return out
