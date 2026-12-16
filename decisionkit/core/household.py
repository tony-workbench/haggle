"""Family / household sharing (plan p.6, p.7). A paid plan in the price list; payment is simulated and not taken here.

- A signed-in account creates a household and becomes its owner. The household gets its own workspace, which holds the
  household's shared to-dos (anything a member adds to the shared list).
- The owner invites with a one-time code and picks the role: member (can read, share their own results or product
  areas, add shared to-dos and correct shared results) or viewer (read only). The owner can also remove members.
- Nothing is shared by default. A member marks one result, or a whole product area of their workspace, as shared.
  Members then see the shared results, the reminders tied to them and their to-dos, according to their role.
- A member who leaves or is removed loses access at once, and what they shared stops being visible to the others.

Role checks live in core/accounts.py (can, shared_role) and are applied at the gateway in core/kit.py.
"""
from __future__ import annotations

import secrets

from . import accounts, ledger, reminders
from .ids import digest, new_id, now_iso

PLAN = "family"
PRICE_MINOR = 499      # planned trial price, USD 4.99 per month (core/ledger.PRICE_PLANS["family"])
# A simulated card fee so the contribution report has a real fee row to subtract: 2.9% + 30 cents (sandbox only).
SANDBOX_FEE_MINOR = PRICE_MINOR * 29 // 1000 + 30


class HouseholdError(ValueError):
    pass


def _session(db, token: str) -> dict:
    s = accounts.resolve(db, token)
    if not s["signed_in"]:
        raise accounts.AuthError("sign in to use household sharing")
    return s


def _need_role(db, account_id: str, household_id: str, action: str) -> str:
    role = accounts.household_role(db, account_id, household_id)
    if role is None:
        raise PermissionError("not a member of this household")
    if not accounts.can(role, action):
        raise PermissionError(f"a {role} cannot {action.replace('_', ' ')} in this household")
    return role


def create(db, token: str, name: str) -> dict:
    s = _session(db, token)
    name = (name or "").strip()[:80] or "Household"
    hid, ws = new_id("hh"), new_id("ws")
    with db.tx() as c:
        c.execute("INSERT INTO workspaces (workspace_id, account_id, created_at, kind, plan) VALUES (?,?,?,?,?)",
                  (ws, None, now_iso(), "household", PLAN))
        c.execute("INSERT INTO households VALUES (?,?,?,?,?,?)", (hid, ws, name, s["account_id"], PLAN, now_iso()))
        c.execute("INSERT INTO household_members VALUES (?,?,?,?,NULL)", (hid, s["account_id"], "owner", now_iso()))
        # the plan's charge is recorded in the sandbox ledger only; no card is held and no money moves
        ledger.record_metric(c, s["workspace_id"], "platform", "revenue",
                             {"plan": PLAN, "revenue_minor": PRICE_MINOR, "fee_minor": SANDBOX_FEE_MINOR, "currency": "USD",
                              "sandbox": True, "household_id": hid})
    return {"household_id": hid, "name": name, "role": "owner", "plan": PLAN,
            "payment": "simulated: no payment is taken in this build (planned price USD 4.99 per month)"}


def invite(db, token: str, household_id: str, role: str = "member") -> dict:
    s = _session(db, token)
    _need_role(db, s["account_id"], household_id, "invite")
    if role not in ("member", "viewer"):
        raise HouseholdError("invite role must be member or viewer")
    code = "hh-" + secrets.token_urlsafe(9)
    with db.tx() as c:
        c.execute("INSERT INTO household_invites VALUES (?,?,?,?,?,NULL,NULL)", (digest(code), household_id, role, s["account_id"], now_iso()))
    return {"household_id": household_id, "code": code, "role": role, "note": "One-time code. Give it only to the person you are inviting."}


def accept(db, token: str, code: str) -> dict:
    s = _session(db, token)
    with db.tx() as c:
        inv = c.execute("SELECT * FROM household_invites WHERE code_digest=?", (digest(code or ""),)).fetchone()
        if inv is None or inv["used_at"]:
            raise PermissionError("unknown or already used invite code")
        cur = c.execute("SELECT left_at FROM household_members WHERE household_id=? AND account_id=?",
                        (inv["household_id"], s["account_id"])).fetchone()
        if cur is not None and cur["left_at"] is None:
            raise HouseholdError("already a member of this household")
        if cur is None:
            c.execute("INSERT INTO household_members VALUES (?,?,?,?,NULL)", (inv["household_id"], s["account_id"], inv["role"], now_iso()))
        else:
            c.execute("UPDATE household_members SET role=?, joined_at=?, left_at=NULL WHERE household_id=? AND account_id=?",
                      (inv["role"], now_iso(), inv["household_id"], s["account_id"]))
        c.execute("UPDATE household_invites SET used_by=?, used_at=? WHERE code_digest=?", (s["account_id"], now_iso(), inv["code_digest"]))
    return {"household_id": inv["household_id"], "role": inv["role"]}


def _drop(c, household_id: str, account_id: str, why: str):
    c.execute("UPDATE household_members SET left_at=? WHERE household_id=? AND account_id=? AND left_at IS NULL", (now_iso(), household_id, account_id))
    c.execute("UPDATE household_shares SET revoked_at=? WHERE household_id=? AND shared_by=? AND revoked_at IS NULL", (now_iso(), household_id, account_id))


def leave(db, token: str, household_id: str) -> dict:
    s = _session(db, token)
    role = accounts.household_role(db, s["account_id"], household_id)
    if role is None:
        raise PermissionError("not a member of this household")
    if role == "owner":
        owners = db.one("SELECT COUNT(*) n FROM household_members WHERE household_id=? AND role='owner' AND left_at IS NULL", (household_id,))["n"]
        others = db.one("SELECT COUNT(*) n FROM household_members WHERE household_id=? AND left_at IS NULL", (household_id,))["n"]
        if owners == 1 and others > 1:
            raise HouseholdError("the only owner cannot leave while others are members; remove them first")
    with db.tx() as c:
        _drop(c, household_id, s["account_id"], "left")
    return {"household_id": household_id, "left": True, "access": "removed"}


def remove_member(db, token: str, household_id: str, handle: str) -> dict:
    s = _session(db, token)
    _need_role(db, s["account_id"], household_id, "remove_members")
    row = db.one("SELECT account_id FROM accounts WHERE handle=?", ((handle or "").strip().lower(),))
    if row is None or accounts.household_role(db, row["account_id"], household_id) is None:
        raise HouseholdError("no such member")
    if row["account_id"] == s["account_id"]:
        raise HouseholdError("use leave to remove yourself")
    with db.tx() as c:
        _drop(c, household_id, row["account_id"], "removed")
    return {"household_id": household_id, "removed": handle, "access": "removed"}


def share(db, token: str, household_id: str, result_id: str | None = None, product: str | None = None) -> dict:
    """Share one of your own results, or a whole product area of your workspace, into the household."""
    s = _session(db, token)
    _need_role(db, s["account_id"], household_id, "share")
    if bool(result_id) == bool(product):
        raise HouseholdError("share either one result_id or one product area")
    if result_id:
        r = db.one("SELECT workspace_id FROM results WHERE result_id=?", (result_id,))
        if r is None or r["workspace_id"] != s["workspace_id"]:
            raise PermissionError("no such result in this workspace")
        kind, ref = "result", result_id
    else:
        from decisionkit import PRODUCTS
        if product not in PRODUCTS:
            raise HouseholdError("unknown product area")
        kind, ref = "product", product
    sid = new_id("share")
    with db.tx() as c:
        dup = c.execute("SELECT share_id FROM household_shares WHERE household_id=? AND workspace_id=? AND kind=? AND ref=? AND revoked_at IS NULL",
                        (household_id, s["workspace_id"], kind, ref)).fetchone()
        if dup:
            return {"share_id": dup["share_id"], "kind": kind, "ref": ref, "created": False}
        c.execute("INSERT INTO household_shares VALUES (?,?,?,?,?,?,?,NULL)", (sid, household_id, s["workspace_id"], kind, ref, s["account_id"], now_iso()))
    return {"share_id": sid, "kind": kind, "ref": ref, "created": True}


def unshare(db, token: str, share_id: str) -> dict:
    s = _session(db, token)
    with db.tx() as c:
        n = c.execute("UPDATE household_shares SET revoked_at=? WHERE share_id=? AND workspace_id=? AND revoked_at IS NULL",
                      (now_iso(), share_id, s["workspace_id"])).rowcount
    if not n:
        raise PermissionError("no such share of yours")
    return {"share_id": share_id, "revoked": True}


def add_todo(db, token: str, household_id: str, title: str, detail: str = "") -> dict:
    s = _session(db, token)
    _need_role(db, s["account_id"], household_id, "add")
    title = (title or "").strip()[:200]
    if not title:
        raise HouseholdError("missing input: title")
    hh = db.one("SELECT workspace_id FROM households WHERE household_id=?", (household_id,))
    with db.tx() as c:
        tid = reminders.upsert_todo(c, hh["workspace_id"], "household", "hh:" + new_id("t"), title,
                                    (detail or "")[:500] + f" (added by {accounts.handle_of(db, s['account_id'])})",
                                    "Open", "/household/", "today")
    return {"todo_id": tid, "household_id": household_id}


def view(db, token: str, household_id: str) -> dict:
    s = _session(db, token)
    role = _need_role(db, s["account_id"], household_id, "read")
    hh = db.one("SELECT * FROM households WHERE household_id=?", (household_id,))
    members = [{"handle": accounts.handle_of(db, r["account_id"]), "role": r["role"], "joined_at": r["joined_at"]}
               for r in db.query("SELECT * FROM household_members WHERE household_id=? AND left_at IS NULL ORDER BY joined_at", (household_id,))]
    shares = [dict(r) for r in db.query(
        "SELECT s.share_id, s.kind, s.ref, s.created_at, a.handle AS shared_by FROM household_shares s "
        "JOIN household_members o ON o.household_id=s.household_id AND o.account_id=s.shared_by AND o.left_at IS NULL "
        "LEFT JOIN accounts a ON a.account_id=s.shared_by WHERE s.household_id=? AND s.revoked_at IS NULL ORDER BY s.created_at", (household_id,))]
    return {"household_id": household_id, "name": hh["name"], "plan": hh["plan"], "your_role": role,
            "can": sorted(accounts.ROLE_CAN[role]), "members": members, "shares": shares,
            "todos": reminders.todos(db, hh["workspace_id"]),
            "payment": "simulated: no payment is taken in this build"}


def mine(db, token: str) -> dict:
    s = accounts.resolve(db, token)
    if not s["signed_in"]:
        return {"households": [], "signed_in": False}
    rows = db.query("SELECT h.household_id, h.name, m.role FROM household_members m JOIN households h ON h.household_id=m.household_id "
                    "WHERE m.account_id=? AND m.left_at IS NULL ORDER BY h.created_at", (s["account_id"],))
    return {"households": [dict(r) for r in rows], "signed_in": True}


def complete_todo(db, token: str, household_id: str, todo_id: str) -> dict:
    s = _session(db, token)
    _need_role(db, s["account_id"], household_id, "add")
    hh = db.one("SELECT workspace_id FROM households WHERE household_id=?", (household_id,))
    with db.tx() as c:
        n = c.execute("UPDATE todos SET state='handled', updated_at=? WHERE todo_id=? AND workspace_id=?", (now_iso(), todo_id, hh["workspace_id"])).rowcount
    if not n:
        raise PermissionError("no such household to-do")
    return {"todo_id": todo_id, "state": "handled"}
