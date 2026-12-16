"""The toolkit runtime: one modular service with five product boundaries (plan p.9).

Every channel (HTTP, the chat interface, the SDK, the Skill scripts) calls Toolkit.call(), which is
the gateway: identity, permission, purpose, input check, switch check and duplicate requests.
Products return a Result; the toolkit stores it, its evidence, its sources and its events in one
transaction.

Reads (result, results, search, todos, dossier views) check access twice: an ordinary check that refuses another
workspace's rows with 403 (never pausing anything), and a defensive check right before a row leaves the gateway. If
that second check ever sees a row of a workspace the session does not own and cannot reach through a household, the
`cross_account_read` stop condition pauses the product's capability (core/controls.py) and the read is refused.
"""
from __future__ import annotations

import copy
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import accounts, controls, dossier, ledger, outbox, reminders
from .blobs import BlobStore
from .controls import Paused
from .db import Database, data_home
from .envelope import Result
from .ids import digest, new_id, now_iso
from .lifecycle import Lifecycle
from .simmodel import ModelMalformed, ModelTimeout, SimModel


class InputError(ValueError):
    """Bad or incomplete input. HTTP 400."""


class NeedsSignIn(PermissionError):
    """The action saves, syncs or reminds, which needs sign-in (plan p.2). HTTP 401."""


class Conflict(RuntimeError):
    """Idempotency key reused with a different request. HTTP 409."""


class CrossAccountRead(PermissionError):
    """A row of another account reached the egress check. The capability is paused. HTTP 403."""


@dataclass
class Endpoint:
    method: str
    path: str
    handler: Callable
    purpose: str
    needs_account: bool = False
    required: tuple = ()
    public_doc: str = ""
    returns_result: bool = True
    samples: Callable | None = None   # fn() -> {name: payload}: built-in samples sent as {"sample": name}, filled in here


@dataclass
class Product:
    name: str
    title: str
    rule_version: str
    endpoints: list = field(default_factory=list)
    setup: Callable | None = None
    on_superseded: Callable | None = None   # fn(ctx, conn, old_result_dict, new_result): expire approvals, adjust reminders
    event_handlers: dict = field(default_factory=dict)  # event type -> [(name, fn(db, ev))]


class Context:
    """What a product handler sees for one call."""

    def __init__(self, kit: "Toolkit", session: dict, product: Product, endpoint: Endpoint | None):
        self.kit = kit
        self.db = kit.db
        self.blobs = kit.blobs
        self.workspace_id = session["workspace_id"]
        self.account_id = session.get("account_id")
        self.signed_in = bool(session.get("signed_in"))
        self.product = product
        self.endpoint = endpoint
        self.model = kit.model
        self._after = []      # callbacks run inside the persist transaction: fn(conn, result)
        self._costs = []      # (kind, units)
        self.supersedes: str | None = None

    # gating
    def require_signed_in(self, why: str):
        if not self.signed_in:
            raise NeedsSignIn(f"sign in to {why}; your result is shown without saving")

    def enabled(self, target: str) -> bool:
        return controls.enabled(self.db, target)

    def require(self, target: str):
        controls.require(self.db, target)

    def source(self, name: str) -> dict:
        return controls.source_status(self.db, name)

    def stop(self, capability: str, condition: str, detail: dict):
        return controls.stop(self.db, capability, condition, {**detail, "workspace_id": self.workspace_id})

    # side effects bound to the result transaction
    def cost(self, kind: str, units: int = 1):
        self._costs.append((kind, units))

    def after(self, fn: Callable):
        self._after.append(fn)

    def emit(self, etype: str, payload: dict):
        self.after(lambda conn, res: outbox.emit(conn, self.workspace_id, etype, {**payload, "result_id": res.result_id if res else None}))

    def reminder(self, dedup_key: str, title: str, due_date: str, remind_on: str, certainty: str, link: str = "", note: str = "",
                 label: str | None = None):
        """Schedule a reminder tied to the result being produced. Needs sign-in (plan p.2)."""
        self.require_signed_in("turn on reminders")
        box = {}

        def _do(conn, res):
            box.update(reminders.schedule(conn, self.workspace_id, self.product.name, res.result_id, dedup_key,
                                          title, due_date, remind_on, certainty, link, note, label))
        self.after(_do)
        return box

    def todo(self, dedup_key: str, title: str, detail: str, action_label: str, action_link: str, state: str = "today"):
        self.after(lambda conn, res: reminders.upsert_todo(conn, self.workspace_id, self.product.name, dedup_key, title,
                                                           detail, action_label, action_link, state, res.result_id if res else None))

    def metric(self, name: str, value: dict):
        """Record a product metric in the result's transaction: completion, next_use, payment, refund, saving."""
        self.after(lambda conn, res: ledger.metric(conn, self.workspace_id, self.product.name, name,
                                                   {**value, **({"result_id": res.result_id} if res is not None else {})}))

    def handoff_fields(self, handoff_id: str) -> dict:
        """Fields of a hand-off the user accepted for this product (core/dossier.accepted_fields). Raises
        PermissionError when the hand-off is not in this workspace, not accepted or meant for another product.
        A result produced in this call with payload["handoff_id"] joins the hand-off's purchase record."""
        return dossier.accepted_fields(self.db, self.workspace_id, handoff_id, self.product.name)

    def records(self, kind: str) -> list[dict]:
        rows = self.db.query("SELECT * FROM records WHERE workspace_id=? AND product=? AND kind=? AND state='current' ORDER BY created_at",
                             (self.workspace_id, self.product.name, kind))
        return [{**dict(r), "body": json.loads(r["body_json"])} for r in rows]

    def save_record(self, conn, kind: str, body: dict, dedup_key: str | None = None) -> tuple[str, bool]:
        """Insert or update a record. Returns (record_id, created)."""
        if dedup_key:
            row = conn.execute("SELECT record_id, version FROM records WHERE workspace_id=? AND product=? AND kind=? AND dedup_key=?",
                               (self.workspace_id, self.product.name, kind, dedup_key)).fetchone()
            if row:
                conn.execute("UPDATE records SET body_json=?, version=version+1, updated_at=?, state='current' WHERE record_id=?",
                             (json.dumps(body, sort_keys=True, default=str), now_iso(), row["record_id"]))
                return row["record_id"], False
        rid = new_id("rec")
        conn.execute("INSERT INTO records VALUES (?,?,?,?,?,1,'current',?,?,?)",
                     (rid, self.workspace_id, self.product.name, kind, json.dumps(body, sort_keys=True, default=str),
                      now_iso(), now_iso(), dedup_key))
        return rid, True


class Toolkit:
    def __init__(self, home: str | os.PathLike | None = None, model: SimModel | None = None):
        self.home = Path(home) if home else data_home()
        self.home.mkdir(parents=True, exist_ok=True)
        self.db = Database(self.home / "toolkit.sqlite3")
        self.blobs = BlobStore(self.home / "blobs")
        self.model = model or SimModel()
        self.lifecycle = Lifecycle(self)
        self.products: dict[str, Product] = {}
        self.routes: dict[tuple, tuple] = {}
        self.event_handlers: dict = {}

    # registration
    def register(self, product: Product):
        self.products[product.name] = product
        for ep in product.endpoints:
            key = (ep.method.upper(), ep.path)
            if key in self.routes:
                raise ValueError(f"route {key} registered twice")
            self.routes[key] = (product, ep)
        for etype, handlers in product.event_handlers.items():
            self.event_handlers.setdefault(etype, []).extend(handlers)
        if product.setup:
            product.setup(self)
        return self

    def register_all(self):
        from importlib import import_module
        from decisionkit import PRODUCTS
        for name in PRODUCTS:
            mod = import_module(f"decisionkit.{name}.service")
            self.register(mod.PRODUCT)
        return self

    # sessions
    def anonymous(self) -> dict:
        return accounts.start_anonymous(self.db)

    def sign_in(self, token: str, handle: str, merge_trial: bool | None = None) -> dict:
        """Sign in. On a second device the account's workspace opens; this device's trial results are offered under
        "trial" and merged only when merge_trial is True (False keeps them apart; None leaves the offer open)."""
        out = accounts.sign_in(self.db, token, handle)
        trial = out.get("trial")
        if trial and merge_trial is not None:
            out["trial_decision"] = self.merge_trial(out["token"], trial["workspace_id"], bool(merge_trial))
        return out

    def merge_trial(self, token: str, trial_workspace_id: str, accept: bool) -> dict:
        out = accounts.decide_trial(self.db, token, trial_workspace_id, accept)
        if out.get("merged"):
            src, dst = Path(self.blobs.root) / trial_workspace_id, Path(self.blobs.root) / out["into"]
            if src.exists():
                dst.mkdir(parents=True, exist_ok=True, mode=0o700)
                for f in src.iterdir():
                    f.replace(dst / f.name)
                src.rmdir()
        return out

    def open_on_device(self, handle: str, proof: str) -> dict:
        return accounts.open_on_device(self.db, handle, proof)

    def trials(self, token: str) -> list[dict]:
        return accounts.trials(self.db, self.session(token).get("account_id"))

    def session(self, token: str) -> dict:
        return accounts.resolve(self.db, token)

    # the gateway
    def call(self, token: str, method: str, path: str, payload: dict | None = None, purpose: str | None = None,
             idem_key: str | None = None) -> dict:
        payload = copy.deepcopy(payload or {})
        session = self.session(token)
        ws = session["workspace_id"]
        route = self.routes.get((method.upper(), path))
        if route is None:
            raise LookupError(f"no route {method} {path}")
        product, ep = route
        purpose = purpose or payload.pop("purpose", None)
        if purpose != ep.purpose:
            raise InputError(f"purpose must be '{ep.purpose}' for {method} {path}")
        sent = payload
        if ep.samples is not None and isinstance(payload.get("sample"), str):
            built_in = ep.samples()
            if payload["sample"] not in built_in:
                raise InputError(f"unknown sample '{payload['sample']}'; choose one of: {', '.join(sorted(built_in))}")
            payload = {**copy.deepcopy(built_in[payload["sample"]]), "sample": payload["sample"]}
        missing = [k for k in ep.required if k not in payload or payload[k] in (None, "")]
        if missing:
            raise InputError(f"missing input: {', '.join(missing)}")
        if ep.needs_account and not session["signed_in"]:
            raise NeedsSignIn(f"sign in to {ep.public_doc or 'save this'}")
        controls.require(self.db, f"capability:{product.name}")
        controls.require_samples_allowed(self.db, sent)
        req_digest = digest({"m": method.upper(), "p": path, "b": payload})
        if idem_key:
            row = self.db.one("SELECT request_digest, response_json FROM idempotency WHERE workspace_id=? AND idem_key=?", (ws, idem_key))
            if row is not None:
                if row["request_digest"] != req_digest:
                    raise Conflict("this idempotency key was used for a different request")
                with self.db.tx() as c:
                    ledger.meter(c, ws, "replay")
                out = json.loads(row["response_json"])
                out["_replayed"] = True
                return out
        ctx = Context(self, session, product, ep)
        try:
            res = ep.handler(ctx, payload)
        except (InputError, NeedsSignIn, Paused, PermissionError, ModelTimeout, ModelMalformed, ValueError):
            with self.db.tx() as c:
                ledger.meter(c, ws, "failure")
            raise
        out = self._persist(ctx, product, ep, payload, res) if isinstance(res, Result) else res
        if isinstance(res, Result) or not isinstance(res, dict) or not res.get("_no_meter"):
            with self.db.tx() as c:
                ledger.meter(c, ws, "success")
                if idem_key:
                    c.execute("INSERT INTO idempotency VALUES (?,?,?,?,?)", (ws, idem_key, req_digest, json.dumps(out, default=str), now_iso()))
        return out

    def _persist(self, ctx: Context, product: Product, ep: Endpoint, payload: dict, res: Result) -> dict:
        res.supersedes = res.supersedes or ctx.supersedes
        res.finalize(payload)
        body = res.to_dict()
        with self.db.tx() as c:
            c.execute("INSERT INTO results VALUES (?,?,?,?,?,?,?,?,?,?,0,NULL,0,NULL,?)",
                      (res.result_id, ctx.workspace_id, product.name, res.status, res.rule_version, res.checked_at,
                       res.input_digest, json.dumps({"route": [ep.method.upper(), ep.path], "payload": payload}, default=str),
                       json.dumps(body, default=str), res.supersedes, 1 if res.solved else 0))
            body_before = json.dumps(body, sort_keys=True, default=str)
            for e in res.evidence:
                c.execute("INSERT INTO evidence VALUES (?,?,?,?) ON CONFLICT DO NOTHING",
                          (e.digest, res.result_id, ctx.workspace_id, json.dumps(e.to_dict(), default=str)))
            for name, version in res.sources:
                c.execute("INSERT INTO result_sources VALUES (?,?,?,?) ON CONFLICT DO NOTHING", (res.result_id, name, version, ctx.workspace_id))
            c.execute("INSERT INTO search_index VALUES (?,?,?,?) ON CONFLICT DO NOTHING",
                      (ctx.workspace_id, res.result_id, product.name, _index_text(body)))
            for kind, units in ctx._costs:
                ledger.record_cost(c, ctx.workspace_id, product.name, kind, units, res.result_id)
            ledger.record_cost(c, ctx.workspace_id, product.name, "storage", max(1, len(json.dumps(body, default=str)) // 1024), res.result_id)
            for fn in ctx._after:
                fn(c, res)
            if isinstance(payload.get("handoff_id"), str):
                dossier.attach_received(c, ctx.workspace_id, payload["handoff_id"], product.name, res.result_id)
            # callbacks may add to the result (e.g. revoked reminders, expired approvals): store what they added
            body = res.to_dict()
            if json.dumps(body, sort_keys=True, default=str) != body_before:
                c.execute("UPDATE results SET body_json=?, status=? WHERE result_id=?", (json.dumps(body, default=str), res.status, res.result_id))
            outbox.emit(c, ctx.workspace_id, "result.created", {"result_id": res.result_id, "product": product.name, "status": res.status})
        return body

    # corrections (plan p.2, p.9): a correction makes a new result; the old one goes stale
    def correct(self, token: str, result_id: str, corrections: dict, reason: str = "user correction") -> dict:
        """A household member (not a viewer) may correct a result shared with them; the new result stays in the
        owner's workspace and stays shared like the old one."""
        session = self.session(token)
        row = self.db.one("SELECT * FROM results WHERE result_id=?", (result_id,))
        role = self._access(session, row, "correct")
        if role != "self":
            session = {"workspace_id": row["workspace_id"], "account_id": session["account_id"], "signed_in": True}
        if row["stale"]:
            raise InputError("this result was already replaced; correct the newest one")
        stored = json.loads(row["input_json"])
        method, path = stored["route"]
        payload = copy.deepcopy(stored["payload"])
        for dotted, value in corrections.items():
            _set_path(payload, dotted, value)
        product, ep = self.routes[(method, path)]
        ctx = Context(self, session, product, ep)
        ctx.supersedes = result_id
        controls.require(self.db, f"capability:{product.name}")
        new = ep.handler(ctx, payload)
        if not isinstance(new, Result):
            raise InputError("this endpoint does not produce a result to correct")
        old_body = json.loads(row["body_json"])

        def _expire(conn, res):
            conn.execute("UPDATE results SET stale=1, stale_reason=? WHERE result_id=?", (f"{reason}; replaced by {res.result_id}", result_id))
            revoked = reminders.revoke_for_result(conn, session["workspace_id"], result_id, f"replaced by {res.result_id}")
            res.data.setdefault("_correction", {})["revoked_reminders"] = revoked
            if product.on_superseded:
                product.on_superseded(ctx, conn, old_body, res)
            if row["dossier_id"]:
                conn.execute("UPDATE results SET dossier_id=? WHERE result_id=?", (row["dossier_id"], res.result_id))
            for sh in conn.execute("SELECT * FROM household_shares WHERE kind='result' AND ref=? AND revoked_at IS NULL", (result_id,)).fetchall():
                conn.execute("INSERT INTO household_shares VALUES (?,?,?,?,?,?,?,NULL)",
                             (new_id("share"), sh["household_id"], sh["workspace_id"], "result", res.result_id, sh["shared_by"], now_iso()))
        ctx._after.insert(0, _expire)
        new_body = self._persist(ctx, product, ep, payload, new)
        return {"result": new_body, "replaced": result_id, "changes": diff(old_body.get("data", {}), new_body.get("data", {})),
                "old_status": old_body.get("status"), "new_status": new_body.get("status")}

    # access checks
    def _access(self, session: dict, row, action: str = "read") -> str:
        """Ordinary check: "self" for the session's own rows, else the household role allowing `action`.
        Refuses with PermissionError (HTTP 403); a refusal never pauses anything."""
        if row is None:
            raise PermissionError("no such result in this workspace")
        if row["workspace_id"] == session["workspace_id"]:
            return "self"
        role = accounts.shared_role(self.db, session.get("account_id"), row["workspace_id"], row["product"], row["result_id"])
        if role is None:
            raise PermissionError("no such result in this workspace")
        if not accounts.can(role, action):
            raise PermissionError(f"a household {role} cannot {action} this result")
        return role

    def _guard_egress(self, session: dict, workspace_id: str, product: str | None, result_id: str | None = None, what: str = "result") -> str:
        """Defensive check right before a row leaves the gateway. A row the session may not see means the ordinary
        checks failed: the `cross_account_read` stop condition pauses the capability and the read is refused."""
        if workspace_id == session["workspace_id"]:
            return "self"
        role = accounts.shared_role(self.db, session.get("account_id"), workspace_id, product, result_id)
        if role is not None:
            return role
        controls.stop(self.db, product if product in self.products else "platform", "cross_account_read",
                      {"what": what, "result_id": result_id, "session_workspace": session["workspace_id"], "row_workspace": workspace_id})
        raise CrossAccountRead(f"blocked: a {what} of another account reached the output; {product or 'platform'} is paused for review")

    def _body(self, session: dict, row) -> dict:
        role = self._guard_egress(session, row["workspace_id"], row["product"], row["result_id"])
        body = json.loads(row["body_json"])
        body["stale"] = bool(row["stale"])
        body["stale_reason"] = row["stale_reason"]
        body["frozen"] = bool(row["frozen"])
        body["dossier_id"] = row["dossier_id"] if role == "self" else None
        body["access"] = "own" if role == "self" else {"shared": True, "household_role": role,
                                                       "can_correct": accounts.can(role, "correct")}
        return body

    def _own_result_rows(self, workspace_id: str, product: str | None = None):
        q = "SELECT * FROM results WHERE workspace_id=?" + (" AND product=?" if product else "") + " ORDER BY checked_at, result_id"
        return self.db.query(q, (workspace_id, product) if product else (workspace_id,))

    # reading
    def result(self, token: str, result_id: str) -> dict:
        session = self.session(token)
        row = self.db.one("SELECT * FROM results WHERE result_id=?", (result_id,))
        self._access(session, row, "read")
        return self._body(session, row)

    def results(self, token: str, product: str | None = None) -> list[dict]:
        """The session's own results, then results shared with it through a household (marked access.shared)."""
        session = self.session(token)
        out = [self._body(session, r) for r in self._own_result_rows(session["workspace_id"], product)]
        for sh in accounts.shared_results(self.db, session.get("account_id"), session["workspace_id"], product):
            row = self.db.one("SELECT * FROM results WHERE result_id=?", (sh["result_id"],))
            if row is not None:
                out.append(self._body(session, row))
        return out

    def todos(self, token: str) -> dict:
        """Own to-dos, plus per household: its shared to-dos and the to-dos and reminders of results shared into it."""
        session = self.session(token)
        out = reminders.todos(self.db, session["workspace_id"])
        acct = session.get("account_id")
        if not acct:
            return out
        houses = []
        for h in self.db.query("SELECT h.household_id, h.name, h.workspace_id, m.role FROM household_members m JOIN households h "
                               "ON h.household_id=m.household_id WHERE m.account_id=? AND m.left_at IS NULL ORDER BY h.created_at", (acct,)):
            rows = [dict(r) for r in self.db.query("SELECT * FROM todos WHERE workspace_id=? ORDER BY updated_at DESC", (h["workspace_id"],))]
            ids = [x["result_id"] for x in accounts.shared_results(self.db, acct, session["workspace_id"], household_id=h["household_id"])]
            rems = []
            if ids:
                marks = ",".join("?" * len(ids))
                rows += [dict(r) for r in self.db.query(f"SELECT * FROM todos WHERE result_id IN ({marks}) ORDER BY updated_at DESC", ids)]
                rems = [dict(r) for r in self.db.query(f"SELECT * FROM reminders WHERE result_id IN ({marks}) AND state IN "
                                                       "('scheduled','sent','in_app') ORDER BY due_date", ids)]
            for x in rows + rems:
                self._guard_egress(session, x["workspace_id"], x.get("product"), x.get("result_id"), what="to-do or reminder")
            houses.append({"household_id": h["household_id"], "name": h["name"], "role": h["role"],
                           "today": [x for x in rows if x["state"] == "today"], "handled": [x for x in rows if x["state"] == "handled"],
                           "reminders": rems})
        if houses:
            out["household"] = houses
        return out

    def run_queue(self) -> dict:
        return outbox.run_pending(self.db, self.event_handlers)

    def index_drop(self, workspace_id: str):
        with self.db.tx() as c:
            c.execute("DELETE FROM search_index WHERE workspace_id=?", (workspace_id,))

    def search(self, token: str, text: str) -> list[dict]:
        session = self.session(token)
        ws = session["workspace_id"]
        like = "%" + text.replace("%", "").replace("_", "")[:80] + "%"
        rows = [dict(r) for r in self.db.query("SELECT workspace_id, result_id, product FROM search_index WHERE workspace_id=? AND text LIKE ? "
                                                "ORDER BY result_id", (ws, like))]
        for sh in accounts.shared_results(self.db, session.get("account_id"), ws):
            r = self.db.one("SELECT workspace_id, result_id, product FROM search_index WHERE result_id=? AND text LIKE ?", (sh["result_id"], like))
            if r is not None:
                rows.append(dict(r))
        out = []
        for r in rows:
            role = self._guard_egress(session, r["workspace_id"], r["product"], r["result_id"], what="search hit")
            out.append({"result_id": r["result_id"], "product": r["product"], **({} if role == "self" else {"shared": True})})
        return out

    # dossiers
    def new_dossier(self, token: str, title: str) -> str:
        return dossier.create(self.db, self.session(token)["workspace_id"], title)

    def attach(self, token: str, dossier_id: str, result_id: str, role: str | None = None):
        """Put one of your saved results into a purchase record. Without a role, the product's usual role is used."""
        ws = self.session(token)["workspace_id"]
        r = self.db.one("SELECT product, workspace_id FROM results WHERE result_id=?", (result_id,))
        if r is None or r["workspace_id"] != ws:
            raise PermissionError("no such result in this workspace")
        with self.db.tx() as c:
            return dossier.attach(c, ws, dossier_id, r["product"], role, result_id)

    def propose_link(self, token: str, result_id: str, to_product: str, values: dict, dossier_id: str | None = None) -> dict:
        res = self.result(token, result_id)
        return dossier.propose(self.db, self.session(token)["workspace_id"], res, to_product, values, dossier_id)

    def decide_link(self, token: str, handoff_id: str, accept: bool) -> dict:
        return dossier.decide(self.db, self.session(token)["workspace_id"], handoff_id, accept)

    def unlink(self, token: str, handoff_id: str) -> dict:
        return dossier.unlink(self.db, self.session(token)["workspace_id"], handoff_id)

    def dossiers(self, token: str) -> dict:
        return dossier.list_all(self.db, self.session(token)["workspace_id"])

    def dossier(self, token: str, dossier_id: str) -> dict:
        session = self.session(token)
        view = dossier.view(self.db, session["workspace_id"], dossier_id)
        self._guard_egress(session, view["dossier"]["workspace_id"], None, None, what="purchase record")
        for i in view["items"]:
            self._guard_egress(session, i["workspace_id"], i["product"], i["result_id"], what="purchase record item")
        for h in view["handoffs"]:
            self._guard_egress(session, h["workspace_id"], h.get("to_product"), h.get("from_result"), what="hand-off")
        return view

    def accepted_fields(self, token: str, handoff_id: str, to_product: str) -> dict:
        return dossier.accepted_fields(self.db, self.session(token)["workspace_id"], handoff_id, to_product)

    def export_handoff(self, token: str, handoff_id: str) -> dict:
        """An accepted hand-off as a file for the receiving tool's repository (core/handoff_file.py)."""
        from . import handoff_file
        return handoff_file.export(self.db, self.session(token)["workspace_id"], handoff_id)

    def import_handoff(self, token: str, doc, dossier_id: str | None = None) -> dict:
        """A hand-off file from another tool's repository: stored as a source record and proposed again here. With
        `dossier_id` (a purchase of this workspace) the record joins that purchase instead of a new one."""
        from decisionkit import PRODUCTS
        from . import handoff_file
        session = self.session(token)
        if not session.get("signed_in"):
            raise NeedsSignIn("importing a hand-off saves a purchase record; sign in first")
        if dossier_id is not None:
            self.dossier(token, dossier_id)        # must be this workspace's purchase
        return handoff_file.import_file(self.db, session["workspace_id"], doc, PRODUCTS, dossier_id)


def _index_text(body: dict) -> str:
    data = body.get("data", {})
    words = [body.get("product", ""), body.get("status", "")]
    for k in ("title", "item_title", "merchant", "merchant_name", "seller_name", "document_title", "model", "summary"):
        v = data.get(k)
        if isinstance(v, str):
            words.append(v)
    return " ".join(words)[:500]


def _set_path(obj, dotted: str, value):
    parts = dotted.split(".")
    cur = obj
    for p in parts[:-1]:
        if isinstance(cur, list):
            cur = cur[int(p)]
        else:
            cur = cur.setdefault(p, {})
    last = parts[-1]
    if isinstance(cur, list):
        cur[int(last)] = value
    else:
        cur[last] = value


def diff(old, new, prefix: str = "") -> list[dict]:
    """Flat list of changed values between two result data dicts (for "what changed")."""
    out = []
    if isinstance(old, dict) and isinstance(new, dict):
        for k in sorted(set(old) | set(new)):
            if k.startswith("_"):
                continue
            out += diff(old.get(k), new.get(k), f"{prefix}{k}.")
    elif isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        for i, (a, b) in enumerate(zip(old, new)):
            out += diff(a, b, f"{prefix}{i}.")
    elif old != new:
        out.append({"field": prefix.rstrip("."), "before": old, "after": new})
    return out
