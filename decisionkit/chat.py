"""Structured message interface (plan p.9 and p.13: chat interface, structured messages, agent channels).

A message is a JSON object. It reaches the same business layer as HTTP and the SDK.

  {"type": "request", "id": "m1", "call": "POST /quotes/evaluate", "purpose": "evaluate_quote", "payload": {...}}
  {"type": "correct", "id": "m2", "result_id": "res_...", "corrections": {"items.0.delivered_on": "2026-12-03"}}
  {"type": "todos", "id": "m3"}
  {"type": "route", "id": "m4", "text": "Order #123 delivered Dec 1"}
  {"type": "describe"}  -> lists every call, its purpose and its required inputs (for agent platforms)

Replies: {"type": "result" | "error" | "todos" | "route" | "describe", "in_reply_to": id, ...}.
"""
from __future__ import annotations

from . import router


def describe(kit) -> dict:
    calls = []
    for (method, path), (product, ep) in sorted(kit.routes.items()):
        calls.append({"call": f"{method} {path}", "product": product.name, "purpose": ep.purpose,
                      "required": list(ep.required), "needs_account": ep.needs_account, "doc": ep.public_doc})
    return {"type": "describe", "protocol": "decisionkit-chat/1", "calls": calls}


def handle(kit, token: str, msg: dict) -> dict:
    from .server import error_body
    mid = msg.get("id")
    kind = msg.get("type")
    try:
        if kind == "describe":
            return {**describe(kit), "in_reply_to": mid}
        if kind == "route":
            return {"type": "route", "in_reply_to": mid, **router.classify(msg.get("text", ""), msg.get("filename", ""))}
        if kind == "todos":
            return {"type": "todos", "in_reply_to": mid, **kit.todos(token)}
        if kind == "correct":
            return {"type": "result", "in_reply_to": mid, **kit.correct(token, msg["result_id"], msg.get("corrections", {}))}
        if kind == "request":
            method, path = msg["call"].split(" ", 1)
            out = kit.call(token, method, path, msg.get("payload", {}), purpose=msg.get("purpose"), idem_key=msg.get("idempotency_key"))
            return {"type": "result", "in_reply_to": mid, "result": out}
        return {"type": "error", "in_reply_to": mid, "error": "unknown_type", "message": f"unknown message type {kind!r}"}
    except KeyError as exc:
        return {"type": "error", "in_reply_to": mid, "error": "input_error", "message": f"missing field {exc}"}
    except Exception as exc:  # noqa: BLE001
        code, err = error_body(exc)
        return {"type": "error", "in_reply_to": mid, "status": code, **err}
