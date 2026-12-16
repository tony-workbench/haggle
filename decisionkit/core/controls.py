"""Switches, data-source freshness and stop conditions (plan p.12).

- Any rule, data source or capability can be switched off on its own (`rule:...`, `source:...`,
  `capability:...`).
- A stale data source freezes the automatic conclusions that rely on it; history is kept and the
  affected results are listed.
- A stop condition (another account's data read, an unauthorized transaction, a product called
  safe, a forged quote, an unknown rule shown as a firm deadline) pauses that capability. Resuming
  needs an impact review, a fix, an independent retest and, where needed, a user correction.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from .ids import now, now_iso

STOP_CONDITIONS = ("cross_account_read", "unauthorized_transaction", "false_safety_claim", "forged_quote",
                   "unknown_rule_as_deadline")
RESUME_STEPS = ("impact_review", "fix", "independent_retest", "user_correction")


SAMPLES_ONLY = "samples_only"
SAMPLES_ONLY_MESSAGE = ("Only the built-in synthetic samples can run right now (samples-only mode): uploads, pasted text and "
                        "files of your own are refused until user data can be isolated. Try one of the samples instead.")


class Paused(RuntimeError):
    """Raised when a call reaches a capability, rule or source that is switched off or paused."""

    def __init__(self, target: str, reason: str):
        super().__init__(f"{target} is off: {reason}")
        self.target = target
        self.reason = reason


def state(db, target: str) -> dict | None:
    row = db.one("SELECT * FROM switches WHERE target=?", (target,))
    return dict(row) if row else None


def enabled(db, target: str) -> bool:
    row = state(db, target)
    return row is None or row["state"] == "on"


def require(db, target: str):
    row = state(db, target)
    if row is not None and row["state"] != "on":
        raise Paused(target, row["reason"])


def switch_off(db, target: str, reason: str, actor: str = "operator"):
    with db.tx() as c:
        c.execute("INSERT INTO switches VALUES (?,?,?,?,NULL) ON CONFLICT (target) DO UPDATE SET state='off', reason=excluded.reason, since=excluded.since",
                  (target, "off", reason, now_iso()))
        _audit(c, actor, "switch_off", {"target": target, "reason": reason})


def switch_on(db, target: str, actor: str = "operator") -> dict:
    """Switch a target back on. A data source (`source:NAME`) that was off emits `source.restored` {source: NAME} in the
    same transaction, so subscribers (Return By rematches saved orders) catch up through the outbox."""
    from . import outbox
    row = state(db, target)
    if row and row["state"] == "paused":
        raise Paused(target, "paused by a stop condition: use resume() with every step")
    emitted = None
    with db.tx() as c:
        c.execute("DELETE FROM switches WHERE target=?", (target,))
        _audit(c, actor, "switch_on", {"target": target})
        if row is not None and target.startswith("source:"):
            emitted = outbox.emit(c, None, "source.restored", {"source": target.split(":", 1)[1], "reason": "switched back on"})
    return {"target": target, "state": "on", "source_restored_event": emitted}


def source_restored(db, source: str, reason: str = "source back up") -> str:
    """Emit `source.restored` for a data source that recovered without its switch (e.g. a health check)."""
    from . import outbox
    with db.tx() as c:
        _audit(c, "system", "source_restored", {"source": source, "reason": reason})
        return outbox.emit(c, None, "source.restored", {"source": source, "reason": reason})


class SamplesOnly(Paused):
    """Milestone A fallback: user material is refused while samples-only mode is on."""

    def __init__(self):
        super().__init__(SAMPLES_ONLY, SAMPLES_ONLY_MESSAGE)
        self.args = (SAMPLES_ONLY_MESSAGE,)


def samples_only(db) -> bool:
    row = state(db, SAMPLES_ONLY)
    return row is not None and row["state"] == "active"


def set_samples_only(db, on: bool, reason: str = "", actor: str = "operator") -> dict:
    """Turn samples-only mode on (only built-in synthetic samples run; uploads refused) or off."""
    with db.tx() as c:
        if on:
            c.execute("INSERT INTO switches VALUES (?,?,?,?,NULL) ON CONFLICT (target) DO UPDATE SET state='active', reason=excluded.reason, "
                      "since=excluded.since", (SAMPLES_ONLY, "active", reason or "user data cannot be isolated yet", now_iso()))
        else:
            c.execute("DELETE FROM switches WHERE target=?", (SAMPLES_ONLY,))
        _audit(c, actor, "samples_only_on" if on else "samples_only_off", {"reason": reason})
    return {"target": SAMPLES_ONLY, "state": "on" if on else "off", "reason": reason}


# keys that carry the user's own material (uploads, pasted text, files)
_USER_MATERIAL_KEYS = ("data_base64", "base64", "content_base64", "file_base64", "image_base64", "text", "note_text", "document_text",
                       "raw_text", "eml", "html", "pasted", "terms", "document_refs", "sources", "blob_id", "upload")


def has_user_material(payload) -> bool:
    """True when a request carries the user's own upload or pasted material rather than a built-in sample."""
    if isinstance(payload, dict):
        src = payload.get("source")
        if isinstance(src, dict) and src.get("kind") not in (None, "sample"):
            return True
        for k, v in payload.items():
            if (k in _USER_MATERIAL_KEYS or k.endswith("_base64")) and v not in (None, "", [], {}):
                return True
            if isinstance(v, (dict, list)) and has_user_material(v):
                return True
    elif isinstance(payload, list):
        return any(has_user_material(x) for x in payload)
    return False


def require_samples_allowed(db, payload):
    if samples_only(db) and has_user_material(payload):
        raise SamplesOnly()


def stop(db, capability: str, condition: str, detail: dict) -> dict:
    """Pause a capability after a stop condition. Returns the switch row."""
    if condition not in STOP_CONDITIONS:
        raise ValueError(f"unknown stop condition {condition}")
    target = capability if capability.startswith("capability:") else f"capability:{capability}"
    with db.tx() as c:
        c.execute("INSERT INTO switches VALUES (?,?,?,?,NULL) ON CONFLICT (target) DO UPDATE SET state='paused', reason=excluded.reason, since=excluded.since",
                  (target, "paused", condition, now_iso()))
        _audit(c, "system", "stop_condition", {"target": target, "condition": condition, "detail": detail})
    return state(db, target)


def resume(db, target: str, steps: dict, actor: str = "operator") -> dict:
    """Resume a paused capability. Every step in RESUME_STEPS needs a non-empty reference.
    `user_correction` may be "not_needed" with a reason."""
    row = state(db, target)
    if row is None or row["state"] != "paused":
        raise ValueError(f"{target} is not paused")
    missing = [s for s in RESUME_STEPS if not str(steps.get(s, "")).strip()]
    if missing:
        raise ValueError(f"cannot resume {target}: missing {', '.join(missing)}")
    with db.tx() as c:
        c.execute("DELETE FROM switches WHERE target=?", (target,))
        _audit(c, actor, "resume", {"target": target, "steps": steps})
    return {"target": target, "state": "on", "steps": steps}


def register_source(db, source: str, version: str, snapshot_at: str, max_age_days: int, coverage: str, permitted_use: str):
    with db.tx() as c:
        c.execute("INSERT INTO sources VALUES (?,?,?,?,?,?) ON CONFLICT (source) DO UPDATE SET version=excluded.version, "
                  "snapshot_at=excluded.snapshot_at, max_age_days=excluded.max_age_days, coverage=excluded.coverage, "
                  "permitted_use=excluded.permitted_use",
                  (source, version, snapshot_at, max_age_days, coverage, permitted_use))


def source_status(db, source: str) -> dict:
    row = db.one("SELECT * FROM sources WHERE source=?", (source,))
    if row is None:
        return {"source": source, "state": "unknown", "usable": False}
    snap = datetime.fromisoformat(row["snapshot_at"].replace("Z", "+00:00"))
    if snap.tzinfo is None:
        snap = snap.replace(tzinfo=timezone.utc)
    age = now() - snap
    stale = age > timedelta(days=row["max_age_days"])
    off = not enabled(db, f"source:{source}")
    st = "off" if off else ("stale" if stale else "fresh")
    return {**dict(row), "state": st, "usable": st == "fresh", "age_days": round(age.total_seconds() / 86400, 1)}


def freeze_stale(db, source: str) -> dict:
    """Stale-source drill: freeze every live automatic result that relied on `source` and list them."""
    rows = db.query("SELECT DISTINCT r.result_id, r.workspace_id, r.product, r.dossier_id FROM results r "
                    "JOIN result_sources s ON s.result_id=r.result_id WHERE s.source=? AND r.stale=0 AND r.frozen=0", (source,))
    with db.tx() as c:
        for r in rows:
            c.execute("UPDATE results SET frozen=1, stale_reason=? WHERE result_id=?", (f"source {source} is stale or off", r["result_id"]))
        _audit(c, "system", "freeze_stale", {"source": source, "count": len(rows)})
    return {"source": source, "frozen": [dict(r) for r in rows]}


def _audit(conn, actor: str, action: str, detail: dict, workspace_id: str | None = None):
    from .ids import new_id
    conn.execute("INSERT INTO audit VALUES (?,?,?,?,?,?)",
                 (new_id("aud"), workspace_id, actor, action, json.dumps(detail, sort_keys=True, default=str), now_iso()))


audit = _audit
