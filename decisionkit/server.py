"""HTTP service: the five product interfaces, the shared platform endpoints and the web app.

Run: python3 -m decisionkit serve [--port 8765]. Stdlib only. Every channel goes through Toolkit.call (the gateway).
Headers: Authorization: Bearer <token>; X-Purpose: <purpose> (or "purpose" in the body); Idempotency-Key: <key>.
"""
from __future__ import annotations

import json
import mimetypes
import os
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import agentverse, chat, router
from .core import accounts, controls, household, integrations, ledger, simocr
from .core.ids import new_id, now_iso
from .core.accounts import AuthError
from .core.controls import Paused
from .core.kit import Conflict, InputError, NeedsSignIn, Toolkit
from .core.simmodel import ModelMalformed, ModelTimeout

SITE = Path(__file__).resolve().parent.parent / "site"
MAX_BODY = 12 * 1024 * 1024

ERRORS = [(InputError, 400, "input_error"), (NeedsSignIn, 401, "needs_sign_in"), (AuthError, 401, "auth_error"),
          (integrations.ConsentNeeded, 403, "consent_needed"), (PermissionError, 403, "forbidden"), (LookupError, 404, "not_found"), (Conflict, 409, "conflict"),
          (Paused, 503, "paused"), (ModelTimeout, 504, "model_timeout"), (ModelMalformed, 502, "model_malformed"),
          (ValueError, 400, "input_error")]


def error_body(exc: Exception) -> tuple[int, dict]:
    for cls, code, kind in ERRORS:
        if isinstance(exc, cls):
            body = {"error": kind, "message": str(exc)}
            if isinstance(exc, Paused):
                body.update(target=exc.target, reason=exc.reason)
            return code, body
    return 500, {"error": "internal", "message": "unexpected error; your draft is kept in this browser"}


class Platform:
    """Shared endpoints that are not one product's business: sessions, results, to-dos, dossiers, status."""

    def __init__(self, kit: Toolkit):
        self.kit = kit
        self.routes = {
            ("POST", "/session/anonymous"): lambda t, b, q: kit.anonymous(),
            ("POST", "/session/sign-in"): lambda t, b, q: kit.sign_in(t, _need(b, "handle"), b.get("merge_trial")),
            ("POST", "/session/open"): lambda t, b, q: kit.open_on_device(_need(b, "handle"), _need(b, "proof")),
            ("POST", "/session/trial"): lambda t, b, q: kit.merge_trial(t, _need(b, "workspace_id"), b.get("accept") is True),
            ("GET", "/session"): lambda t, b, q: self.public_session(t),
            ("POST", "/route"): lambda t, b, q: router.classify(b.get("text", ""), b.get("filename", ""), b.get("recognized", "")),
            ("POST", "/capture"): lambda t, b, q: self.capture(b),
            ("GET", "/results"): lambda t, b, q: kit.results(t, q.get("product")),
            ("GET", "/todos"): lambda t, b, q: kit.todos(t),
            ("GET", "/dossiers"): lambda t, b, q: kit.dossiers(t),
            ("POST", "/dossiers"): lambda t, b, q: {"dossier_id": kit.new_dossier(t, _need(b, "title"))},
            ("POST", "/handoffs/import"): lambda t, b, q: kit.import_handoff(t, b.get("file"), b.get("dossier_id") or None),
            ("POST", "/links/propose"): lambda t, b, q: kit.propose_link(t, _need(b, "result_id"), _need(b, "to_product"), b.get("values", {}), b.get("dossier_id")),
            ("POST", "/search"): lambda t, b, q: kit.search(t, _need(b, "text")),
            ("POST", "/chat"): lambda t, b, q: chat.handle(kit, t, b),
            ("GET", "/status"): lambda t, b, q: self.status(),
            ("GET", "/health"): lambda t, b, q: {"ok": True},
            ("GET", "/usage"): lambda t, b, q: self.usage(t),
            ("GET", "/costs"): lambda t, b, q: ledger.cost_report(kit.db, kit.session(t)["workspace_id"]),
            ("GET", "/metrics"): lambda t, b, q: self.metrics(t),
            ("GET", "/households"): lambda t, b, q: household.mine(kit.db, t),
            ("POST", "/households"): lambda t, b, q: household.create(kit.db, t, b.get("name", "")),
            ("POST", "/households/invite"): lambda t, b, q: household.invite(kit.db, t, _need(b, "household_id"), b.get("role", "member")),
            ("POST", "/households/accept"): lambda t, b, q: household.accept(kit.db, t, _need(b, "code")),
            ("POST", "/households/leave"): lambda t, b, q: household.leave(kit.db, t, _need(b, "household_id")),
            ("POST", "/households/remove"): lambda t, b, q: household.remove_member(kit.db, t, _need(b, "household_id"), _need(b, "handle")),
            ("POST", "/households/share"): lambda t, b, q: household.share(kit.db, t, _need(b, "household_id"), b.get("result_id"), b.get("product")),
            ("POST", "/households/unshare"): lambda t, b, q: household.unshare(kit.db, t, _need(b, "share_id")),
            ("POST", "/households/todos"): lambda t, b, q: household.add_todo(kit.db, t, _need(b, "household_id"), b.get("title", ""), b.get("detail", "")),
            ("POST", "/households/todos/done"): lambda t, b, q: household.complete_todo(kit.db, t, _need(b, "household_id"), _need(b, "todo_id")),
            ("GET", "/integrations"): lambda t, b, q: integrations.status(kit.db, kit.session(t)["workspace_id"]),
            ("GET", "/integrations/memory"): lambda t, b, q: integrations.memory_list(kit.db, kit.session(t)["workspace_id"]),
            ("GET", "/agent/manifest"): lambda t, b, q: agentverse.manifest(kit),
            ("POST", "/agent/chat"): lambda t, b, q: {"messages": agentverse.handle(kit, t, b)},
            ("POST", "/me/delete"): lambda t, b, q: self.exit(t, b),
            ("POST", "/support"): lambda t, b, q: self.support(t, b),
            ("GET", "/support"): lambda t, b, q: self.support_list(t),
        }

    def public_session(self, token: str) -> dict:
        s = self.kit.session(token)
        return {"workspace_id": s["workspace_id"], "signed_in": s["signed_in"], "handle": accounts.handle_of(self.kit.db, s.get("account_id")),
                "pending_trials": accounts.trials(self.kit.db, s.get("account_id"))}

    def capture(self, body: dict) -> dict:
        if controls.samples_only(self.kit.db) and (body.get("data_base64") or str(body.get("text") or "").strip()):
            raise controls.SamplesOnly()
        return capture(body)

    def usage(self, token: str) -> dict:
        ws = self.kit.session(token)["workspace_id"]
        return {**ledger.quota(self.kit.db, ws), "costs": ledger.cost_report(self.kit.db, ws)}

    def metrics(self, token: str) -> dict:
        ws = self.kit.session(token)["workspace_id"]
        return {"products": ledger.metrics_report(self.kit.db, workspace_id=ws), "contribution": ledger.contribution_report(self.kit.db, ws),
                "savings_rule": "a saving counts only as a traceable same-spec price difference or a refund you confirmed"}

    def status(self) -> dict:
        switches = [dict(r) for r in self.kit.db.query("SELECT target, state, reason, since FROM switches ORDER BY target")]
        sources = [controls.source_status(self.kit.db, r["source"]) for r in self.kit.db.query("SELECT source FROM sources ORDER BY source")]
        from . import PRODUCTS, __version__, simulated_parts
        versions = {n: getattr(pr, "rule_version", "") for n, pr in sorted(self.kit.products.items())}
        return {"service": "ok", "app_version": __version__, "rule_versions": versions,
                "products": sorted(self.kit.products), "switches": switches, "sources": sources,
                "samples_only": controls.samples_only(self.kit.db),
                "simulated": simulated_parts([p for p in PRODUCTS if p in self.kit.products])}

    SUPPORT_TOPICS = ("wrong_result", "refund", "cancel", "delete_my_data", "other")

    def support(self, token: str, body: dict) -> dict:
        """Support entry (plan p.9 E). Kept in this workspace only; a person answers in the app."""
        topic = body.get("topic")
        if topic not in self.SUPPORT_TOPICS:
            raise InputError("topic must be one of " + ", ".join(self.SUPPORT_TOPICS))
        message = str(body.get("message") or "").strip()
        if not message:
            raise InputError("missing input: message")
        ws = self.kit.session(token)["workspace_id"]
        rid = new_id("sup")
        rec = {"reference": rid, "topic": topic, "message": message[:4000], "result_id": body.get("result_id"), "state": "received"}
        with self.kit.db.tx() as c:
            c.execute("INSERT INTO records (record_id, workspace_id, product, kind, body_json, created_at, updated_at, dedup_key) "
                      "VALUES (?,?,?,?,?,?,?,?)", (rid, ws, "platform", "support", json.dumps(rec), now_iso(), now_iso(), rid))
        return {**rec, "note": "Received. This demo build has no staff inbox; requests stay in your workspace and are deleted with it."}

    def support_list(self, token: str) -> dict:
        ws = self.kit.session(token)["workspace_id"]
        rows = self.kit.db.query("SELECT body_json, created_at FROM records WHERE workspace_id=? AND product='platform' AND kind='support' "
                                 "ORDER BY created_at DESC", (ws,))
        return {"requests": [{**json.loads(r["body_json"]), "created_at": r["created_at"]} for r in rows]}

    def exit(self, token: str, body: dict) -> dict:
        if body.get("confirm") != "delete everything":
            raise InputError("send confirm: 'delete everything' to delete this workspace")
        ws = self.kit.session(token)["workspace_id"]
        return self.kit.lifecycle.exit_workspace(ws)

    def dynamic(self, method: str, path: str, token: str, body: dict, q: dict):
        parts = [p for p in path.split("/") if p]
        if method == "GET" and len(parts) == 2 and parts[0] == "results":
            return self.kit.result(token, parts[1])
        if method == "POST" and len(parts) == 3 and parts[0] == "results" and parts[2] == "correct":
            return self.kit.correct(token, parts[1], _need(body, "corrections"), body.get("reason", "user correction"))
        if method == "GET" and len(parts) == 2 and parts[0] == "dossiers":
            return self.kit.dossier(token, parts[1])
        if method == "POST" and len(parts) == 3 and parts[0] == "dossiers" and parts[2] == "attach":
            return {"item_id": self.kit.attach(token, parts[1], _need(body, "result_id"), body.get("role") or None)}
        if method == "GET" and len(parts) == 2 and parts[0] == "households":
            return household.view(self.kit.db, token, parts[1])
        if method == "POST" and len(parts) == 3 and parts[0] == "integrations" and parts[2] in ("enable", "disable", "run"):
            ws = self.kit.session(token)["workspace_id"]
            if parts[2] == "enable":
                return integrations.enable(self.kit.db, ws, parts[1], body.get("consent"))
            if parts[2] == "disable":
                return integrations.disable(self.kit.db, ws, parts[1])
            if controls.samples_only(self.kit.db) and controls.has_user_material(body):
                raise controls.SamplesOnly()
            return integrations.run(self.kit.db, ws, parts[1], body)
        if method == "POST" and len(parts) == 3 and parts[0] == "links" and parts[2] in ("accept", "decline"):
            return self.kit.decide_link(token, parts[1], parts[2] == "accept")
        if method == "GET" and len(parts) == 3 and parts[0] == "links" and parts[2] == "export":
            return self.kit.export_handoff(token, parts[1])
        if method == "POST" and len(parts) == 3 and parts[0] == "links" and parts[2] == "unlink":
            return self.kit.unlink(token, parts[1])
        raise LookupError(f"no route {method} {path}")


def capture(body: dict) -> dict:
    """Read what the user brought (photo, file or pasted text) and suggest a product. Nothing is saved here."""
    text = body.get("text", "") or ""
    recognized = {}
    if body.get("data_base64"):
        import base64
        try:
            data = base64.b64decode(body["data_base64"], validate=True)
        except Exception:
            raise InputError("file data is not valid base64") from None
        name = (body.get("filename") or "").lower()
        if data.startswith(simocr.SIGNATURE):
            recognized = simocr.read_png(data)
        elif name.endswith((".txt", ".eml", ".md", ".csv")):
            recognized = {"status": "ok", "text": data.decode("utf-8", "replace"), "boxes": [], "simulated": False,
                          "label": "Text file read as is."}
        else:
            recognized = {"status": "unreadable", "text": "", "boxes": [], "simulated": True,
                          "reason": "this demo reads PNG demo images and text files; paste the text instead"}
    route = router.classify(text, body.get("filename", ""), recognized.get("text", ""))
    return {"recognized": recognized, "route": route, "text": text or recognized.get("text", "")}


def _need(body: dict, key: str):
    if body.get(key) in (None, ""):
        raise InputError(f"missing input: {key}")
    return body[key]


def make_handler(kit: Toolkit, platform: Platform):
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        server_version = "decisionkit"

        def finish(self):
            try:
                super().finish()
            finally:
                # Each HTTP worker owns its thread-local SQLite connection.
                kit.db.close()

        def log_message(self, fmt, *args):
            if os.environ.get("DK_HTTP_LOG"):
                super().log_message(fmt, *args)

        def _send(self, code: int, obj=None, raw: bytes | None = None, ctype="application/json"):
            data = raw if raw is not None else json.dumps(obj, default=str, indent=1).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise InputError("request too large")
            if not n:
                return {}
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError as exc:
                raise InputError(f"body is not JSON: {exc.msg}") from exc
            if not isinstance(body, dict):
                raise InputError("body must be a JSON object")
            return body

        def _token(self) -> str:
            auth = self.headers.get("Authorization", "")
            return auth[7:].strip() if auth.lower().startswith("bearer ") else ""

        def _api(self, method: str):
            url = urlparse(self.path)
            q = {k: v[-1] for k, v in parse_qs(url.query).items()}
            path = url.path.rstrip("/") or "/"
            try:
                body = self._body() if method == "POST" else {}
                token = self._token()
                if (method, path) in kit.routes:
                    payload = dict(q) if method == "GET" else body
                    out = kit.call(token, method, path, payload, purpose=self.headers.get("X-Purpose") or payload.pop("purpose", None),
                                   idem_key=self.headers.get("Idempotency-Key"))
                elif (method, path) in platform.routes:
                    out = platform.routes[(method, path)](token, body, q)
                else:
                    out = platform.dynamic(method, path, token, body, q)
                self._send(200, out)
            except Exception as exc:  # noqa: BLE001 - mapped to a status code
                code, err = error_body(exc)
                if code == 500 and os.environ.get("DK_DEBUG"):
                    traceback.print_exc()
                self._send(code, err)

        def _static(self) -> bool:
            path = urlparse(self.path).path
            if path.endswith("/"):
                path += "index.html"
            target = (SITE / path.lstrip("/")).resolve()
            if SITE not in target.parents and target != SITE:
                return False
            if target.is_dir():
                target = target / "index.html"
            if not target.is_file():
                return False
            ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            self._send(200, raw=target.read_bytes(), ctype=ctype)
            return True

        def do_GET(self):
            path = urlparse(self.path).path
            if path.startswith("/api/") or path in ("/policies", "/health", "/status", "/todos", "/results", "/session", "/usage", "/costs",
                                                    "/metrics", "/households", "/integrations", "/agent/manifest") \
                    or path.startswith(("/results/", "/dossiers/", "/households/")) or path in ("/dossiers", "/support"):
                if path.startswith("/api/"):
                    self.path = self.path[4:]
                return self._api("GET")
            if not self._static():
                self._send(404, {"error": "not_found", "message": path})

        def do_POST(self):
            if self.path.startswith("/api/"):
                self.path = self.path[4:]
            return self._api("POST")

    return Handler


def build(home=None, model=None) -> tuple[Toolkit, Platform]:
    kit = Toolkit(home, model).register_all()
    return kit, Platform(kit)


def serve(host: str = "127.0.0.1", port: int = 8765, home=None):
    kit, platform = build(home)
    httpd = ThreadingHTTPServer((host, port), make_handler(kit, platform))
    stop = threading.Event()

    def worker():
        """Background jobs: deliver outbox events and due reminders every few seconds."""
        from .core import reminders
        from .core.ids import now
        while not stop.wait(float(os.environ.get("DK_WORKER_SECONDS", "3"))):
            try:
                kit.run_queue()
                reminders.deliver_due(kit.db, now().date().isoformat())
            except Exception:  # noqa: BLE001 - a failed job is retried on the next tick
                if os.environ.get("DK_DEBUG"):
                    traceback.print_exc()
    threading.Thread(target=worker, name="dk-worker", daemon=True).start()
    print(f"decisionkit serving http://{host}:{port}/  (data in {kit.home})", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        httpd.server_close()
        kit.db.close()
