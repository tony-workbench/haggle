""""What do you have?" routing (plan p.2). Picks the product for what the user brought and says what comes next.

Deterministic keyword rules over the pasted text, the file name and the recognized text of a photo.
It suggests; the user can always pick another product.

A store name alone routes to Store Policy Book. Merchant names, aliases, ids and official domains are read (read
only) from Store Policy Book's catalog (decisionkit/policybook/data/catalog.json) and the shared demo policies
(decisionkit/shared/demo_policies.json); nothing is hard-coded here. Either file may be absent (a product shipped on
its own); the rule then simply finds no merchant.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

_PKG = Path(__file__).resolve().parent
MERCHANT_FILES = (_PKG / "policybook" / "data" / "catalog.json", _PKG / "shared" / "demo_policies.json")

ROUTES = {
    "returnby": {"label": "Order or receipt", "product": "Return By",
                 "next": ["Confirm each item, the actual seller and the delivery date", "Turn on the reminder"],
                 "page": "/returnby/"},
    "recallcheck": {"label": "Nameplate or packaging", "product": "Recall Check",
                    "next": ["Check the model and lot", "Retake the photo where a value is missing"], "page": "/recallcheck/"},
    "fineprint": {"label": "Contract or terms", "product": "Fine Print",
                  "next": ["Tap a card to find the original text", "Export the questions to ask before signing"], "page": "/fineprint/"},
    "haggle": {"label": "Purchase need or quote", "product": "Haggle",
               "next": ["Set the budget and the must-haves", "Compare quotes and risks"], "page": "/haggle/"},
    "policybook": {"label": "Merchant name or policy link", "product": "Store Policy Book",
                   "next": ["Pick region, channel and date", "View the evidence"], "page": "/policybook/"},
}

RULES = [
    ("returnby", [r"\border\s*(#|number|no\.?)", r"\bdelivered\b", r"\breceipt\b", r"\bshipped\b", r"\bsubtotal\b", r"\bitems? in your order\b"]),
    ("recallcheck", [r"\bmodel\s*(no\.?|number|#)?\s*[:#]", r"\bserial\b", r"\blot\b", r"\bmfg\b", r"\bmanufactured\b", r"\bvin\b", r"\bupc\b"]),
    ("fineprint", [r"\bagreement\b", r"\bterms (and|&) conditions\b", r"\bsection\s+\d", r"\bhereby\b", r"\bterminat", r"\bauto-?renew", r"\barbitration\b"]),
    ("haggle", [r"\bquote\b", r"\bbudget\b", r"\bbest price\b", r"\boffer\b", r"\bi (want|need) to buy\b", r"\$\s?\d+.*\bfee\b"]),
    ("policybook", [r"https?://\S*(return|refund|polic)", r"\breturn policy\b", r"\brefund policy\b", r"\bprice (adjustment|match)\b"]),
]


def _norm(text: str) -> str:
    t = (text or "").lower().replace("&", " and ")
    t = re.sub(r"[^a-z0-9.]+", " ", t)
    return " " + re.sub(r"\s+", " ", t).strip() + " "


@lru_cache(maxsize=1)
def merchant_names() -> dict:
    """Normalized merchant phrase -> merchant_id, from the Policy Book catalog and the shared demo policies."""
    names: dict = {}

    def add(phrase, mid):
        p = _norm(phrase).strip()
        if len(p) >= 4 and mid:
            names.setdefault(p, mid)

    for f in MERCHANT_FILES:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for t in data.get("targets", []) or []:
            mid = t.get("merchant_id")
            add(t.get("name"), mid)
            add((mid or "").replace("-", " "), mid)
            for a in t.get("aliases") or []:
                add(a.get("name") if isinstance(a, dict) else a, mid)
            dom = t.get("official_domain") or ""
            if dom:
                add(dom, mid)
        for r in data.get("records", []) or []:
            mid = r.get("merchant_id")
            add(r.get("merchant_name"), mid)
            add((mid or "").replace("-", " "), mid)
    return names


def find_merchants(text: str) -> list[str]:
    """Merchant ids whose name, alias, id or official domain appears as whole words in the text."""
    blob = _norm(text)
    found = []
    for phrase, mid in merchant_names().items():
        if (" " + phrase + " ") in blob and mid not in found:
            found.append(mid)
    return found


def classify(text: str = "", filename: str = "", recognized: str = "") -> dict:
    blob = " ".join([text or "", filename or "", recognized or ""]).lower()
    scores = {}
    for product, patterns in RULES:
        hits = [p for p in patterns if re.search(p, blob)]
        if hits:
            scores[product] = hits
    merchants = find_merchants(blob)
    if merchants:
        scores.setdefault("policybook", []).append("merchant:" + merchants[0])
    if not scores:
        return {"product": None, "product_id": None, "confidence": "none", "ask": "Which is it? Pick one of the five options.",
                "options": [_where({**v, "product_id": k}) for k, v in ROUTES.items()]}
    best = max(scores, key=lambda k: (len(scores[k]), -list(ROUTES).index(k)))
    tied = [k for k in scores if len(scores[k]) == len(scores[best]) and k != best]
    out = {**ROUTES[best], "product_id": best, "confidence": "tied" if tied else "rule_match",
           "matched": scores[best], "also_possible": tied,
           "note": "Suggested by keyword rules; pick another product if this is wrong."}
    if merchants:
        out["merchants"] = merchants
        if best == "policybook":
            out["page"] = ROUTES["policybook"]["page"] + "?merchant=" + merchants[0]
    return _where(out)


def _where(route: dict) -> dict:
    """A tool not installed here: point to its own repository instead of a page that does not exist."""
    from decisionkit import PEERS, installed
    pid = route.get("product_id")
    if pid and not installed(pid):
        route = {**route, "page": None, "installed": False, "repository": PEERS[pid]["url"],
                 "how": ("This tool is its own program, in its own repository. Results you link from here reach it as a hand-off file: "
                        "download it on Your purchases and links, open it there and say yes again.")}
    elif pid:
        route = {**route, "installed": True}
    return route
