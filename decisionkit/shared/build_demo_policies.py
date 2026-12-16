"""Build demo_policies.json: three fictional merchants used by the demos and the linked cases.

Every merchant, page and URL here is made up (the .example domain is reserved for examples).
Each stated value points at an exact character range of the snapshot text; this script finds the
range and refuses a quote that is missing or appears twice. Run: python3 -m decisionkit.shared.build_demo_policies
"""
from __future__ import annotations

import json
from pathlib import Path

from decisionkit.core.ids import digest
from decisionkit.core.policy_schema import FIELD_GROUPS, problems

OUT = Path(__file__).with_name("demo_policies.json")
FETCHED = "2026-12-01T17:00:00Z"

HARBOR_OLD = """Harbor & Pine Home Goods - Returns (fictional demo page)
Effective January 10, 2026.
Most items can be returned within 30 days of delivery. Start your return online or in any store.
Electronics, including headphones and speakers, must be shipped back within 30 days of delivery.
Items marked final sale cannot be returned.
Refunds go back to the original payment method within 10 business days of receiving the return.
Return shipping is free for online orders. A 15% restocking fee applies to opened large appliances.
"""

HARBOR_NEW = """Harbor & Pine Home Goods - Returns (fictional demo page)
Effective November 15, 2026.
Most items can be returned within 30 days of delivery. Start your return request online or in any store.
The return window begins the day after delivery; that day counts as day 1. Days are calendar days in the time zone of the shipping address.
Electronics, including headphones and speakers, must be shipped back within 15 days of delivery.
Items marked final sale, including clearance outerwear, cannot be returned.
We do not offer price adjustments after purchase.
Refunds go back to the original payment method within 10 business days of receiving the return.
Return shipping is free for online orders. A 15% restocking fee applies to opened large appliances.
"""

LOOP_MARKET = """Loop Market - Returns (fictional demo page)
Effective September 1, 2026.
Items sold by Loop Market: return within 30 days of delivery. Request a return in your order page.
Items sold by independent sellers: returns follow the seller's own return terms shown on the order.
Refunds are issued to the original payment method or as Loop credit, at your choice, within 5 business days.
Loop Plus members get free return shipping on items sold by Loop Market.
"""

COBALT = """Cobalt Outfitters - Return Policy (fictional demo page)
Effective October 1, 2026.
Unworn items can be returned within 45 days of purchase, in store or by mail.
Holiday returns: items purchased from November 1 to December 24 can be returned until January 31.
Cobalt Club members get 30 extra days on every return.
Custom-embroidered items cannot be returned.
Within 14 days of purchase we will refund the difference if we lower our own price on the same item. One adjustment per item; bring your receipt.
Refunds go to the original payment method. Mail returns cost $6.95, deducted from the refund; store returns are free.
"""


def _ev(text, url, version, quote):
    first = text.find(quote)
    if first < 0:
        raise SystemExit(f"quote not found: {quote!r}")
    if text.find(quote, first + 1) >= 0:
        raise SystemExit(f"quote appears twice: {quote!r}")
    return {"source": url, "kind": "policy_snapshot", "quote": quote, "version": version,
            "text_range": [first, first + len(quote)], "permitted_use": "fictional_demo",
            "locator": {"url": url}, "fetched_at": FETCHED, "note": "fictional demo merchant"}


def stated(text, url, version, value, *quotes):
    return {"status": "stated", "value": value, "evidence": [_ev(text, url, version, q) for q in quotes]}


def status(code, text=None, url=None, version=None, *quotes):
    out = {"status": code, "value": None, "evidence": []}
    if quotes:
        out["evidence"] = [_ev(text, url, version, q) for q in quotes]
    return out


def record(mid, name, scope, version, eff_from, eff_to, text, url, fields, notes=""):
    rec = {"merchant_id": mid, "merchant_name": name, "region": "US", "channel_scope": scope, "version": version,
           "effective_from": eff_from, "effective_to": eff_to, "effective_from_basis": "page_text",
           "fetched_at": FETCHED, "snapshot_digest": digest(text), "snapshot_text": text, "source_url": url,
           "reviewer": "demo-reviewer", "review_status": "published", "permitted_use": "fictional_demo",
           "time_zone": "America/Los_Angeles", "fields": fields, "notes": notes}
    bad = problems(rec)
    if bad:
        raise SystemExit(f"{mid} {version}: {bad}")
    return rec


def harbor(text, version, eff_from, eff_to, elec_days, new):
    url = "https://harbor-and-pine.example/help/returns"
    f = {
        "return_window": stated(text, url, version, {
            "days": 30, "start_event": "delivery", "first_day_counts": False if new else None,
            "day_type": "calendar" if new else None, "final_action": "request" if new else None},
            "Most items can be returned within 30 days of delivery.",
            *(["The return window begins the day after delivery; that day counts as day 1.",
               "Days are calendar days in the time zone of the shipping address.",
               "Start your return request online or in any store."] if new else [])),
        "category_exceptions": stated(text, url, version, [{
            "category": "electronics", "examples": ["headphones", "speakers"], "days": elec_days,
            "start_event": "delivery", "final_action": "ship", "seller": "first_party", "channel": "any"}],
            f"Electronics, including headphones and speakers, must be shipped back within {elec_days} days of delivery."),
        "holiday_extension": status("not_stated"),
        "membership_extension": status("not_stated"),
        "non_returnable": stated(text, url, version, [{"label": "final sale", "categories": ["clearance outerwear"] if new else [],
                                                        "exceptions": []}],
                                 "Items marked final sale, including clearance outerwear, cannot be returned." if new
                                 else "Items marked final sale cannot be returned."),
        "price_adjustment": (status("explicitly_not_offered", text, url, version, "We do not offer price adjustments after purchase.")
                             if new else status("not_stated")),
        "refund_method": stated(text, url, version, {"methods": ["original_payment"], "processing": {"days": 10, "day_type": "business",
                                                                                                  "from_event": "return_received"}},
                                "Refunds go back to the original payment method within 10 business days of receiving the return."),
        "return_fees": stated(text, url, version, {"mail_shipping": "free_online_orders",
                                                   "restocking": [{"category": "opened large appliances", "percent": 15}]},
                              "Return shipping is free for online orders.", "A 15% restocking fee applies to opened large appliances."),
    }
    return record("harbor-and-pine", "Harbor & Pine Home Goods", ["online", "store"], version, eff_from, eff_to, text, url, f)


def loop_first(text):
    url, v = "https://loop-market.example/help/returns", "2026-09-01"
    f = {
        "return_window": stated(text, url, v, {"days": 30, "start_event": "delivery", "first_day_counts": None, "day_type": None,
                                               "final_action": "request"},
                                "Items sold by Loop Market: return within 30 days of delivery.", "Request a return in your order page."),
        "category_exceptions": status("not_stated"),
        "holiday_extension": status("not_stated"),
        "membership_extension": stated(text, url, v, [{"tier": "Loop Plus", "benefit": "free return shipping", "extra_days": 0,
                                                       "eligibility_from": None, "stacks": None}],
                                       "Loop Plus members get free return shipping on items sold by Loop Market."),
        "non_returnable": status("not_stated"),
        "price_adjustment": status("not_stated"),
        "refund_method": stated(text, url, v, {"methods": ["original_payment", "store_credit"], "processing": {"days": 5, "day_type": "business"}},
                                "Refunds are issued to the original payment method or as Loop credit, at your choice, within 5 business days."),
        "return_fees": stated(text, url, v, {"mail_shipping": "free_for_loop_plus_first_party"},
                              "Loop Plus members get free return shipping on items sold by Loop Market."),
    }
    return record("loop-market", "Loop Market", ["online:first_party"], v, "2026-09-01", None, text, url, f)


def loop_third(text):
    url, v = "https://loop-market.example/help/returns", "2026-09-01"
    f = {g: status("not_stated") for g in FIELD_GROUPS}
    f["return_window"] = {"status": "not_stated", "value": None, "evidence": [
        _ev(text, url, v, "Items sold by independent sellers: returns follow the seller's own return terms shown on the order.")],
        "note": "Window and start event are set by each seller; ask for the order-specific return note."}
    f["refund_method"] = stated(text, url, v, {"methods": ["original_payment", "store_credit"], "processing": {"days": 5, "day_type": "business"}},
                                "Refunds are issued to the original payment method or as Loop credit, at your choice, within 5 business days.")
    return record("loop-market", "Loop Market", ["online:third_party"], v, "2026-09-01", None, text, url, f,
                  notes="Third-party listings: the seller's order-specific terms govern.")


def cobalt(text):
    url, v = "https://cobalt-outfitters.example/returns", "2026-10-01"
    f = {
        "return_window": stated(text, url, v, {"days": 45, "start_event": "purchase", "first_day_counts": None, "day_type": None,
                                               "final_action": "request"},
                                "Unworn items can be returned within 45 days of purchase, in store or by mail."),
        "category_exceptions": status("not_stated"),
        "holiday_extension": stated(text, url, v, {"purchase_from": "11-01", "purchase_to": "12-24", "fixed_deadline": "01-31",
                                                   "combine": "not_stated"},
                                    "Holiday returns: items purchased from November 1 to December 24 can be returned until January 31."),
        "membership_extension": stated(text, url, v, [{"tier": "Cobalt Club", "extra_days": 30, "eligibility_from": None, "stacks": None}],
                                       "Cobalt Club members get 30 extra days on every return."),
        "non_returnable": stated(text, url, v, [{"label": "custom-embroidered", "categories": ["custom"], "exceptions": []}],
                                 "Custom-embroidered items cannot be returned."),
        "price_adjustment": stated(text, url, v, {"window_days": 14, "compared_against": "own_price_same_item", "proof": "receipt",
                                                  "max_claims": 1},
                                   "Within 14 days of purchase we will refund the difference if we lower our own price on the same item.",
                                   "One adjustment per item; bring your receipt."),
        "refund_method": stated(text, url, v, {"methods": ["original_payment"], "processing": None},
                                "Refunds go to the original payment method."),
        "return_fees": stated(text, url, v, {"mail_fee": {"minor": 695, "currency": "USD"}, "store": "free"},
                              "Mail returns cost $6.95, deducted from the refund; store returns are free."),
    }
    return record("cobalt-outfitters", "Cobalt Outfitters", ["online", "store"], v, "2026-10-01", None, text, url, f)


def build() -> list[dict]:
    return [
        harbor(HARBOR_OLD, "2026-01-10", "2026-01-10", "2026-11-14", 30, False),
        harbor(HARBOR_NEW, "2026-11-15", "2026-11-15", None, 15, True),
        loop_first(LOOP_MARKET),
        loop_third(LOOP_MARKET),
        cobalt(COBALT),
    ]


if __name__ == "__main__":
    recs = build()
    OUT.write_text(json.dumps({"notice": "Fictional merchants for demos. Not real store policies.", "records": recs}, indent=1) + "\n")
    print(f"wrote {OUT} with {len(recs)} records")
