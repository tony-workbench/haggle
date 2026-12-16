"""Versioned policy lookup shared by Store Policy Book and Return By (plan p.5, p.6).

Records follow core/policy_schema.py. A lookup picks the version in force on a date (effective_from <= date and
(effective_to is null or date <= effective_to)) for a merchant, region and channel scope. Fetch date never stands in
for effective date.
"""
from __future__ import annotations

import json
from pathlib import Path

DEMO_FILE = Path(__file__).with_name("demo_policies.json")


def load_demo() -> list[dict]:
    return json.loads(DEMO_FILE.read_text())["records"]


def _scope_ok(record_scope: list, channel: str, seller: str) -> bool:
    wanted = {channel, f"{channel}:{seller}"}
    for s in record_scope:
        if s in wanted:
            return True
        if s == channel and seller in ("first_party", "", None):
            return True
    return False


class PolicyIndex:
    def __init__(self, records: list[dict] | None = None):
        self.records = list(records if records is not None else load_demo())

    def add(self, records: list[dict]):
        self.records.extend(records)

    def merchants(self) -> list[str]:
        return sorted({r["merchant_id"] for r in self.records})

    def versions(self, merchant_id: str) -> list[dict]:
        return sorted([r for r in self.records if r["merchant_id"] == merchant_id], key=lambda r: (r["effective_from"], r["version"]))

    def lookup(self, merchant_id: str, on_date: str, region: str = "US", channel: str = "online", seller: str = "first_party") -> dict:
        """Return {"status": "found"|"no_merchant"|"no_version"|"no_scope", "record": ..., "candidates": [...]}."""
        mine = [r for r in self.records if r["merchant_id"] == merchant_id and r.get("region", "US") == region]
        if not mine:
            return {"status": "no_merchant", "record": None, "candidates": []}
        in_force = [r for r in mine if r["effective_from"] <= on_date and (not r.get("effective_to") or on_date <= r["effective_to"])
                    and r.get("review_status", "published") == "published"]
        if not in_force:
            return {"status": "no_version", "record": None, "candidates": [r["version"] for r in mine]}
        scoped = [r for r in in_force if _scope_ok(r.get("channel_scope", []), channel, seller)]
        if not scoped:
            return {"status": "no_scope", "record": None, "candidates": [r["channel_scope"] for r in in_force]}
        scoped.sort(key=lambda r: (len(r.get("channel_scope", [])), r["effective_from"]))
        # most specific scope (e.g. "online:third_party") wins over a general one
        specific = [r for r in scoped if f"{channel}:{seller}" in r.get("channel_scope", [])]
        return {"status": "found", "record": (specific or scoped)[-1], "candidates": [r["version"] for r in scoped]}
