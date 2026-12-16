"""Python SDK. Works in-process (no server) or over HTTP; both reach the same business layer.

    from decisionkit.sdk import Client
    c = Client()                      # in-process, data in DK_HOME or ./.dk-data
    c = Client("http://127.0.0.1:8765")  # over HTTP
    r = c.evaluate_quote({...})
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from urllib.parse import urlencode
from .core import loopback

PURPOSES = {
    ("POST", "/quotes/evaluate"): "evaluate_quote",
    ("POST", "/clauses/review"): "review_clauses",
    ("GET", "/policies"): "look_up_policy",
    ("POST", "/returns/resolve"): "resolve_returns",
    ("POST", "/recalls/check"): "check_recalls",
}


class ApiError(RuntimeError):
    def __init__(self, status: int, body: dict):
        super().__init__(f"{status} {body.get('error')}: {body.get('message')}")
        self.status, self.body = status, body


class Client:
    def __init__(self, base_url: str | None = None, home=None, token: str | None = None):
        self.base_url = base_url.rstrip("/") if base_url else None
        self.kit = None
        if not self.base_url:
            from .core.kit import Toolkit
            self.kit = Toolkit(home).register_all()
        self.token = token or self._anon()

    # transport
    def _http(self, method: str, path: str, body: dict | None = None, headers: dict | None = None, query: dict | None = None):
        url = self.base_url + "/api" + path + (("?" + urlencode(query)) if query else "")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
        if getattr(self, "token", None):
            req.add_header("Authorization", "Bearer " + self.token)
        try:
            with loopback.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            with exc:
                raise ApiError(exc.code, json.loads(exc.read() or b"{}")) from None

    def _anon(self) -> str:
        if self.kit:
            return self.kit.anonymous()["token"]
        self.token = None
        return self._http("POST", "/session/anonymous", {})["token"]

    def call(self, method: str, path: str, payload: dict, idem_key: str | None = None, purpose: str | None = None) -> dict:
        """purpose: required by the gateway; defaults for the five main interfaces, otherwise the route's own purpose."""
        purpose = purpose or payload.get("purpose") or PURPOSES.get((method, path)) or self._route_purpose(method, path)
        payload = {k: v for k, v in payload.items() if k != "purpose"}
        if self.kit:
            return self.kit.call(self.token, method, path, payload, purpose=purpose, idem_key=idem_key)
        headers = {"X-Purpose": purpose or ""}
        if idem_key:
            headers["Idempotency-Key"] = idem_key
        if method == "GET":
            return self._http("GET", path, None, headers, payload)
        return self._http("POST", path, payload, headers)

    def _route_purpose(self, method: str, path: str):
        if self.kit:
            route = self.kit.routes.get((method.upper(), path))
            return route[1].purpose if route else None
        if not hasattr(self, "_described"):
            self._described = {c["call"]: c["purpose"] for c in self._http("POST", "/chat", {"type": "describe"})["calls"]}
        return self._described.get(f"{method.upper()} {path}")

    # sessions
    def sign_in(self, handle: str, merge_trial: bool | None = None) -> dict:
        """Sign in. With an existing handle (second device) the account's workspace opens; this device's trial results
        come back under "trial" and are merged only with merge_trial=True (or later with merge_trial())."""
        if self.kit:
            out = self.kit.sign_in(self.token, handle, merge_trial)
        else:
            body = {"handle": handle}
            if merge_trial is not None:
                body["merge_trial"] = merge_trial
            out = self._http("POST", "/session/sign-in", body)
        self.token = out["token"]
        return out

    def merge_trial(self, trial_workspace_id: str, accept: bool = True) -> dict:
        if self.kit:
            return self.kit.merge_trial(self.token, trial_workspace_id, accept)
        return self._http("POST", "/session/trial", {"workspace_id": trial_workspace_id, "accept": accept})

    def open_on_device(self, handle: str, proof: str) -> dict:
        """Open an existing account on this device without an anonymous trial (proof stands in for an identity provider)."""
        out = self.kit.open_on_device(handle, proof) if self.kit else self._http("POST", "/session/open", {"handle": handle, "proof": proof})
        self.token = out["token"]
        return out

    # the five interfaces (plan p.9)
    def evaluate_quote(self, payload: dict, idem_key: str | None = None) -> dict:
        return self.call("POST", "/quotes/evaluate", payload, idem_key)

    def review_clauses(self, payload: dict) -> dict:
        return self.call("POST", "/clauses/review", payload)

    def policies(self, **query) -> dict:
        return self.call("GET", "/policies", query)

    def resolve_returns(self, payload: dict) -> dict:
        return self.call("POST", "/returns/resolve", payload)

    def check_recalls(self, payload: dict) -> dict:
        return self.call("POST", "/recalls/check", payload)

    def check_recalls_batch(self, payload: dict) -> dict:
        return self.call("POST", "/recalls/batch", payload)

    # shared
    def correct(self, result_id: str, corrections: dict) -> dict:
        if self.kit:
            return self.kit.correct(self.token, result_id, corrections)
        return self._http("POST", f"/results/{result_id}/correct", {"corrections": corrections})

    def todos(self) -> dict:
        return self.kit.todos(self.token) if self.kit else self._http("GET", "/todos")

    def result(self, result_id: str) -> dict:
        return self.kit.result(self.token, result_id) if self.kit else self._http("GET", f"/results/{result_id}")

    def results(self, product: str | None = None) -> list:
        if self.kit:
            return self.kit.results(self.token, product)
        return self._http("GET", "/results", query={"product": product} if product else None)

    def accepted_fields(self, handoff_id: str, to_product: str) -> dict:
        if self.kit:
            return self.kit.accepted_fields(self.token, handoff_id, to_product)
        raise ApiError(400, {"error": "input_error", "message": "accepted_fields is read inside a product call; pass handoff_id in the payload"})
