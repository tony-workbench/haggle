"""Optional channel: an offline Agentverse-style agent manifest and chat-protocol adapter (plan p.13).

NOT REGISTERED WITH ANY NETWORK. This module only shows how the toolkit would appear as an agent on an agent
directory: a manifest describing the agent and its calls, and an adapter that maps chat-protocol messages to the
toolkit's own structured message interface (decisionkit/chat.py -> Toolkit.call, the same gateway as HTTP and the SDK).
Registering it needs an account on such a network, an agent address and keys, none of which exist in this build.

Chat-protocol messages handled (the general shape of an agent chat protocol: a message with a list of content parts):
  {"type": "ChatMessage", "msg_id": "m1", "content": [{"type": "text", "text": "..."}]}
    - text that is a JSON object is passed to chat.handle as one decisionkit-chat/1 message;
    - any other text is routed with {"type": "route"} ("What do you have?").
  {"type": "ChatMessage", "content": [{"type": "start-session"}]} -> describe (the calls this agent offers)
  {"type": "ChatMessage", "content": [{"type": "end-session"}]}   -> acknowledged, nothing kept
Every reply is a ChatAcknowledgement for the incoming msg_id followed by a ChatMessage whose text part holds the JSON reply.
"""
from __future__ import annotations

import json

from . import PRODUCTS, TITLE, chat, simulated_sentence
from .core.ids import digest

NOT_REGISTERED = "not registered with any network; registration needs an account"
PROTOCOL = "decisionkit-chat/1 over an agent chat protocol (offline adapter)"


def _description() -> str:
    names = {"haggle": "Haggle", "fineprint": "Fine Print", "policybook": "Store Policy Book", "returnby": "Return By",
             "recallcheck": "Recall Check"}
    tools = [names[p] for p in PRODUCTS]
    if len(tools) == 1:
        return "%s, one decision tool with its own evidence record; the other tools are separate programs." % tools[0]
    return "%d decision tools (%s) sharing one evidence record." % (len(tools), ", ".join(tools))


def manifest(kit) -> dict:
    """The agent description a directory would show. Offline: no address, no keys, not published."""
    calls = chat.describe(kit)["calls"]
    return {
        "name": TITLE,
        "description": _description(),
        "protocols": [PROTOCOL],
        "region": "US",
        "registered": False,
        "registration": NOT_REGISTERED,
        "address": None,
        "calls": [{"call": c["call"], "purpose": c["purpose"], "required": c["required"], "needs_account": c["needs_account"]} for c in calls],
        "consent": "every hand-off between products needs the user's yes; nothing is shared by default",
        "simulated": simulated_sentence(),
    }


def _reply_id(msg_id: str, body: dict) -> str:
    # deterministic: the same incoming message and reply give the same id (no clock, no randomness)
    return "re-" + digest({"in": msg_id, "body": body})[7:23]


def handle(kit, token: str, message: dict) -> list[dict]:
    """Map one chat-protocol message to chat.handle and wrap the answer. Returns [ack, reply]."""
    if not isinstance(message, dict) or message.get("type") != "ChatMessage":
        return [{"type": "ChatMessage", "msg_id": _reply_id("", {"error": "bad"}),
                 "content": [{"type": "text", "text": json.dumps({"type": "error", "error": "input_error",
                                                                   "message": "expected a ChatMessage"})}]}]
    mid = str(message.get("msg_id") or "")
    parts = message.get("content") or []
    kinds = [p.get("type") for p in parts if isinstance(p, dict)]
    if "start-session" in kinds:
        body = {**chat.describe(kit), "registration": NOT_REGISTERED}
    elif "end-session" in kinds:
        body = {"type": "end-session", "kept": "nothing"}
    else:
        text = " ".join(p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text").strip()
        try:
            inner = json.loads(text) if text.startswith("{") else None
        except ValueError:
            inner = None
        body = chat.handle(kit, token, {**inner, "id": inner.get("id", mid)}) if isinstance(inner, dict) else \
            chat.handle(kit, token, {"type": "route", "id": mid, "text": text})
    ack = {"type": "ChatAcknowledgement", "acknowledged_msg_id": mid}
    reply = {"type": "ChatMessage", "msg_id": _reply_id(mid, body), "in_reply_to": mid,
             "content": [{"type": "text", "text": json.dumps(body, sort_keys=True, default=str)}]}
    return [ack, reply]
