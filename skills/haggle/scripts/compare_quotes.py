"""Compare several quotes for one purchase order (default: three fictional sellers) and print JSON.

Usage: compare_quotes.py [FILE.json]   # {"purchase_order": {...}, "quotes": [...]}
"""
from __future__ import annotations

import json
import sys

from _client import client, emit


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv:
        payload = json.load(open(argv[0]))
    else:
        from decisionkit.haggle import samples
        payload = {"purchase_order": samples.PURCHASE_ORDER, "quotes": samples.compare_quotes()}
    r = client().call("POST", "/haggle/quotes/compare", {**payload, "purpose": "compare_quotes"})
    d = r["data"]
    emit({"status": r["status"], "summary": d.get("summary"), "rule_version": r["rule_version"], "model": "simulated (SimModel)",
          "ranking": [{"seller": x["seller"]["display_name"], "status": x["status"], "total": x["total"], "summary": x["summary"]}
                      for x in d["ranking"]], "missing": r.get("missing")})
    return 0


if __name__ == "__main__":
    sys.exit(main())
