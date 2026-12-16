"""The policy record shared by Store Policy Book and Return By (plan p.5, p.6).

A policy record is one version of one merchant's US return policy for one channel scope.
Each of the eight field groups has a status code; only "stated" carries a value, and every
stated value carries evidence (a short quote at an exact character range of the snapshot).
"""
from __future__ import annotations

FIELD_GROUPS = (
    "return_window",        # 01 days, start event, whether day one counts, final action (request / ship / deliver)
    "category_exceptions",  # 02 category, opened condition, third-party seller, channel, exclusions
    "holiday_extension",    # 03 purchase date range, fixed deadline, how it combines with the default window
    "membership_extension", # 04 tier, when eligibility starts, whether it stacks
    "non_returnable",       # 05 clearance, custom and other stated exclusions and their exceptions
    "price_adjustment",     # 06 window, compared against, proof, number of claims
    "refund_method",        # 07 original payment, store credit, gift card, processing time
    "return_fees",          # 08 required shipping, restocking fee, store versus mail differences
)

STATUS = (
    "stated",                  # the policy states it; value and evidence present
    "not_stated",              # the page was read and says nothing about it
    "explicitly_not_offered",  # the page says the merchant does not offer it
    "inaccessible",            # the page could not be read (blocked, gone, needs sign-in)
    "conflicting",             # two passages disagree; both quotes kept
    "pending_review",          # extracted, not yet reviewed; never used for a firm date
)

DAY_TYPES = ("calendar", "business")
START_EVENTS = ("purchase", "delivery", "pickup", "ship")
FINAL_ACTIONS = ("request", "ship", "deliver")
COMBINE_RULES = ("later_of", "replace", "add", "not_stated")

# Fields that have a counterpart in schema.org MerchantReturnPolicy. Everything else is an extension.
SCHEMA_ORG_MAP = {
    "return_window.days": "merchantReturnDays",
    "return_window.final_action": "ext:return_window.final_action (schema.org has no term for request / ship / deliver)",
    "category_exceptions": "one MerchantReturnPolicy per category (finite window + merchantReturnDays); conditions as ext: fields",
    "holiday_extension": "returnPolicySeasonalOverride, one entry per year the dates apply",
    "non_returnable": "one MerchantReturnPolicy per category with MerchantReturnNotPermitted; label and conditions as ext: fields",
    "refund_method": "refundType (FullRefund, ExchangeRefund, StoreCreditRefund)",
    "return_fees": "returnFees, returnShippingFeesAmount, restockingFee",
    "region": "applicableCountry",
    "channels": "returnMethod (ReturnByMail, ReturnInStore)",
}
EXTENSION_FIELDS = ("return_window.start_event", "return_window.first_day_counts", "return_window.day_type",
                    "membership_extension", "price_adjustment", "evidence", "version", "review_status",
                    "effective_from", "effective_to")


def problems(record: dict) -> list[str]:
    """Validate one policy record. Empty list means valid."""
    out = []
    for key in ("merchant_id", "merchant_name", "region", "channel_scope", "version", "effective_from", "fetched_at",
                "snapshot_digest", "source_url", "reviewer", "review_status", "fields"):
        if key not in record:
            out.append(f"missing {key}")
    fields = record.get("fields", {})
    for g in FIELD_GROUPS:
        f = fields.get(g)
        if f is None:
            out.append(f"{record.get('merchant_id')}: missing field group {g}")
            continue
        st = f.get("status")
        if st not in STATUS:
            out.append(f"{g}: bad status {st}")
        if st == "stated" and (not f.get("evidence") or f.get("value") is None):
            out.append(f"{g}: stated without value or evidence")
        if st in ("not_stated", "explicitly_not_offered", "inaccessible") and f.get("value") not in (None, {}, []):
            out.append(f"{g}: status {st} must not carry a value")
        if st == "conflicting" and len(f.get("evidence", [])) < 2:
            out.append(f"{g}: conflicting needs both quotes")
    if record.get("fetched_at") and record.get("effective_from") and record.get("effective_from_basis") == "fetched_at":
        out.append("effective_from may not be taken from the fetch date")
    return out
