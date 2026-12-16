"""Shared helper: an in-process client. Uses decisionkit.sdk.Client when every product imports; otherwise a
toolkit with Haggle alone. Data goes to DK_HOME or a temporary folder."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))


def client():
    home = os.environ.get("DK_HOME") or tempfile.mkdtemp(prefix="dk-haggle-skill-")
    try:
        from decisionkit.sdk import Client
        return Client(home=home)
    except Exception:  # noqa: BLE001 - another product is not importable here; Haggle alone still works
        from decisionkit.core.kit import Toolkit
        from decisionkit.haggle.service import PRODUCT

        class Local:
            def __init__(self):
                self.kit = Toolkit(home)
                self.kit.register(PRODUCT)
                self.token = self.kit.anonymous()["token"]

            def call(self, method, path, payload, idem_key=None):
                payload = dict(payload)
                purpose = payload.pop("purpose", None)
                return self.kit.call(self.token, method, path, payload, purpose=purpose, idem_key=idem_key)

            def evaluate_quote(self, payload, idem_key=None):
                return self.kit.call(self.token, "POST", "/quotes/evaluate", payload, purpose="evaluate_quote", idem_key=idem_key)
        return Local()


def brief(r: dict) -> dict:
    d = r.get("data", {})
    return {"result_id": r.get("result_id"), "status": r.get("status"), "summary": d.get("summary"), "total": d.get("total"),
            "budget": d.get("budget"), "over_by": d.get("over_by"), "counter_offer": d.get("counter_offer"),
            "block_reasons": d.get("block_reasons"), "pause_reasons": d.get("pause_reasons"),
            "pending_approval": d.get("pending_approval"), "evidence": [{k: e.get(k) for k in ("source", "kind", "quote", "text_range")}
                                                                         for e in r.get("evidence", [])],
            "missing": r.get("missing"), "rule_version": r.get("rule_version"), "model": "simulated (SimModel)"}


def emit(obj) -> None:
    print(json.dumps(obj, indent=1, default=str))
