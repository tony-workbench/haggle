"""Anonymous use first, sign-in only to save, sync or turn on reminders (plan p.2), and household roles (plan p.6, p.7).

Sign-in is simulated: a handle claims the anonymous workspace. There is no password and no email; a real deployment
would put an identity provider here. Tokens are stored only as digests.

Sync across devices: an account has one primary workspace (kind 'account'). Signing in with an existing handle on a
second device opens that primary workspace, so results, to-dos and reminders saved on the first device are there.
The second device's anonymous trial results are not merged silently: they are kept as a 'trial' workspace tied to the
account and offered to the user ("Add the N results from this device to your account?"). They are merged only after
the user says yes (merge_trial accept=True); a no keeps them apart ('trial_kept'), and they can still be merged later.

Household roles: owner, member and viewer. A member keeps their own workspace and shares single results or a whole
product area into a household; nothing is shared by default. The functions below answer "may this account read this
row of another workspace, and with which role" for the gateway (core/kit.py).
"""
from __future__ import annotations

import secrets

from .ids import digest, new_id, now_iso


class AuthError(PermissionError):
    pass


HOUSEHOLD_ROLES = ("owner", "member", "viewer")
ROLE_RANK = {"owner": 3, "member": 2, "viewer": 1}
ROLE_CAN = {
    "owner": {"read", "add", "correct", "share", "remove_members", "invite"},
    "member": {"read", "add", "correct", "share"},
    "viewer": {"read"},
}


def can(role: str | None, action: str) -> bool:
    return bool(role) and action in ROLE_CAN.get(role, set())


def start_anonymous(db) -> dict:
    ws = new_id("ws")
    token = "anon-" + secrets.token_urlsafe(24)
    with db.tx() as c:
        c.execute("INSERT INTO workspaces (workspace_id, account_id, created_at, kind) VALUES (?,?,?,?)",
                  (ws, None, now_iso(), "anonymous"))
        c.execute("INSERT INTO sessions VALUES (?,?,?,?,0)", (digest(token), ws, None, now_iso()))
    return {"token": token, "workspace_id": ws, "signed_in": False}


def _check_handle(handle: str) -> str:
    handle = (handle or "").strip().lower()
    if not handle or len(handle) > 64 or not handle.replace("-", "").replace("_", "").replace(".", "").isalnum():
        raise AuthError("handle must be 1-64 letters, digits, dot, dash or underscore")
    return handle


def primary_workspace(conn_or_db, account_id: str) -> str | None:
    q = "SELECT workspace_id FROM workspaces WHERE account_id=? AND kind='account' ORDER BY created_at, workspace_id LIMIT 1"
    row = conn_or_db.execute(q, (account_id,)).fetchone() if hasattr(conn_or_db, "execute") else conn_or_db.one(q, (account_id,))
    return row["workspace_id"] if row else None


def _trial_size(conn, ws: str) -> int:
    return sum(conn.execute(f"SELECT COUNT(*) n FROM {t} WHERE workspace_id=?", (ws,)).fetchone()["n"]
               for t in ("results", "records", "todos", "reminders", "blobs"))


def sign_in(db, token: str, handle: str) -> dict:
    """Sign in on this device.

    - New handle: the device's anonymous workspace becomes the account's primary workspace (results kept).
    - Existing handle (second device): the account's primary workspace is opened. If the anonymous workspace holds
      trial results, they are kept apart as a 'trial' workspace and offered under "trial"; nothing is merged here.
    """
    handle = _check_handle(handle)
    sess = resolve(db, token)
    trial = None
    with db.tx() as c:
        row = c.execute("SELECT account_id FROM accounts WHERE handle=?", (handle,)).fetchone()
        account = row["account_id"] if row else new_id("acct")
        if not row:
            c.execute("INSERT INTO accounts VALUES (?,?,?)", (account, handle, now_iso()))
        ws_row = c.execute("SELECT account_id, kind FROM workspaces WHERE workspace_id=?", (sess["workspace_id"],)).fetchone()
        if ws_row is None:
            raise AuthError("unknown workspace")
        if ws_row["account_id"] and ws_row["account_id"] != account:
            raise AuthError("this workspace belongs to another account")
        primary = primary_workspace(c, account)
        opened_existing = False
        if ws_row["account_id"] == account or primary is None or primary == sess["workspace_id"]:
            target = sess["workspace_id"]
            c.execute("UPDATE workspaces SET account_id=?, kind='account' WHERE workspace_id=?", (account, target))
        else:
            # second device: open the account's workspace; keep this device's trial apart until the user decides
            target, opened_existing = primary, True
            n = _trial_size(c, sess["workspace_id"])
            if n:
                c.execute("UPDATE workspaces SET account_id=?, kind='trial' WHERE workspace_id=?", (account, sess["workspace_id"]))
                results = c.execute("SELECT COUNT(*) n FROM results WHERE workspace_id=?", (sess["workspace_id"],)).fetchone()["n"]
                trial = _offer(sess["workspace_id"], results)
            else:
                c.execute("DELETE FROM sessions WHERE workspace_id=?", (sess["workspace_id"],))
                c.execute("DELETE FROM workspaces WHERE workspace_id=?", (sess["workspace_id"],))
        new_token = "sess-" + secrets.token_urlsafe(24)
        c.execute("UPDATE sessions SET revoked=1 WHERE token_digest=?", (digest(token),))
        c.execute("INSERT INTO sessions VALUES (?,?,?,?,0)", (digest(new_token), target, account, now_iso()))
    out = {"token": new_token, "workspace_id": target, "signed_in": True, "account_id": account, "handle": handle,
           "opened_existing": opened_existing}
    if trial:
        out["trial"] = trial
    return out


def _offer(trial_ws: str, results: int) -> dict:
    return {"workspace_id": trial_ws, "results": results,
            "question": f"This device has {results} result(s) from before you signed in. Add them to your account?",
            "choices": ["merge", "keep_separate"],
            "note": "Nothing from this device is added to your account until you say yes."}


def trials(db, account_id: str | None) -> list[dict]:
    """Trial workspaces of an account that are not merged yet (offered or kept apart)."""
    if not account_id:
        return []
    rows = db.query("SELECT w.workspace_id, w.kind, (SELECT COUNT(*) FROM results r WHERE r.workspace_id=w.workspace_id) AS results "
                    "FROM workspaces w WHERE w.account_id=? AND w.kind IN ('trial','trial_kept') ORDER BY w.created_at", (account_id,))
    return [{**_offer(r["workspace_id"], r["results"]), "state": "offered" if r["kind"] == "trial" else "kept_separate"} for r in rows]


# tables whose rows move from a trial workspace into the primary one; on a unique clash the account's row is kept
MERGE_TABLES = ("results", "result_sources", "evidence", "records", "blobs", "dossiers", "dossier_items", "handoffs",
                "reminders", "todos", "events", "idempotency", "costs", "metrics", "notices_sent", "search_index")


def merge_workspaces(conn, src: str, dst: str) -> dict:
    """Move every row of workspace `src` into `dst` (one transaction). Returns per-table counts."""
    moved, kept_account = {}, {}
    for t in MERGE_TABLES:
        moved[t] = conn.execute(f"UPDATE OR IGNORE {t} SET workspace_id=? WHERE workspace_id=?", (dst, src)).rowcount
        left = conn.execute(f"DELETE FROM {t} WHERE workspace_id=?", (src,)).rowcount
        if left:
            kept_account[t] = left
    for r in conn.execute("SELECT * FROM meter WHERE workspace_id=?", (src,)).fetchall():
        conn.execute("INSERT INTO meter (workspace_id, period) VALUES (?,?) ON CONFLICT (workspace_id, period) DO NOTHING", (dst, r["period"]))
        conn.execute("UPDATE meter SET successful=successful+?, failed=failed+?, replays=replays+? WHERE workspace_id=? AND period=?",
                     (r["successful"], r["failed"], r["replays"], dst, r["period"]))
    conn.execute("DELETE FROM meter WHERE workspace_id=?", (src,))
    conn.execute("DELETE FROM sessions WHERE workspace_id=?", (src,))
    conn.execute("DELETE FROM workspaces WHERE workspace_id=?", (src,))
    return {"moved": {k: v for k, v in moved.items() if v}, "kept_account_version": kept_account}


def decide_trial(db, token: str, trial_ws: str, accept: bool) -> dict:
    """The user's answer to the trial offer. accept=True merges (the caller moves the blob files); False keeps it apart."""
    sess = resolve(db, token)
    if not sess["signed_in"]:
        raise AuthError("sign in first")
    with db.tx() as c:
        row = c.execute("SELECT account_id, kind FROM workspaces WHERE workspace_id=?", (trial_ws,)).fetchone()
        if row is None or row["account_id"] != sess["account_id"] or row["kind"] not in ("trial", "trial_kept"):
            raise PermissionError("no such trial for this account")
        if not accept:
            c.execute("UPDATE workspaces SET kind='trial_kept' WHERE workspace_id=?", (trial_ws,))
            return {"workspace_id": trial_ws, "merged": False, "state": "kept_separate"}
        out = merge_workspaces(c, trial_ws, sess["workspace_id"])
    return {"workspace_id": trial_ws, "into": sess["workspace_id"], "merged": True, **out}


def open_on_device(db, handle: str, proof: str) -> dict:
    """Second device without an anonymous session (sync). `proof` stands in for the identity provider's check."""
    row = db.one("SELECT account_id FROM accounts WHERE handle=?", ((handle or "").strip().lower(),))
    if row is None or proof != "demo-proof":
        raise AuthError("unknown account or failed proof")
    ws = primary_workspace(db, row["account_id"])
    if ws is None:
        raise AuthError("this account has no workspace yet")
    token = "sess-" + secrets.token_urlsafe(24)
    with db.tx() as c:
        c.execute("INSERT INTO sessions VALUES (?,?,?,?,0)", (digest(token), ws, row["account_id"], now_iso()))
    return {"token": token, "workspace_id": ws, "signed_in": True, "account_id": row["account_id"], "opened_existing": True}


def resolve(db, token: str) -> dict:
    if not token:
        raise AuthError("no session token")
    row = db.one("SELECT workspace_id, account_id, revoked FROM sessions WHERE token_digest=?", (digest(token),))
    if row is None or row["revoked"]:
        raise AuthError("unknown or revoked session")
    return {"workspace_id": row["workspace_id"], "account_id": row["account_id"], "signed_in": row["account_id"] is not None}


def handle_of(db, account_id: str | None) -> str | None:
    if not account_id:
        return None
    row = db.one("SELECT handle FROM accounts WHERE account_id=?", (account_id,))
    return row["handle"] if row else None


# ------------------------------------------------------------------ household role checks

def household_role(db, account_id: str | None, household_id: str) -> str | None:
    if not account_id:
        return None
    row = db.one("SELECT role FROM household_members WHERE household_id=? AND account_id=? AND left_at IS NULL", (household_id, account_id))
    return row["role"] if row else None


def household_of_workspace(db, workspace_id: str):
    return db.one("SELECT * FROM households WHERE workspace_id=?", (workspace_id,))


def _best(roles) -> str | None:
    roles = [r for r in roles if r]
    return max(roles, key=lambda r: ROLE_RANK[r]) if roles else None


_SHARED_SQL = (
    "FROM household_shares s "
    "JOIN household_members m ON m.household_id=s.household_id AND m.account_id=? AND m.left_at IS NULL "
    "JOIN workspaces w ON w.workspace_id=s.workspace_id "
    "JOIN household_members o ON o.household_id=s.household_id AND o.account_id=w.account_id AND o.left_at IS NULL "
    "WHERE s.revoked_at IS NULL ")


def shared_role(db, account_id: str | None, workspace_id: str, product: str | None = None, result_id: str | None = None) -> str | None:
    """The role through which `account_id` reaches a row of another workspace, or None.

    A row is reachable when it is a result (or belongs to a product area) that its owner shared into a household where
    both the owner and `account_id` are current members. The household's own workspace (shared to-dos) is reachable by
    every current member.
    """
    if not account_id:
        return None
    hh = household_of_workspace(db, workspace_id)
    if hh is not None:
        return household_role(db, account_id, hh["household_id"])
    rows = db.query("SELECT m.role " + _SHARED_SQL + "AND s.workspace_id=? AND ((s.kind='result' AND s.ref=?) OR (s.kind='product' AND s.ref=?))",
                    (account_id, workspace_id, result_id or "", product or ""))
    return _best(r["role"] for r in rows)


def shared_results(db, account_id: str | None, exclude_workspace: str | None = None, product: str | None = None,
                   household_id: str | None = None) -> list[dict]:
    """Results of other workspaces that `account_id` can read through a household, with the role for each."""
    if not account_id:
        return []
    args = (account_id, exclude_workspace or "") + ((product,) if product else ()) + ((household_id,) if household_id else ())
    rows = db.query("SELECT r.result_id, r.workspace_id, r.product, r.checked_at, m.role, s.household_id " + _SHARED_SQL.replace(
        "WHERE s.revoked_at IS NULL ",
        "JOIN results r ON r.workspace_id=s.workspace_id AND ((s.kind='result' AND r.result_id=s.ref) OR (s.kind='product' AND r.product=s.ref)) "
        "WHERE s.revoked_at IS NULL ") + "AND r.workspace_id!=?" + (" AND r.product=?" if product else "")
        + (" AND s.household_id=?" if household_id else "") + " ORDER BY r.checked_at, r.result_id", args)
    best: dict = {}
    for r in rows:
        d = dict(r)
        cur = best.get(d["result_id"])
        if cur is None or ROLE_RANK[d["role"]] > ROLE_RANK[cur["role"]]:
            best[d["result_id"]] = d
    return list(best.values())
