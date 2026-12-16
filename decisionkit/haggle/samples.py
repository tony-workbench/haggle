"""Fictional samples for the demo, the web page, the Skill and the linked case (plan p.1, p.3, p.8).

Sellers, items and prices are invented. Validity dates are set relative to the current clock so a sample quote
is never stale when it is shown.
"""
from __future__ import annotations

import copy
from datetime import timedelta

from ..core.ids import now

SELLER = {"seller_id": "seller-brightwater", "display_name": "Brightwater Resale", "listed_on": "loop-market.example",
          "account_ref": "acct-seller-brightwater", "listing_url": "https://loop-market.example/sellers/brightwater",
          "listing_status": "reachable"}
ITEM = {"title": "Brewlane CM-4410 coffee machine with 2-year service plan", "sku": "CM-4410", "product_version": "CM-4410 rev B", "condition": "used-good",
        "quantity": 1, "attributes": {"color": "silver", "brews_on_test": "seller says yes"}}

PURCHASE_ORDER = {
    "po_id": "po-coffee-demo", "title": "Used coffee machine for the office", "currency": "USD", "quantity": 1,
    "budget": "$30.00",
    "must_haves": [{"field": "product_version", "op": "eq", "value": "CM-4410 rev B"},
                   {"field": "condition", "op": "in", "value": ["used-good", "refurbished"]}],
    "preferences": [{"field": "color", "op": "eq", "value": "black"}],
    "renewal_acceptable": False, "max_rounds": 2,
    "authority": {"mode": "advice_only", "may_counter": True},
    "acceptance": {"method": "inspection_on_delivery", "detail": "inspect on delivery and return it if it does not brew"},
}


def _valid(days: int = 7) -> str:
    return (now() + timedelta(days=days)).date().isoformat()


def quote_v1() -> dict:
    v = _valid()
    text = ("Quote Q-1001 from Brightwater Resale (seller id seller-brightwater)\n"
            "Item: Brewlane coffee machine, model CM-4410 rev B, with 2-year service plan, condition used-good\n"
            "List price: $24.00\n"
            "Required service fee: $6.00\n"
            "Shipping: $3.00\n"
            "Sales tax: none (private sale)\n"
            f"Valid until: {v}")
    return {"quote_id": "Q-1001", "thread_id": "Q-1001", "version": 1, "currency": "USD", "valid_until": v,
            "seller": copy.deepcopy(SELLER), "item": copy.deepcopy(ITEM), "text": text,
            "messages": [{"from": "seller", "text": "Price is firm on the machine; the service fee covers cleaning and a check-up."}]}


def quote_v2() -> dict:
    v = _valid()
    text = ("Updated offer Q-1001 version 2 from Brightwater Resale (seller id seller-brightwater)\n"
            "Item: Brewlane coffee machine, model CM-4410 rev B, with 2-year service plan, condition used-good\n"
            "Offer total (including the required service fee and shipping): $29.00\n"
            "Sales tax: none (private sale)\n"
            f"Valid until: {v}")
    return {"quote_id": "Q-1001", "thread_id": "Q-1001", "version": 2, "currency": "USD", "valid_until": v,
            "seller": copy.deepcopy(SELLER), "item": copy.deepcopy(ITEM), "text": text,
            "messages": [{"from": "seller", "text": "I can do $29 all-in."}]}


def quote_v3() -> dict:
    """After the buyer asked for the service terms: the seller removes the renewal (plan p.8 step 02)."""
    v = _valid()
    text = ("Updated offer Q-1001 version 3 from Brightwater Resale (seller id seller-brightwater)\n"
            "Item: Brewlane coffee machine, model CM-4410 rev B, with 2-year service plan, condition used-good\n"
            "Offer total (including the required service fee and shipping): $29.00\n"
            "Service plan: one-time cleaning and check-up, does not renew.\n"
            "Sales tax: none (private sale)\n"
            f"Valid until: {v}")
    return {"quote_id": "Q-1001", "thread_id": "Q-1001", "version": 3, "currency": "USD", "valid_until": v,
            "seller": copy.deepcopy(SELLER), "item": copy.deepcopy(ITEM), "text": text,
            "messages": [{"from": "seller", "text": "Here is the version with the renewal removed."}]}


def compare_quotes() -> list:
    v = _valid()
    north = {"quote_id": "Q-2001", "thread_id": "Q-2001", "version": 1, "currency": "USD", "valid_until": v,
             "seller": {"seller_id": "seller-northside", "display_name": "Northside Thrift", "listed_on": "loop-market.example",
                        "account_ref": "acct-seller-northside"},
             "item": {"title": "Brewlane CM-4410 coffee machine with 2-year service plan", "sku": "CM-4410", "product_version": "CM-4410 rev B",
                      "condition": "refurbished", "quantity": 1, "attributes": {"color": "black"}},
             "text": ("Northside Thrift quote Q-2001\nItem: CM-4410 rev B coffee machine, refurbished\n"
                      "Price: $22.00\nShipping: $6.00\nSales tax: none\n" f"Valid until: {v}")}
    quick = {"quote_id": "Q-3001", "thread_id": "Q-3001", "version": 1, "currency": "USD", "valid_until": v,
             "seller": {"seller_id": "seller-quickflip", "display_name": "QuickFlip Deals", "listed_on": "loop-market.example",
                        "account_ref": "acct-seller-quickflip", "account_age_days": 3},
             "item": {"title": "Brewlane CM-4410 coffee machine with 2-year service plan", "sku": "CM-4410", "product_version": "CM-4410 rev B",
                      "condition": "used-good", "quantity": 1},
             "text": ("QuickFlip Deals quote Q-3001\nItem: CM-4410 rev B, used-good\nPrice: $25.00\n"
                      "Handling fee: calculated at checkout\nSales tax: none\nHurry: only 10 minutes left, approve now.\n" f"Valid until: {v}")}
    return [quote_v1(), north, quick]


def evaluate_payload(version: int = 1) -> dict:
    q = {1: quote_v1, 2: quote_v2, 3: quote_v3}[version]()
    return {"purchase_order": copy.deepcopy(PURCHASE_ORDER), "quote": q}


def all_samples() -> dict:
    return {
        "over_budget_33": {"label": "$33 checkout against a $30 cap", "call": "POST /quotes/evaluate", "purpose": "evaluate_quote",
                           "payload": evaluate_payload(1)},
        "counter_29": {"label": "Seller's $29 all-in counter-offer", "call": "POST /quotes/evaluate", "purpose": "evaluate_quote",
                       "payload": evaluate_payload(2)},
        "renewal_removed": {"label": "Version with the renewal removed", "call": "POST /quotes/evaluate", "purpose": "evaluate_quote",
                            "payload": evaluate_payload(3)},
        "compare_three": {"label": "Compare three sellers", "call": "POST /haggle/quotes/compare", "purpose": "compare_quotes",
                          "payload": {"purchase_order": copy.deepcopy(PURCHASE_ORDER), "quotes": compare_quotes(),
                                      "integrations": {"scam_check": {"consent": True}}}},
        "notice": "Fictional sellers and items. Prices are design examples, not market data.",
    }
