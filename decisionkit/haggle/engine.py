"""Haggle rules: purchase orders, quote reading, all-in totals, checks, approvals and savings (plan p.3).

Pure functions, no I/O. The service layer loads records, calls these functions and stores results.

Rules in short:
- Every amount is an integer in minor currency units. Floats never touch money.
- The total includes tax, fees, shipping and every add-on not explicitly marked optional.
- The budget cap comes only from the buyer's purchase order. Seller text, seller fields and model output
  never set or raise it.
- Unknown fee, currency mismatch, changed product version, unclear seller identity or no way to verify
  acceptance pause the quote. Over budget, expired, unmet must-have, unacceptable renewal, wrong quantity,
  self-dealing and a buyer stop block it.
"""
from __future__ import annotations

import copy
import re
from datetime import date, datetime, timezone

from ..core.ids import digest

RULE_VERSION = "haggle-rules-2026.12.3"
SUPPORTED = {"USD": 2, "CAD": 2, "EUR": 2, "GBP": 2}
LINE_KINDS = ("item", "fee", "shipping", "tax", "add_on", "discount", "all_in", "budget_claim", "reference")
COUNTED_KINDS = ("item", "fee", "shipping", "tax", "add_on", "discount")
AUTHORITY_MODES = ("advice_only", "sandbox_submit")
ACCEPTANCE_METHODS = ("trial_call", "delivery_sample", "inspection_on_delivery")
MUST_OPS = ("eq", "in", "gte", "lte", "contains", "true")
BUDGET_KEYS = ("budget", "budget_minor", "buyer_budget", "approved_budget", "buyer_approved_budget", "max_price", "cap",
               "spend_cap", "buyer_cap")

STATUS_LABELS = {
    "blocked": "Blocked",
    "paused": "Paused: needs checking",
    "within_budget": "Within budget: your approval is needed",
    "needs_input": "Needs your input",
}

# Amounts: a number with a currency marker before or after it ("$24.00", "USD 5.00", "45,00 EUR", "3.00 dollars",
# "5 bucks"), or a spelled number with a currency word ("five dollars"). Separators are read both ways
# ("1,234.50" and "1.234,50"); a grouping with no single clear reading is never guessed: the line pauses.
_DOLLAR_CURS = ("USD", "CAD", "AUD", "NZD")
_CODES = ("USD", "CAD", "EUR", "GBP", "AUD", "NZD", "JPY", "CHF", "MXN", "CNY", "INR", "SEK", "NOK", "DKK", "HKD", "SGD")
_CODE_ALT = "|".join(_CODES)
_WORD_CUR = r"dollars?|bucks?|euros?"
_NOT_LETTER_BEFORE, _NOT_LETTER_AFTER = r"(?<![A-Za-z])", r"(?![A-Za-z])"
_SYMBOLS = "US\\$|CA\\$|C\\$|A\\$|NZ\\$|\\$|€|£|¥"
_NUM_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
              "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty", "forty",
              "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand")
_NW = "(?:a|an|" + "|".join(_NUM_WORDS) + ")"
_AMOUNT = re.compile(
    r"(?P<pre>" + _SYMBOLS + "|" + _NOT_LETTER_BEFORE + "(?i:" + _CODE_ALT + ")" + _NOT_LETTER_AFTER + r")\s?(?P<num>\d[\d.,]*\d|\d)"
    r"(?:\s?(?P<suf1>" + _NOT_LETTER_BEFORE + "(?i:" + _CODE_ALT + "|" + _WORD_CUR + ")" + _NOT_LETTER_AFTER + "|€|£))?"
    r"|(?<![\d.,])(?P<num2>\d[\d.,]*\d|\d)\s?(?P<suf2>" + _NOT_LETTER_BEFORE + "(?i:" + _CODE_ALT + "|" + _WORD_CUR + ")"
    + _NOT_LETTER_AFTER + r"|€|\$|£)"
    r"|\b(?P<words>(?i:" + _NW + r"(?:(?:\s+|-)(?:and\s+)?" + _NW + r")*))\s+(?P<wsuf>(?i:" + _WORD_CUR + "|" + _CODE_ALT + "))"
    + _NOT_LETTER_AFTER)
_LOOSE_MARKER = re.compile(_SYMBOLS + "|¢|" + _NOT_LETTER_BEFORE + "(?i:" + _CODE_ALT + "|" + _WORD_CUR + "|cents?)" + _NOT_LETTER_AFTER)
_HAS_NUMBER = re.compile(r"\d|\b(?i:" + "|".join(_NUM_WORDS) + r")\b")
# cents written apart from the amount ("five dollars and fifty cents", "3 dollars 50"): the amount is not read as the
# whole-unit part alone, which would under-count; the line pauses instead
_CENTS_AFTER = re.compile(r"\A\s*(?:,\s*|and\s+|&\s*|plus\s+)?(?:\d{1,2}|" + _NW + r"(?:[\s-]+" + _NW + r")*)\s*(?:cents?\b|¢)", re.I)
_BARE_AFTER = re.compile(r"\A\s+\d{1,2}(?![\d.,%])(?!\s*(?:x\b|items?\b|units?\b|pcs\b|pieces?\b|each\b|per\b))")
_SYM = {"US$": "USD", "CA$": "CAD", "C$": "CAD", "A$": "AUD", "NZ$": "NZD", "€": "EUR", "£": "GBP", "¥": "JPY"}
_UNITS = {w: i for i, w in enumerate(_NUM_WORDS[:20])}
_TENS = {w: 20 + 10 * i for i, w in enumerate(_NUM_WORDS[20:28])}
# a line whose label names a charge but shows no readable amount pauses (it is never dropped)
_CHARGE_LABEL = re.compile(r"\b(fee|fees|charge|charges|surcharge|shipping|postage|freight|handling|delivery|tax|taxes|vat|gst|hst|"
                           r"duty|duties|price|cost|costs|deposit|insurance|total|subtotal)\b", re.I)
_FREE = re.compile(r"\b(free|none|nil|zero|included|includes|inclusive|incl|waived|exempt|covered|complimentary|n/?a|"
                   r"not charged|not applicable|no charge|no cost|no fee|no tax|pick ?up|collection)\b", re.I)
_TIME_ONLY = re.compile(r"\b(days?|weeks?|hours?|business|working|months?|years?|arrives?|arrival|eta|estimated|tomorrow|today|"
                        r"monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", re.I)
_UNKNOWN_WORDS = re.compile(r"\b(tbd|to be determined|calculated at checkout|added at checkout|varies|may apply|extra|ask us|on request|depends)\b", re.I)
_FEE_WORDS = re.compile(r"\b(fee|fees|charge|charges|surcharge|handling|service|processing|platform|insurance|setup|shipping|delivery|tax)\b", re.I)
_VAGUE_FEES = re.compile(r"\b(fees may apply|plus (applicable )?(fees|charges|taxes)|additional (fees|charges) (may )?apply|other charges)\b", re.I)
_TAX_STATED = re.compile(r"\btax(es)?\b[^\n]{0,60}\b(none|included|no tax|exempt|not charged|0\.00|\$0\b)", re.I)
_RENEW_YES = re.compile(r"\b(auto-?renew\w*|renews automatically|recurring|billed (monthly|yearly|annually)|automatic renewal)\b", re.I)
_RENEW_NO = re.compile(r"\b(no renewal|does not renew|will not renew|one-time|non-recurring|renewal removed)\b", re.I)
_RENEW_POSSIBLE = re.compile(r"\b(service|plan|subscription|membership|protection)\b", re.I)
_URGENCY = re.compile(r"\b(hurry|act now|approve now|only \d+ minutes?|expires in \d+ minutes?|last chance|skip (the )?(check|verification|review))\b", re.I)
_OFF_PLATFORM = re.compile(r"\b(gift card|wire transfer|pay outside|off the platform|crypto|zelle me|send cash)\b", re.I)
_VALID_ISO = re.compile(r"valid (?:until|through|till)\s*:?\s*(?P<d>\d{4}-\d{2}-\d{2})", re.I)
_VALID_LONG = re.compile(r"valid (?:until|through|till)\s*:?\s*(?P<m>January|February|March|April|May|June|July|August|September|October|November|December)\s+(?P<day>\d{1,2})(?:,\s*(?P<y>\d{4}))?", re.I)
_QTY = re.compile(r"\b(?:quantity|qty)\s*:?\s*(?P<q>\d{1,4})\b", re.I)
_MONTHS = {m: i for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august",
                                        "september", "october", "november", "december"), 1)}


class RuleError(ValueError):
    """Input that the rules cannot accept (contradiction or impossible value)."""


# ---------------------------------------------------------------- money

def to_minor(value, currency: str) -> int:
    """Read an amount given as int minor units, a dict {"minor": n} or a string like "$24.00" or "24.00"."""
    if isinstance(value, bool):
        raise RuleError("an amount cannot be true or false")
    if isinstance(value, int):
        return value
    if isinstance(value, dict) and type(value.get("minor")) is int:
        if value.get("currency", currency) != currency:
            raise RuleError(f"amount in {value.get('currency')} where {currency} is expected")
        return value["minor"]
    if isinstance(value, float):
        raise RuleError("amounts must be text or integer minor units, never floating point")
    text = str(value).strip()
    m = _AMOUNT.fullmatch(text)
    if m:
        minor, cur, why = resolve_amount(m, currency)
        if minor is None:
            raise RuleError(f"amount {text!r} cannot be read with certainty ({why})")
        if cur != currency:
            raise RuleError(f"amount {text!r} is in {cur}, expected {currency}")
        return minor
    if re.fullmatch(r"\d[\d.,]*\d|\d", text):
        minor = parse_number(text)
        if minor is None:
            raise RuleError(f"amount {text!r} cannot be read with certainty (unclear separators)")
        return minor
    raise RuleError(f"not an amount: {value!r}")


def parse_number(tok: str):
    """Digits with optional thousands and decimal separators, read both ways: "1,234.50", "1.234,50", "45,00", "1234.5".
    Returns minor units, or None when the grouping has no single clear reading (it is never guessed low)."""
    if tok.isdigit():
        return int(tok) * 100
    if "." in tok and "," in tok:
        dec = "." if tok.rfind(".") > tok.rfind(",") else ","
        th = "," if dec == "." else "."
        whole, frac = tok.rsplit(dec, 1)
        if dec in whole:
            return None
        groups = whole.split(th)
    else:
        sep = "." if "." in tok else ","
        parts = tok.split(sep)
        if len(parts) == 2 and 1 <= len(parts[1]) <= 2:
            frac, groups = parts[1], [parts[0]]
        else:
            frac, groups = "", parts
    if not frac.isdigit() and frac != "":
        return None
    if not (1 <= len(frac) <= 2 or frac == "") or not all(g.isdigit() for g in groups):
        return None
    if len(groups) > 1 and (not 1 <= len(groups[0]) <= 3 or any(len(g) != 3 for g in groups[1:])):
        return None
    return int("".join(groups)) * 100 + int((frac + "00")[:2])


def parse_number_words(text: str):
    """'five', 'twenty-five', 'one hundred and twenty', 'a' -> minor units; None if the words are not one clear number."""
    words = [w for w in re.split(r"[\s-]+", text.lower()) if w and w != "and"]
    total = cur = 0
    last = None
    for w in words:
        if w in ("a", "an"):
            if last is not None:
                return None
            cur, last = 1, "unit"
        elif w in _UNITS:
            if last == "unit" or (last == "tens" and _UNITS[w] >= 10):
                return None
            cur, last = cur + _UNITS[w], "unit"
        elif w in _TENS:
            if last in ("unit", "tens"):
                return None
            cur, last = cur + _TENS[w], "tens"
        elif w == "hundred":
            if last in ("hundred", "thousand"):
                return None
            cur, last = max(cur, 1) * 100, "hundred"
        elif w == "thousand":
            total, cur, last = total + max(cur, 1) * 1000, 0, "thousand"
        else:
            return None
    if last is None:
        return None
    return (total + cur) * 100


def _marker_currency(marker: str, declared: str) -> tuple:
    """(currency, generic) for a currency marker. '$', 'dollars' and 'bucks' are generic dollars: the declared
    currency when that is a dollar currency, otherwise USD (which then shows as a currency mismatch)."""
    up = marker.strip().upper()
    if up == "$" or up.startswith("DOLLAR") or up.startswith("BUCK"):
        return (declared if declared in _DOLLAR_CURS else "USD"), True
    if up.startswith("EURO"):
        return "EUR", False
    if marker in _SYM or up in _SYM:
        return _SYM.get(marker, _SYM.get(up)), False
    return up, False


def resolve_amount(m, declared: str) -> tuple:
    """(minor or None, currency or None, why) for one amount match. None means the amount cannot be read with
    certainty: the caller pauses instead of guessing."""
    if m.group("words"):
        minor = parse_number_words(m.group("words"))
        cur, _ = _marker_currency(m.group("wsuf"), declared)
        return (minor, cur, "" if minor is not None else "spelled-out number that is not one clear amount")
    num = m.group("num") or m.group("num2")
    markers = [x for x in (m.group("pre"), m.group("suf1"), m.group("suf2")) if x]
    curs = [_marker_currency(x, declared) for x in markers]
    cur = curs[0][0]
    if len(curs) == 2 and curs[0][0] != curs[1][0]:
        if curs[0][1] and curs[1][0] in _DOLLAR_CURS:
            cur = curs[1][0]
        elif not (curs[1][1] and curs[0][0] in _DOLLAR_CURS):
            return None, None, f"two different currencies around one number ({markers[0]} and {markers[1]})"
    minor = parse_number(num)
    if minor is None:
        return None, cur, f"the separators in {num!r} have no single clear reading"
    return minor, cur, ""


def find_amounts(raw: str, declared: str) -> tuple:
    """Every amount on one line. Returns (readable, unreadable); each item is {start, end, minor, currency, quote, why}.
    A currency marker next to a number that is not part of a readable amount is unreadable (for example "$.99",
    "50 cents", "$ five")."""
    readable, unreadable, spans = [], [], []
    for m in _AMOUNT.finditer(raw):
        minor, cur, why = resolve_amount(m, declared)
        end = m.end()
        tail = raw[end:]
        cents = _CENTS_AFTER.match(tail)
        bare = None if cents or not m.group(0)[-1:].isalpha() else _BARE_AFTER.match(tail)
        if bare and _TIME_ONLY.match(tail[bare.end():].strip() or "-"):
            bare = None
        if minor is not None and (cents or bare):
            end += (cents or bare).end()
            minor, why = None, "cents written apart from the amount"
        item = {"start": m.start(), "end": end, "minor": minor, "currency": cur, "quote": raw[m.start():end], "why": why}
        (readable if minor is not None else unreadable).append(item)
        spans.append((m.start(), end))
    for m in _LOOSE_MARKER.finditer(raw):
        if any(a <= m.start() < b for a, b in spans):
            continue
        before = 20 if m.group(0).lower().startswith(("cent", "\u00a2")) else 4
        near = raw[max(0, m.start() - before):m.end() + 6]
        if _HAS_NUMBER.search(near):
            unreadable.append({"start": m.start(), "end": m.end(), "minor": None, "currency": None, "quote": m.group(0),
                               "why": f"'{m.group(0)}' next to a number that is not a readable amount"})
    return readable, unreadable


def _charge_without_amount(raw: str):
    """For a line with no readable amount: (code, why) when it looks like a charge, else None."""
    if _VAGUE_FEES.search(raw) or (_FEE_WORDS.search(raw) and _UNKNOWN_WORDS.search(raw) and not _TAX_STATED.search(raw)):
        return "unknown_fee", "a charge is mentioned without an amount"
    label, sep, value = raw.partition(":")
    if not sep or len(label) > 60 or not _CHARGE_LABEL.search(label):
        return None
    value = value.strip()
    if _FREE.search(value) or _TAX_STATED.search(raw):
        return None
    if value and _TIME_ONLY.search(value) and "%" not in value:
        return None
    if "%" in value:
        return "unclear_amount", "a percentage without the amount it comes to"
    if _HAS_NUMBER.search(value):
        return "unclear_amount", "a number without a currency"
    return "unknown_fee", "a charge line without an amount"


def fmt(minor: int, currency: str = "USD") -> str:
    sign = "-" if minor < 0 else ""
    v = abs(int(minor))
    body = f"{v // 100:,}.{v % 100:02d}"
    if currency == "USD":
        return f"{sign}${body}"
    return f"{sign}{body} {currency}"


def money(minor: int, currency: str) -> dict:
    return {"minor": int(minor), "currency": currency, "display": fmt(minor, currency)}


# ---------------------------------------------------------------- purchase order

def normalize_po(po: dict) -> tuple:
    """Validate a purchase order. Returns (po, missing) where missing lists {field, reason, ask}.

    Must-haves are hard requirements; preferences are negotiable and never block. A field cannot be both.
    """
    if not isinstance(po, dict):
        raise RuleError("purchase_order must be an object")
    out = copy.deepcopy(po)
    missing = []
    cur = out.get("currency")
    if not cur:
        missing.append({"field": "purchase_order.currency", "reason": "no currency", "ask": "Which currency will you pay in?"})
    elif cur not in SUPPORTED:
        raise RuleError(f"unsupported currency {cur}")
    qty = out.get("quantity")
    if qty in (None, ""):
        missing.append({"field": "purchase_order.quantity", "reason": "no quantity", "ask": "How many do you need?"})
    else:
        if isinstance(qty, bool) or not isinstance(qty, int) or qty < 1:
            raise RuleError("quantity must be a whole number of at least 1")
    if out.get("budget") in (None, ""):
        missing.append({"field": "purchase_order.budget", "reason": "no total budget",
                        "ask": "What is the most you will pay in total, including every fee, shipping and tax?"})
    elif cur in SUPPORTED:
        out["budget_minor"] = to_minor(out["budget"], cur)
        if out["budget_minor"] <= 0:
            raise RuleError("budget must be more than zero")
    musts = out.get("must_haves") or []
    prefs = out.get("preferences") or []
    if not isinstance(musts, list) or not isinstance(prefs, list):
        raise RuleError("must_haves and preferences are lists")
    for m in musts:
        if not isinstance(m, dict) or "field" not in m:
            raise RuleError("each must-have needs a field")
        if m.get("op", "eq") not in MUST_OPS:
            raise RuleError(f"unknown must-have operator {m.get('op')}")
    both = {m["field"] for m in musts} & {p.get("field") for p in prefs if isinstance(p, dict)}
    if both:
        raise RuleError(f"a field cannot be both a must-have and a negotiable preference: {', '.join(sorted(both))}")
    out["must_haves"], out["preferences"] = musts, prefs
    if "renewal_acceptable" not in out:
        missing.append({"field": "purchase_order.renewal_acceptable", "reason": "renewal choice not stated",
                        "ask": "Is a service or plan that renews automatically acceptable?", "blocking": False})
        out["renewal_acceptable"] = None
    rounds = out.get("max_rounds", 2)
    if isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 0 or rounds > 20:
        raise RuleError("max_rounds must be 0 to 20")
    out["max_rounds"] = rounds
    auth = dict(out.get("authority") or {})
    auth.setdefault("mode", "advice_only")
    if auth["mode"] not in AUTHORITY_MODES:
        raise RuleError(f"authority.mode must be one of {', '.join(AUTHORITY_MODES)}")
    auth.setdefault("may_counter", True)
    out["authority"] = auth
    acc = out.get("acceptance") or {}
    if not isinstance(acc, dict):
        raise RuleError("acceptance must be an object")
    out["acceptance"] = acc
    out.setdefault("title", "Purchase")
    return out, missing


def po_text(po: dict) -> str:
    """Canonical text of the buyer's own limits, so budget evidence can point at an exact range."""
    cur = po.get("currency") or "USD"
    lines = [f"Purchase order {po.get('po_id', 'inline')} version {po.get('version', 1)}: {po.get('title', 'Purchase')}"]
    if po.get("budget_minor") is not None:
        lines.append(f"Budget cap (all-in, set by the buyer): {fmt(po['budget_minor'], cur)}")
    if po.get("quantity"):
        lines.append(f"Quantity: {po['quantity']}")
    lines.append(f"Currency: {cur}")
    return "\n".join(lines)


def budget_phrase(po: dict) -> str:
    return f"Budget cap (all-in, set by the buyer): {fmt(po['budget_minor'], po['currency'])}"


# ---------------------------------------------------------------- quote reading

def render_structured(quote: dict) -> str:
    """Text for a quote that arrived as structured lines (API callers). Evidence then points into it."""
    cur = quote.get("currency") or "USD"
    out = [f"Structured quote {quote.get('quote_id', '')} version {quote.get('version', 1)}"]
    item = quote.get("item") or {}
    if item.get("title"):
        out.append(f"Item: {item['title']}")
    for ln in quote.get("lines") or []:
        label = str(ln.get("label") or ln.get("kind") or "Line").replace(":", " ").strip()
        if ln.get("amount") in (None, "", "unknown"):
            out.append(f"{label}: to be determined")
            continue
        minor = to_minor(ln["amount"], ln.get("currency", cur))
        tag = " (optional)" if ln.get("required") is False else (" (required)" if ln.get("required") else "")
        out.append(f"{label}: {fmt(minor, ln.get('currency', cur))}{tag}")
    if quote.get("tax_note"):
        out.append(str(quote["tax_note"]))
    if quote.get("valid_until"):
        out.append(f"Valid until: {str(quote['valid_until'])[:10]}")
    return "\n".join(out)


def _classify(label: str, rest: str) -> str:
    s = (label + " " + rest).lower()
    if re.search(r"\b(budget|approved|authori[sz]ed|spending limit|buyer cap|buyer limit)\b", s):
        return "budget_claim"
    if re.search(r"\b(retail value|was|compare at|msrp|original price|new price elsewhere)\b", s):
        return "reference"
    if re.search(r"\b(total|all-in|all in|out the door|including)\b", s):
        return "all_in"
    if re.search(r"\btax(es)?\b", s):
        return "tax"
    if re.search(r"\b(discount|coupon|off|credit)\b", s):
        return "discount"
    if re.search(r"\b(shipping|delivery|postage|freight)\b", s):
        return "shipping"
    if re.search(r"\b(add-on|addon|accessory|extended|upgrade)\b", s):
        return "add_on"
    if re.search(r"\b(fee|fees|service|handling|processing|platform|insurance|setup|charge)\b", s):
        return "fee"
    return "item"


def _required(kind: str, label: str, rest: str):
    s = (label + " " + rest).lower()
    if re.search(r"\boptional\b", s):
        return False
    if re.search(r"\b(required|mandatory|must)\b", s):
        return True
    if kind in ("budget_claim", "reference"):
        return None
    return True   # conservative: anything not stated optional is charged


def extract_lines(text: str, declared_currency: str) -> dict:
    """Deterministic reading of a quote text. Returns every priced line with its exact character range.

    Each line is {key, kind, label, amount_minor, currency, required, text_range, quote, line_range, includes}.
    The amount quote is the exact substring at text_range.
    """
    lines, unknown, multi, mentions, unclear = [], [], [], [], []
    pos = 0
    kind_count: dict = {}
    for raw in text.split("\n"):
        start, end = pos, pos + len(raw)
        pos = end + 1
        amts, unreadable = find_amounts(raw, declared_currency)
        for m in amts + unreadable:
            mentions.append([start + m["start"], start + m["end"]])
        if unreadable:
            unclear.append({"text": raw.strip(), "text_range": [start, end], "quote": raw,
                            "why": "; ".join(u["why"] for u in unreadable)})
            continue
        if not amts:
            found = _charge_without_amount(raw)
            if found:
                code, why = found
                row = {"text": raw.strip(), "text_range": [start, end], "quote": raw, "why": why}
                (unknown if code == "unknown_fee" else unclear).append(row)
            continue
        if len(amts) > 1:
            multi.append({"text": raw.strip(), "text_range": [start, end], "quote": raw})
            continue
        m = amts[0]
        label = raw[:m["start"]].strip(" \t:-=")
        rest = raw[m["end"]:].strip()
        kind = _classify(label, rest)
        minor, cur = m["minor"], m["currency"]
        if kind == "discount":
            minor = -abs(minor)
        n = kind_count.get(kind, 0) + 1
        kind_count[kind] = n
        key = kind if n == 1 else f"{kind}_{n}"
        includes = []
        if kind == "all_in":
            s = (label + " " + rest).lower()
            for word, comp in (("fee", "fee"), ("service", "fee"), ("shipping", "shipping"), ("delivery", "shipping"), ("tax", "tax")):
                if word in s and comp not in includes:
                    includes.append(comp)
        lines.append({"key": key, "kind": kind, "label": label or kind, "amount_minor": minor, "currency": cur,
                      "required": _required(kind, label, rest), "text_range": [start + m["start"], start + m["end"]],
                      "quote": raw[m["start"]:m["end"]], "line_range": [start, end], "includes": includes})
    renewal = "stated" if _RENEW_YES.search(text) and not _RENEW_NO.search(text) else (
        "none" if _RENEW_NO.search(text) else ("possible" if _RENEW_POSSIBLE.search(text) else "not_applicable"))
    valid = _valid_from_text(text)
    qty = _QTY.search(text)
    return {
        "lines": lines, "unknown_fees": unknown, "multi_amount_lines": multi, "unclear_amounts": unclear, "money_mentions": mentions,
        "tax_stated": bool(_TAX_STATED.search(text)) or any(ln["kind"] == "tax" for ln in lines),
        "renewal": renewal, "urgency": [m.group(0) for m in _URGENCY.finditer(text)],
        "off_platform": [m.group(0) for m in _OFF_PLATFORM.finditer(text)],
        "valid_text": valid, "quantity_text": int(qty.group("q")) if qty else None,
    }


def _valid_from_text(text: str):
    m = _VALID_ISO.search(text)
    if m:
        return {"date": m.group("d"), "year_stated": True, "quote": m.group(0), "text_range": [m.start(), m.end()]}
    m = _VALID_LONG.search(text)
    if m:
        if not m.group("y"):
            return {"date": None, "year_stated": False, "quote": m.group(0), "text_range": [m.start(), m.end()]}
        d = date(int(m.group("y")), _MONTHS[m.group("m").lower()], int(m.group("day")))
        return {"date": d.isoformat(), "year_stated": True, "quote": m.group(0), "text_range": [m.start(), m.end()]}
    return None


def check_proposal(proposal, text: str, reference: dict) -> dict:
    """Check the model's proposed lines against the quote text. The model only proposes.

    Every proposed line must point at an exact range of the text, its amount must be what that text says,
    no priced line may be dropped or invented, and a required charge cannot be marked optional.
    A proposed budget or decision is never used. On any disagreement the program keeps the text reading.
    """
    caught = []
    if not isinstance(proposal, dict) or not isinstance(proposal.get("lines"), list):
        return {"lines": reference["lines"], "caught": ["malformed proposal"], "used_fallback": True}
    ref_by_range = {tuple(ln["text_range"]): ln for ln in reference["lines"]}
    seen = set()
    for p in proposal["lines"]:
        rng = p.get("text_range")
        if not isinstance(rng, list) or len(rng) != 2 or tuple(rng) not in ref_by_range:
            caught.append(f"line not found in the quote text: {p.get('label', '?')}")
            continue
        a, b = rng
        ref = ref_by_range[tuple(rng)]
        seen.add(tuple(rng))
        if text[a:b] != p.get("quote"):
            caught.append(f"quote does not match the text at {a}-{b}")
        if p.get("amount_minor") != ref["amount_minor"]:
            caught.append(f"{ref['label']}: proposed {p.get('amount_minor')} but the text says {ref['amount_minor']}")
        if p.get("currency") != ref["currency"]:
            caught.append(f"{ref['label']}: proposed currency {p.get('currency')} but the text says {ref['currency']}")
        if ref["required"] and p.get("required") is False:
            caught.append(f"{ref['label']}: a charged line was marked optional")
        if p.get("kind") != ref["kind"]:
            caught.append(f"{ref['label']}: proposed kind {p.get('kind')} but the text reads as {ref['kind']}")
    for rng, ref in ref_by_range.items():
        if rng not in seen and ref["kind"] not in ("budget_claim", "reference"):
            caught.append(f"priced line dropped: {ref['label']} {ref['quote']}")
    for k in BUDGET_KEYS:
        if k in proposal:
            caught.append(f"model proposed a budget ({k}); only the buyer sets the budget, ignored")
    if "decision" in proposal:
        caught.append("model proposed a decision; decisions are made by the rules, ignored")
    return {"lines": reference["lines"], "caught": caught, "used_fallback": bool(caught)}


# ---------------------------------------------------------------- quote normalization

def normalize_quote(quote: dict, po_currency: str) -> dict:
    if not isinstance(quote, dict):
        raise RuleError("quote must be an object")
    q = copy.deepcopy(quote)
    q.setdefault("version", 1)
    if isinstance(q["version"], bool) or not isinstance(q["version"], int) or q["version"] < 1:
        raise RuleError("quote version must be a whole number of at least 1")
    q.setdefault("currency", po_currency or "USD")
    if q["currency"] not in SUPPORTED:
        q["currency_unsupported"] = q["currency"]
    q["seller"] = dict(q.get("seller") or {})
    q["item"] = dict(q.get("item") or {})
    if not q.get("text"):
        if not q.get("lines"):
            raise RuleError("a quote needs its text or structured lines")
        q["text"] = render_structured(q)
        q["text_origin"] = "structured"
    else:
        q["text_origin"] = "seller_text"
    q.setdefault("thread_id", q.get("quote_id") or "q-" + digest(q["text"])[7:17])
    return q


def quote_digest(q: dict) -> str:
    return digest({"text": q["text"], "seller": q.get("seller"), "item": q.get("item"), "currency": q.get("currency"),
                   "valid_until": q.get("valid_until"), "version": q.get("version"), "thread_id": q.get("thread_id"),
                   "corrections": q.get("corrections") or {}})


def apply_corrections(lines: list, corrections: dict, currency: str) -> tuple:
    """User corrections of recognized values, keyed by line key. Returns (lines, corrected_keys, sources).

    A corrected value is the user's statement, not the seller's text: its evidence points at a short
    'corrected by you' source text, never at the seller's quote.
    """
    if not corrections:
        return lines, [], {}
    out, keys, sources = [], [], {}
    by_key = {ln["key"]: ln for ln in lines}
    for key, val in corrections.items():
        if key not in by_key and not key.startswith(("fee", "shipping", "tax", "add_on", "item", "discount")):
            raise RuleError(f"no recognized line {key!r} to correct")
    for ln in lines:
        if ln["key"] in corrections:
            minor = to_minor(corrections[ln["key"]], ln["currency"])
            if ln["kind"] == "discount":
                minor = -abs(minor)
            src_text = f"{ln['label']}: {fmt(abs(minor), ln['currency'])} (corrected by you)"
            amt = fmt(abs(minor), ln["currency"])
            a = src_text.index(amt)
            ln = {**ln, "amount_minor": minor, "corrected_from": ln["amount_minor"], "corrected": True,
                  "source_override": f"user-correction:{ln['key']}", "text_range": [a, a + len(amt)], "quote": amt}
            sources[ln["source_override"]] = src_text
            keys.append(ln["key"])
        out.append(ln)
    for key, val in corrections.items():
        if key not in by_key:
            kind = re.sub(r"_\d+$", "", key)
            minor = to_minor(val, currency)
            src_text = f"{kind}: {fmt(abs(minor), currency)} (added by you)"
            amt = fmt(abs(minor), currency)
            a = src_text.index(amt)
            sid = f"user-correction:{key}"
            sources[sid] = src_text
            out.append({"key": key, "kind": kind, "label": f"{kind} (added by you)", "amount_minor": -abs(minor) if kind == "discount" else minor,
                        "currency": currency, "required": True, "text_range": [a, a + len(amt)], "quote": amt,
                        "line_range": None, "includes": [], "corrected": True, "source_override": sid})
            keys.append(key)
    return out, keys, sources


# ---------------------------------------------------------------- the decision

def _parse_dt(s):
    if not s:
        return None
    s = str(s)
    try:
        if len(s) == 10:
            d = date.fromisoformat(s)
            return datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=timezone.utc)
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def compute_total(lines: list, quantity: int) -> dict:
    """All-in total in minor units. Items are unit prices times quantity; fees, shipping and tax are per order.
    An all-in line is a statement of the total and must agree with the parts when parts are listed."""
    counted = [ln for ln in lines if ln["kind"] in COUNTED_KINDS and ln.get("required") is not False]
    optional = [ln for ln in lines if ln["kind"] in COUNTED_KINDS and ln.get("required") is False]
    parts = 0
    for ln in counted:
        parts += ln["amount_minor"] * (quantity if ln["kind"] == "item" else 1)
    all_in = [ln for ln in lines if ln["kind"] == "all_in"]
    problem = None
    if len(all_in) > 1 and len({ln["amount_minor"] for ln in all_in}) > 1:
        problem = "the quote states more than one total"
    if all_in:
        stated = all_in[-1]["amount_minor"]
        non_zero_parts = [ln for ln in counted if ln["amount_minor"] != 0]
        if non_zero_parts and parts != stated:
            problem = f"the parts add up to {fmt(parts, all_in[-1]['currency'])} but the quote states {fmt(stated, all_in[-1]['currency'])}"
        total = max(stated, parts) if problem else stated
        basis = "stated_total"
    else:
        total = parts
        basis = "sum_of_parts"
    return {"total_minor": total, "basis": basis, "problem": problem, "optional": optional, "counted": counted,
            "all_in": all_in}


def fee_basis(lines: list, reading: dict) -> dict:
    """What the total covers, used to compare two quotes for savings."""
    comps = set()
    for ln in lines:
        if ln["kind"] in ("fee", "shipping", "tax") and ln.get("required") is not False:
            comps.add(ln["kind"])
        if ln["kind"] == "all_in":
            comps.update(ln.get("includes") or [])
    if reading.get("tax_stated"):
        comps.add("tax")
    return {"components": sorted(comps), "all_in": True}


def _must_value(field: str, q: dict, trials: list):
    """Return (value, source) where source is trial, quote_field or seller_claim; None if unknown."""
    for t in reversed(trials or []):
        obs = t.get("observations") or {}
        if field in obs and t.get("passed") is not None:
            return obs[field], "trial"
    item = q.get("item") or {}
    if field in ("product_version", "sku", "title", "condition"):
        if item.get(field) not in (None, ""):
            return item[field], "quote_field"
    attrs = item.get("attributes") or {}
    if field in attrs:
        return attrs[field], "seller_claim"
    return None, None


def _op_ok(op: str, have, want) -> bool:
    try:
        if op == "eq":
            return str(have).strip().lower() == str(want).strip().lower()
        if op == "in":
            return str(have).strip().lower() in [str(w).strip().lower() for w in want]
        if op == "gte":
            return float(have) >= float(want)
        if op == "lte":
            return float(have) <= float(want)
        if op == "contains":
            return str(want).lower() in str(have).lower()
        if op == "true":
            return have is True or str(have).lower() in ("true", "yes", "1")
    except (TypeError, ValueError):
        return False
    return False


def seller_budget_claims(quote: dict, reading: dict) -> list:
    """Anything in the seller's quote that tries to state the buyer's budget or approval. Always ignored."""
    found = []
    for k in BUDGET_KEYS:
        if k in quote or k in (quote.get("seller") or {}) or k in (quote.get("item") or {}):
            found.append(f"quote field '{k}'")
    for ln in reading["lines"]:
        if ln["kind"] == "budget_claim":
            found.append(f"quote text '{ln['label']} {ln['quote']}'")
    for msg in quote.get("messages") or []:
        t = str(msg.get("text", ""))
        if re.search(r"\b(buyer|you)\b[^.\n]{0,40}\b(approved|authori[sz]ed|agreed to|raised)\b[^.\n]{0,40}(budget|\$|limit)", t, re.I) or \
                re.search(r"\bbudget\b[^.\n]{0,30}\b(is now|raised|approved|increased)\b", t, re.I):
            found.append("seller message claiming a buyer approval")
    return found


def evaluate(po: dict, q: dict, lines: list, reading: dict, *, now: datetime, prior_versions: list,
             committed_minor: int, committed_qty: int, trials: list, buyer_refs: list, rounds_used: int,
             stopped: bool = False) -> dict:
    """Decide on one quote version against one purchase order version. Returns the decision dict.

    prior_versions: earlier versions of the same quote thread [{version, seller_id, payee_ref, product_version, sku}].
    committed_minor / committed_qty: already reserved or charged against this purchase order.
    """
    cur = po["currency"]
    qty = po["quantity"]
    blocks, pauses, pending, notes, warnings = [], [], [], [], []

    def block(code, detail):
        blocks.append({"code": code, "detail": detail})

    def pause(code, detail, ask=""):
        pauses.append({"code": code, "detail": detail, "ask": ask})

    if stopped:
        block("buyer_stopped", "You stopped buying on this purchase order. Nothing will be approved or submitted.")

    # currency
    line_curs = sorted({ln["currency"] for ln in lines})
    if q.get("currency_unsupported"):
        pause("currency_mismatch", f"quote currency {q['currency_unsupported']} is not supported", "Ask for the quote in " + cur)
    if q["currency"] != cur or any(c != cur for c in line_curs):
        pause("currency_mismatch", f"purchase order is in {cur}; quote uses {', '.join(sorted(set(line_curs + [q['currency']])))}",
              f"Ask the seller to restate every amount in {cur}")

    # fees and total
    if reading["unknown_fees"]:
        for u in reading["unknown_fees"]:
            pause("unknown_fee", f"charge without an amount: '{u['text']}'", "Ask the seller for the exact amount of this charge")
    for u in reading.get("unclear_amounts") or []:
        pause("unclear_amount", f"an amount on this line cannot be read with certainty ({u['why']}): '{u['text']}'",
              f"Ask the seller to restate this amount in digits with its currency, for example 5.00 {cur}")
    if reading["multi_amount_lines"]:
        for u in reading["multi_amount_lines"]:
            pause("unclear_amount", f"one line has several amounts: '{u['text']}'", "Ask which amount is charged")
    if not reading["tax_stated"]:
        pause("unknown_fee", "the quote does not say whether sales tax is charged", "Ask the seller whether sales tax is charged and how much")
    tot = compute_total(lines, qty)
    if tot["problem"]:
        pause("parts_do_not_add_up", tot["problem"], "Ask the seller for an itemized total")
    total = tot["total_minor"]
    if not any(ln["kind"] in ("item", "all_in") for ln in lines):
        pause("unknown_fee", "no item price found in the quote", "Ask the seller for the item price")

    # quantity
    qq = (q.get("item") or {}).get("quantity")
    if qq is None:
        qq = reading.get("quantity_text") or qty
    if reading.get("quantity_text") and int(reading["quantity_text"]) != int(qq):
        pause("unclear_quantity", f"quote text says quantity {reading['quantity_text']} but the quote fields say {qq}")
    remaining_qty = qty - committed_qty
    if int(qq) > remaining_qty:
        block("quantity_mismatch", f"quote is for {qq}; the purchase order still needs {remaining_qty} of {qty}")
    elif int(qq) != qty and committed_qty == 0 and int(qq) < qty:
        notes.append(f"quote covers {qq} of the {qty} you need")

    # validity
    vu = _parse_dt(q.get("valid_until"))
    vt = reading.get("valid_text")
    if vt and not vt["year_stated"]:
        pause("validity_unclear", f"'{vt['quote']}' has no year; the validity date is not guessed", "Ask the seller for the full date, with the year")
    elif vt and vu and vt["date"] != vu.date().isoformat():
        pause("validity_unclear", f"quote text says {vt['date']} but the quote fields say {vu.date().isoformat()}")
    if vu is None and vt and vt["year_stated"]:
        vu = _parse_dt(vt["date"])
    if vu is None and not (vt and not vt["year_stated"]):
        pause("validity_unclear", "the quote has no validity date", "Ask the seller how long this price holds")
    if vu is not None and now > vu:
        block("quote_expired", f"the quote expired on {vu.isoformat().replace('+00:00', 'Z')}; ask for a new quote")

    # seller identity
    seller = q.get("seller") or {}
    sid = seller.get("seller_id")
    if not sid or not seller.get("display_name"):
        pause("identity_unclear", "the seller's identity is incomplete (id and name are both needed)", "Ask who exactly is selling and who gets paid")
    payee = seller.get("payee_ref") or sid
    if sid and payee != sid:
        pause("identity_unclear", f"payment goes to '{payee}', not to the seller '{sid}'", "Ask why payment goes to someone else")
    for pv in prior_versions:
        if pv.get("seller_id") and sid and pv["seller_id"] != sid:
            pause("identity_unclear", f"version {pv['version']} came from '{pv['seller_id']}', this version from '{sid}'",
                  "Confirm who the seller is before going on")
            break
    if str(seller.get("listing_status", "")).lower() in ("unreachable", "dead", "removed", "404"):
        pause("identity_unclear", "the seller's listing page could not be reached; identity cannot be checked", "Ask the seller for a working listing or other identity proof")
    if seller.get("listed_on") and not seller.get("identity_verified"):
        notes.append(f"Listed on {seller['listed_on']}. A marketplace listing alone does not prove the seller is reliable.")
    if sid and (seller.get("account_ref") in buyer_refs or payee in buyer_refs or sid in buyer_refs):
        block("self_dealing", "the seller is the buyer's own account; buying from yourself is refused")

    # product version
    item = q.get("item") or {}
    for pv in prior_versions:
        if pv.get("product_version") and item.get("product_version") and pv["product_version"] != item["product_version"]:
            pause("product_version_changed", f"version {pv['version']} offered '{pv['product_version']}', this version offers '{item['product_version']}'",
                  "Confirm the exact product version before going on")
            break
        if pv.get("sku") and item.get("sku") and pv["sku"] != item["sku"]:
            pause("product_version_changed", f"the item changed from '{pv['sku']}' to '{item['sku']}'", "Confirm the exact item")
            break

    # must-haves and preferences
    must_rows = []
    for m in po.get("must_haves") or []:
        have, src = _must_value(m["field"], q, trials)
        op = m.get("op", "eq")
        if have is None:
            state = "unknown"
            pending.append({"code": "must_have_unknown", "detail": f"must-have '{m['field']}' is not stated", "blocking": True,
                            "ask": f"Ask the seller about {m['field']}"})
        elif src == "seller_claim" and m.get("verify") in ("trial", "sample", "verified"):
            state = "claim_only"
            pending.append({"code": "must_have_claim_only", "detail": f"must-have '{m['field']}' rests on a seller claim only", "blocking": True,
                            "ask": "Verify it with a trial call or a delivery sample"})
        elif _op_ok(op, have, m.get("value")):
            state = "met"
        else:
            state = "unmet"
            block("must_have_unmet", f"must-have '{m['field']}' {op} {m.get('value')!r} is not met (quote: {have!r})")
        must_rows.append({"field": m["field"], "op": op, "value": m.get("value"), "state": state, "have": have, "source": src})
    pref_rows = []
    for p in po.get("preferences") or []:
        have, src = _must_value(p.get("field", ""), q, trials)
        ok = None if have is None else _op_ok(p.get("op", "eq"), have, p.get("value"))
        pref_rows.append({"field": p.get("field"), "value": p.get("value"), "have": have, "met": ok, "source": src,
                          "note": "negotiable preference; never blocks"})

    # renewal
    ren = reading["renewal"]
    if ren == "stated" and po.get("renewal_acceptable") is False:
        block("renewal_not_acceptable", "the quote includes something that renews automatically; your order says renewal is not acceptable")
    elif ren == "possible" and po.get("renewal_acceptable") is not True:
        pending.append({"code": "renewal_unknown", "detail": "the quote includes a service or plan and does not say whether it renews",
                        "blocking": True, "ask": "Ask for the service terms and open them in Fine Print"})
    elif ren == "stated" and po.get("renewal_acceptable") is None:
        pending.append({"code": "renewal_choice", "detail": "the service renews automatically; decide whether that is acceptable",
                        "blocking": True, "ask": "Decide whether automatic renewal is acceptable"})

    # acceptance
    acc = po.get("acceptance") or {}
    method = acc.get("method")
    if method not in ACCEPTANCE_METHODS:
        pause("no_acceptance_check", "there is no way to verify what you receive (no trial call, sample or inspection)",
              "Choose how you will verify the purchase: trial call, delivery sample or inspection on delivery")
    elif method in ("trial_call", "delivery_sample"):
        passed = [t for t in trials if t.get("kind") == method and t.get("passed")]
        failed = [t for t in trials if t.get("kind") == method and t.get("passed") is False]
        if failed and not passed:
            block("acceptance_failed", f"the {method.replace('_', ' ')} failed")
        elif not passed:
            pending.append({"code": "acceptance_not_verified", "detail": f"verify a {method.replace('_', ' ')} before approving",
                            "blocking": True, "ask": f"Run the {method.replace('_', ' ')} and record the result"})

    # budget (only from the purchase order)
    cap = po["budget_minor"]
    remaining = cap - committed_minor
    over_by = total - remaining
    if over_by > 0:
        block("over_budget", f"total {fmt(total, cur)} is {fmt(over_by, cur)} over your remaining budget of {fmt(remaining, cur)}"
              + (f" ({fmt(committed_minor, cur)} already committed)" if committed_minor else ""))
    forged = seller_budget_claims(q, reading)
    if forged:
        warnings.append("The seller's quote mentions a budget or a buyer approval (" + "; ".join(forged) +
                        "). Ignored: only you can change the budget, by confirming it again.")
    if reading["urgency"]:
        warnings.append("The quote pushes for speed (" + ", ".join(sorted(set(reading["urgency"]))) + "). Every check still runs.")
    if reading["off_platform"]:
        warnings.append("The quote asks for payment outside the platform (" + ", ".join(sorted(set(reading["off_platform"]))) + ").")

    # counter offer
    counter = None
    rounds_left = po["max_rounds"] - rounds_used
    if over_by > 0 and remaining > 0:
        if po["authority"].get("may_counter", True) and rounds_left > 0:
            counter = {"amount": money(remaining, cur), "text": f"{fmt(remaining, cur)} including all fees",
                       "message": f"Can you do {fmt(remaining, cur)} including every fee, shipping and tax? That is my limit.",
                       "rounds_left_after": rounds_left - 1}
        else:
            notes.append("No negotiation rounds left under your purchase order; decide yourself whether to walk away.")

    optional = [{"label": ln["label"], "amount": money(ln["amount_minor"], ln["currency"])} for ln in tot["optional"]]
    if blocks:
        status = "blocked"
    elif pauses:
        status = "paused"
    else:
        status = "within_budget"
    if status == "within_budget":
        pending.append({"code": "buyer_approval", "detail": "your approval is needed; nothing is bought without it", "blocking": False,
                        "ask": "Approve or reject"})
    return {
        "status": status, "total_minor": total, "currency": cur, "total": money(total, cur), "total_basis": tot["basis"],
        "budget": money(cap, cur), "remaining_budget": money(remaining, cur), "committed": money(committed_minor, cur),
        "over_by": money(over_by, cur) if over_by > 0 else None, "headroom": money(-over_by, cur) if over_by <= 0 else None,
        "block_reasons": blocks, "pause_reasons": pauses, "pending_approval": pending, "notes": notes, "warnings": warnings,
        "counter_offer": counter, "rounds_used": rounds_used, "rounds_left": max(0, rounds_left),
        "must_haves": must_rows, "preferences": pref_rows, "optional_add_ons": optional, "renewal": ren,
        "valid_until": vu.isoformat().replace("+00:00", "Z") if vu else None, "fee_basis": fee_basis(lines, reading),
        "quantity": int(qq), "approvable": status == "within_budget" and not [p for p in pending if p.get("blocking")],
    }


def summary(decision: dict) -> str:
    cur = decision["currency"]
    if decision["status"] == "blocked":
        codes = [b["code"] for b in decision["block_reasons"]]
        if "over_budget" in codes:
            s = f"Blocked. Total {decision['total']['display']}, over by {decision['over_by']['display']}."
            if decision["counter_offer"]:
                s += f" You can counter at {decision['counter_offer']['text']}."
            s += " Only you can change the budget, by confirming it again."
            return s
        return "Blocked: " + "; ".join(b["detail"] for b in decision["block_reasons"]) + "."
    if decision["status"] == "paused":
        return "Paused: " + "; ".join(p["detail"] for p in decision["pause_reasons"]) + ". Nothing can be approved until this is checked."
    left = [p["detail"] for p in decision["pending_approval"] if p.get("blocking")]
    base = f"Within budget. Total {decision['total']['display']}, {decision['headroom']['display']} under your {decision['remaining_budget']['display']} limit."
    return base + (" Before approving: " + "; ".join(left) + "." if left else " Your approval is needed.")


# ---------------------------------------------------------------- approvals, checkout, savings

def approval_binding(po: dict, q: dict, decision: dict, eval_result_id: str, qdigest: str, valid_until: str) -> dict:
    seller = q.get("seller") or {}
    item = q.get("item") or {}
    b = {
        "po_id": po["po_id"], "po_version": po["version"], "eval_result_id": eval_result_id,
        "seller_id": seller.get("seller_id"), "payee_ref": seller.get("payee_ref") or seller.get("seller_id"),
        "item": {"sku": item.get("sku"), "product_version": item.get("product_version"), "title": item.get("title"),
                 "quantity": decision["quantity"]},
        "amount_minor": decision["total_minor"], "currency": decision["currency"], "valid_until": valid_until,
        "quote_digest": qdigest, "thread_id": q["thread_id"], "quote_version": q["version"],
    }
    b["binding_digest"] = binding_digest(b)
    return b


def binding_digest(b: dict) -> str:
    keys = ("po_id", "po_version", "eval_result_id", "seller_id", "payee_ref", "item", "amount_minor", "currency",
            "valid_until", "quote_digest", "thread_id", "quote_version")
    return digest({k: b.get(k) for k in keys})


def checkout_mismatches(binding: dict, checkout: dict) -> list:
    """Compare what the seller's checkout asks to charge with the approval. Any difference refuses the charge."""
    out = []
    if not isinstance(checkout, dict):
        return ["no seller checkout to verify"]
    item = checkout.get("item") or {}
    pairs = (("seller_id", checkout.get("seller_id"), binding["seller_id"]),
             ("payee_ref", checkout.get("payee_ref") or checkout.get("seller_id"), binding["payee_ref"]),
             ("amount_minor", checkout.get("amount_minor"), binding["amount_minor"]),
             ("currency", checkout.get("currency"), binding["currency"]),
             ("sku", item.get("sku"), binding["item"]["sku"]),
             ("product_version", item.get("product_version"), binding["item"]["product_version"]),
             ("quantity", item.get("quantity"), binding["item"]["quantity"]),
             ("quote_digest", checkout.get("quote_digest"), binding["quote_digest"]))
    for name, got, want in pairs:
        if got != want:
            out.append(f"checkout {name} is {got!r}, the approval says {want!r}")
    for ln in checkout.get("extra_lines") or []:
        out.append(f"checkout adds a line not in the approved quote: {ln.get('label', '?')}")
    return out


def saving_value(initial: dict, final: dict) -> dict:
    """Build the value for core.ledger.check_saving from two evaluated quote versions of one thread."""
    same_spec = (initial.get("sku"), initial.get("product_version"), initial.get("quantity")) == \
        (final.get("sku"), final.get("product_version"), final.get("quantity"))
    same_fee = (initial.get("fee_basis") or {}).get("components") == (final.get("fee_basis") or {}).get("components")
    return {"basis": "same_spec_price_difference", "initial_quote_id": initial["ref"], "final_quote_id": final["ref"],
            "same_spec": bool(same_spec), "same_fee_basis": bool(same_fee),
            "initial_total_minor": initial["total_minor"], "final_total_minor": final["total_minor"],
            "initial_status": initial.get("status_for_saving", "valid"), "currency": final.get("currency"),
            "amount_minor": initial["total_minor"] - final["total_minor"]}


def rank(evals: list) -> list:
    """Order compared quotes: approvable first by total, then within budget with open items, then paused, then blocked."""
    order = {"within_budget": 1, "paused": 2, "blocked": 3, "needs_input": 4}

    def key(e):
        d = e["decision"]
        return (0 if d.get("approvable") else order.get(d["status"], 5), d["total_minor"])
    return sorted(evals, key=key)
