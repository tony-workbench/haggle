"""The result envelope every product returns (plan p.9).

Every result carries result_id, status, evidence, missing, rule_version and checked_at.
Evidence keeps source, version, text range, digest and permitted use.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .ids import digest, new_id, now_iso

PERMITTED_USES = ("user_private", "public_record", "official_notice", "fictional_demo", "synthetic_eval", "seller_claim")
EVIDENCE_KINDS = ("document", "policy_snapshot", "notice", "seller_claim", "user_input", "computation", "trial", "ledger")


class EnvelopeError(ValueError):
    pass


@dataclass
class Evidence:
    source: str                      # where it came from: a document ref, a URL, a notice id, "user"
    kind: str                        # one of EVIDENCE_KINDS
    quote: str = ""                  # the exact text relied on (may be empty for computations)
    version: str = ""                # version of the source (document version, policy version, snapshot time)
    text_range: list | None = None   # [start, end) character offsets into the source text
    permitted_use: str = "user_private"
    locator: dict = field(default_factory=dict)   # page, coords, section, url, field
    fetched_at: str = ""
    note: str = ""

    def __post_init__(self):
        if self.kind not in EVIDENCE_KINDS:
            raise EnvelopeError(f"unknown evidence kind {self.kind}")
        if self.permitted_use not in PERMITTED_USES:
            raise EnvelopeError(f"unknown permitted use {self.permitted_use}")
        if self.text_range is not None:
            a, b = self.text_range
            if not (isinstance(a, int) and isinstance(b, int) and 0 <= a <= b):
                raise EnvelopeError("text_range must be [start, end) with 0 <= start <= end")

    @property
    def digest(self) -> str:
        return digest({"source": self.source, "version": self.version, "quote": self.quote, "range": self.text_range})

    def to_dict(self) -> dict:
        return {
            "source": self.source, "kind": self.kind, "quote": self.quote, "version": self.version,
            "text_range": self.text_range, "digest": self.digest, "permitted_use": self.permitted_use,
            "locator": self.locator, "fetched_at": self.fetched_at, "note": self.note,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Evidence":
        d = dict(d)
        d.pop("digest", None)
        return cls(**d)


def verify_quote(ev: Evidence, source_text: str) -> bool:
    """True only if the quote is exactly the text at text_range in source_text."""
    if ev.text_range is None:
        return False
    a, b = ev.text_range
    return 0 <= a <= b <= len(source_text) and source_text[a:b] == ev.quote and ev.quote != ""


@dataclass
class Missing:
    field: str
    reason: str
    ask: str = ""            # what to ask the user (or the merchant) next
    blocking: bool = True

    def to_dict(self) -> dict:
        return {"field": self.field, "reason": self.reason, "ask": self.ask, "blocking": self.blocking}


@dataclass
class Result:
    product: str
    status: str
    data: dict
    rule_version: str
    evidence: list = field(default_factory=list)
    missing: list = field(default_factory=list)
    result_id: str = ""
    checked_at: str = ""
    input_digest: str = ""
    supersedes: str | None = None
    stale: bool = False
    sources: list = field(default_factory=list)    # [(source_name, source_version)] the result relied on
    solved: bool = False                            # counts as a solved problem for cost reporting

    def finalize(self, payload: Any) -> "Result":
        if not self.result_id:
            self.result_id = new_id("res")
        if not self.checked_at:
            self.checked_at = now_iso()
        if not self.input_digest:
            self.input_digest = digest(payload)
        for e in self.evidence:
            if not isinstance(e, Evidence):
                raise EnvelopeError("evidence entries must be Evidence")
        for m in self.missing:
            if not isinstance(m, Missing):
                raise EnvelopeError("missing entries must be Missing")
        return self

    def to_dict(self) -> dict:
        return {
            "result_id": self.result_id,
            "status": self.status,
            "evidence": [e.to_dict() for e in self.evidence],
            "missing": [m.to_dict() for m in self.missing],
            "rule_version": self.rule_version,
            "checked_at": self.checked_at,
            "product": self.product,
            "data": self.data,
            "input_digest": self.input_digest,
            "supersedes": self.supersedes,
            "stale": self.stale,
            "sources": [list(s) for s in self.sources],
        }


REQUIRED_KEYS = ("result_id", "status", "evidence", "missing", "rule_version", "checked_at")
EVIDENCE_KEYS = ("source", "version", "text_range", "digest", "permitted_use")


def check_envelope(d: dict) -> list[str]:
    """Return problems with a serialized result; empty list means the envelope is complete."""
    problems = [f"missing key {k}" for k in REQUIRED_KEYS if k not in d]
    for i, e in enumerate(d.get("evidence", [])):
        problems += [f"evidence[{i}] missing {k}" for k in EVIDENCE_KEYS if k not in e]
    return problems
