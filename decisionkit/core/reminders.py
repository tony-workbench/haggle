"""Reminders and the to-do list (plan p.2, p.6, p.8).

A reminder is unique per (workspace, dedup_key) while it is live, so importing the same order
twice or rematching after an outage never creates a second reminder. A conservative reminder is
labelled as such and never presented as a confirmed deadline. A failed notification leaves the
reminder as an in-app to-do.
"""
from __future__ import annotations

import os
from datetime import date

from .ids import new_id, now_iso

CERTAINTY = ("confirmed", "conservative", "to_confirm")
LABELS = {
    "confirmed": "Deadline from the policy text",
    "conservative": "Conservative reminder, not a confirmed deadline",
    "to_confirm": "Date not confirmed: check with the merchant",
}


class ReminderError(ValueError):
    pass


def schedule(conn, workspace_id: str, product: str, result_id: str, dedup_key: str, title: str,
             due_date: str, remind_on: str, certainty: str, link: str = "", note: str = "", label: str | None = None) -> dict:
    """label overrides the default certainty wording (e.g. a contract date the user confirmed)."""
    if certainty not in CERTAINTY:
        raise ReminderError(f"unknown certainty {certainty}")
    date.fromisoformat(due_date)
    date.fromisoformat(remind_on)
    live = conn.execute("SELECT * FROM reminders WHERE workspace_id=? AND dedup_key=? AND state IN ('scheduled','sent','in_app')",
                        (workspace_id, dedup_key)).fetchone()
    if live is not None:
        if live["due_date"] == due_date and live["remind_on"] == remind_on and live["certainty"] == certainty:
            return {"reminder_id": live["reminder_id"], "created": False, "replaced": None}
        conn.execute("UPDATE reminders SET state='revoked', note=? WHERE reminder_id=?",
                     (f"replaced: due {live['due_date']} -> {due_date}", live["reminder_id"]))
    rid = new_id("rem")
    shown = label or LABELS[certainty]
    full_note = (shown + (". " + note if note else ""))
    conn.execute("INSERT INTO reminders VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (rid, workspace_id, product, result_id, dedup_key, title, due_date, remind_on, certainty,
                  "scheduled", link, now_iso(), full_note))
    upsert_todo(conn, workspace_id, product, f"rem:{dedup_key}", title,
                f"{shown}. Due {due_date}, reminder on {remind_on}.", "Open", link or "#", "today", result_id)
    return {"reminder_id": rid, "created": True,
            "replaced": None if live is None else {"reminder_id": live["reminder_id"], "due_date": live["due_date"]}}


def revoke_for_result(conn, workspace_id: str, result_id: str, reason: str) -> list[str]:
    rows = conn.execute("SELECT reminder_id FROM reminders WHERE workspace_id=? AND result_id=? AND state IN ('scheduled','sent','in_app')",
                        (workspace_id, result_id)).fetchall()
    for r in rows:
        conn.execute("UPDATE reminders SET state='revoked', note=? WHERE reminder_id=?", (reason, r["reminder_id"]))
    return [r["reminder_id"] for r in rows]


def close(conn, workspace_id: str, dedup_key: str, reason: str) -> int:
    n = conn.execute("UPDATE reminders SET state='closed', note=? WHERE workspace_id=? AND dedup_key=? AND state IN ('scheduled','sent','in_app')",
                     (reason, workspace_id, dedup_key)).rowcount
    conn.execute("UPDATE todos SET state='handled', updated_at=? WHERE workspace_id=? AND dedup_key=?",
                 (now_iso(), workspace_id, f"rem:{dedup_key}"))
    return n


def live(db, workspace_id: str) -> list[dict]:
    return [dict(r) for r in db.query(
        "SELECT * FROM reminders WHERE workspace_id=? AND state IN ('scheduled','sent','in_app') ORDER BY due_date", (workspace_id,))]


def upsert_todo(conn, workspace_id: str, product: str, dedup_key: str, title: str, detail: str,
                action_label: str, action_link: str, state: str = "today", result_id: str | None = None) -> str:
    if state not in ("today", "handled"):
        raise ReminderError("todo state is today or handled")
    row = conn.execute("SELECT todo_id FROM todos WHERE workspace_id=? AND dedup_key=?", (workspace_id, dedup_key)).fetchone()
    if row:
        conn.execute("UPDATE todos SET title=?, detail=?, action_label=?, action_link=?, state=?, result_id=?, updated_at=? WHERE todo_id=?",
                     (title, detail, action_label, action_link, state, result_id, now_iso(), row["todo_id"]))
        return row["todo_id"]
    tid = new_id("todo")
    conn.execute("INSERT INTO todos VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                 (tid, workspace_id, product, title, detail, action_label, action_link, state, dedup_key, result_id, now_iso(), now_iso()))
    return tid


def todos(db, workspace_id: str) -> dict:
    rows = [dict(r) for r in db.query("SELECT * FROM todos WHERE workspace_id=? ORDER BY updated_at DESC", (workspace_id,))]
    return {"today": [r for r in rows if r["state"] == "today"], "handled": [r for r in rows if r["state"] == "handled"]}


def notification_channel_ok() -> bool:
    return os.environ.get("DK_NOTIFY_FAIL", "") not in ("1", "true", "yes")


def deliver_due(db, today: str, channel_ok=None) -> dict:
    """Send reminders due on or before `today`. A failed send keeps an in-app to-do.
    Every delivery attempt, sent or failed, records one notification cost (core/ledger.py)."""
    from . import ledger
    ok = notification_channel_ok() if channel_ok is None else channel_ok
    sent, kept = 0, 0
    with db.tx() as c:
        for r in c.execute("SELECT * FROM reminders WHERE state='scheduled' AND remind_on<=?", (today,)).fetchall():
            ledger.record_cost(c, r["workspace_id"], r["product"], "notification", 1, r["result_id"])
            if ok:
                c.execute("UPDATE reminders SET state='sent' WHERE reminder_id=?", (r["reminder_id"],))
                sent += 1
            else:
                c.execute("UPDATE reminders SET state='in_app', note=? WHERE reminder_id=?",
                          ((r["note"] or "") + " Notification failed; kept as an in-app to-do.", r["reminder_id"]))
                upsert_todo(c, r["workspace_id"], r["product"], f"rem:{r['dedup_key']}", r["title"],
                            "Notification could not be sent; this to-do stays until you handle it.", "Open", r["link"] or "#",
                            "today", r["result_id"])
                kept += 1
    return {"sent": sent, "kept_in_app": kept}
