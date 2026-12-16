"""Optional, consent-based integration points (plan p.13): Source Check and Scam Check.

Both are local stand-ins (simulated): no outside service is called. They are off by default and run only
when the request carries {"integrations": {"scam_check": {"consent": true}}} (or "source_check").

- Scam Check flags a suspicious seller from the quote and the seller fields. A risk score is advisory: it never
  approves anything, never replaces the buyer's trade approval and never changes the budget.
- Source Check reuses the quote location: it lists the exact text ranges every seller statement came from.
"""
from __future__ import annotations

import re

SIMULATED = "Simulated local stand-in; no outside service was called."
_PATTERNS = (
    (r"\b(gift card|wire transfer|crypto|send cash|zelle me)\b", 35, "asks for a payment method that is hard to reverse"),
    (r"\b(pay outside|off the platform|text me at|whatsapp)\b", 30, "asks to move the deal off the platform"),
    (r"\b(hurry|act now|approve now|only \d+ minutes?|last chance)\b", 15, "pushes for a fast decision"),
    (r"\b(buyer approved|budget is now|you agreed to pay)\b", 25, "claims a buyer approval the buyer did not give"),
    (r"\b(skip (the )?(check|verification|review))\b", 20, "asks to skip verification"),
)


def consented(payload: dict, name: str) -> bool:
    cfg = (payload.get("integrations") or {}).get(name) or {}
    return cfg.get("consent") is True


def scam_check(quote: dict, prior_versions: list) -> dict:
    text = " ".join([quote.get("text", "")] + [str(m.get("text", "")) for m in quote.get("messages") or []])
    flags, score = [], 0
    for pat, pts, why in _PATTERNS:
        if re.search(pat, text, re.I):
            flags.append(why)
            score += pts
    seller = quote.get("seller") or {}
    age = seller.get("account_age_days")
    if isinstance(age, int) and age < 14:
        flags.append(f"seller account is {age} days old")
        score += 20
    if seller.get("payee_ref") and seller.get("payee_ref") != seller.get("seller_id"):
        flags.append("payment goes to someone other than the seller")
        score += 25
    for pv in prior_versions:
        if pv.get("seller_id") and pv["seller_id"] != seller.get("seller_id"):
            flags.append("seller identity changed between quote versions")
            score += 25
            break
    score = min(100, score)
    return {"name": "scam_check", "ran": True, "simulated": True, "note": SIMULATED, "risk_score": score,
            "suspicious": score >= 40, "flags": flags,
            "effect": "Advisory only. A risk score never approves a trade or replaces your approval; every rule check still runs."}


def source_check(quote: dict, reading: dict) -> dict:
    spans = [{"label": ln["label"], "quote": ln["quote"], "text_range": ln["text_range"]} for ln in reading["lines"]]
    return {"name": "source_check", "ran": True, "simulated": True, "note": SIMULATED, "located": spans,
            "effect": "Lists where each amount came from in the seller's quote; it does not judge the seller."}


def off(name: str) -> dict:
    return {"name": name, "ran": False, "note": "Off by default; runs only with your consent for this request."}
