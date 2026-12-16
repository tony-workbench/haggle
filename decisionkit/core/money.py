"""Money in minor units. Floats never touch an amount."""
from __future__ import annotations

import re
from dataclasses import dataclass

MINOR_DIGITS = {"USD": 2, "CAD": 2, "EUR": 2, "GBP": 2, "JPY": 0}
SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY"}
_AMOUNT = re.compile(r"^\s*(?P<sym>[$€£¥])?\s*(?P<num>-?\d{1,3}(?:,\d{3})*(?:\.\d+)?|-?\d+(?:\.\d+)?)\s*(?P<cur>[A-Z]{3})?\s*$")


class MoneyError(ValueError):
    """Raised for an amount that cannot be read without guessing."""


@dataclass(frozen=True)
class Money:
    minor: int
    currency: str = "USD"

    def __post_init__(self):
        if self.currency not in MINOR_DIGITS:
            raise MoneyError(f"unsupported currency {self.currency}")
        if isinstance(self.minor, bool) or not isinstance(self.minor, int):
            raise MoneyError("minor units must be an integer")

    @classmethod
    def parse(cls, text: str, default_currency: str | None = None) -> "Money":
        """Read "$24.00", "24 USD" or "1,200.50". Refuses ambiguous input."""
        m = _AMOUNT.match(str(text))
        if not m:
            raise MoneyError(f"not an amount: {text!r}")
        cur_from_sym = SYMBOLS.get(m.group("sym") or "")
        cur_code = m.group("cur")
        if cur_from_sym and cur_code and cur_from_sym != cur_code and not (cur_from_sym == "USD" and cur_code in ("CAD", "USD")):
            raise MoneyError(f"symbol and code disagree in {text!r}")
        currency = cur_code or cur_from_sym or default_currency
        if not currency:
            raise MoneyError(f"no currency in {text!r}")
        digits = MINOR_DIGITS.get(currency)
        if digits is None:
            raise MoneyError(f"unsupported currency {currency}")
        num = m.group("num").replace(",", "")
        neg = num.startswith("-")
        num = num.lstrip("-")
        whole, _, frac = num.partition(".")
        if len(frac) > digits:
            raise MoneyError(f"more decimals than {currency} allows: {text!r}")
        frac = (frac + "0" * digits)[:digits] if digits else ""
        minor = int(whole) * (10 ** digits) + (int(frac) if frac else 0)
        return cls(-minor if neg else minor, currency)

    def _same(self, other: "Money"):
        if not isinstance(other, Money) or other.currency != self.currency:
            raise MoneyError("currency mismatch")

    def __add__(self, other: "Money") -> "Money":
        self._same(other)
        return Money(self.minor + other.minor, self.currency)

    def __sub__(self, other: "Money") -> "Money":
        self._same(other)
        return Money(self.minor - other.minor, self.currency)

    def __lt__(self, other: "Money") -> bool:
        self._same(other)
        return self.minor < other.minor

    def __le__(self, other: "Money") -> bool:
        self._same(other)
        return self.minor <= other.minor

    def times(self, qty: int) -> "Money":
        return Money(self.minor * int(qty), self.currency)

    def fmt(self) -> str:
        digits = MINOR_DIGITS[self.currency]
        sign = "-" if self.minor < 0 else ""
        v = abs(self.minor)
        sym = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥"}.get(self.currency, "")
        if digits == 0:
            return f"{sign}{sym}{v:,}" if sym else f"{sign}{v:,} {self.currency}"
        body = f"{v // 10 ** digits:,}.{v % 10 ** digits:0{digits}d}"
        return f"{sign}{sym}{body}" if sym else f"{sign}{body} {self.currency}"

    def to_json(self) -> dict:
        return {"minor": self.minor, "currency": self.currency, "display": self.fmt()}

    @classmethod
    def from_json(cls, d) -> "Money":
        if isinstance(d, Money):
            return d
        if isinstance(d, str):
            return cls.parse(d)
        return cls(d["minor"], d.get("currency", "USD"))
