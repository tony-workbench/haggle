"""python3 -m decisionkit.haggle <command>

  demo                 the no-key example: $24 + $6 required fee + $3 shipping against a $30 cap (blocked, $33, over by $3)
  evaluate FILE|-      evaluate a quote: JSON {"purchase_order": {...}, "quote": {...}} from a file or stdin
  compare FILE|-       compare quotes: JSON {"purchase_order": {...}, "quotes": [...]}
  samples              print the fictional sample payloads
  case-a               run Haggle's steps of linked case A (plan p.8) and print the hand-off
  drill                run the concurrent-approval drill (two quotes, one budget)
  receipts             export sandbox receipts from DK_HOME (--format csv|json)

Everything runs locally: the model is simulated, payments exist only in a sandbox ledger (no real money path).
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile

from ..core.kit import Toolkit


def _kit(home=None):
    from .service import PRODUCT
    kit = Toolkit(home or tempfile.mkdtemp(prefix="dk-haggle-"))
    kit.register(PRODUCT)
    return kit


def _load(path: str) -> dict:
    data = sys.stdin.read() if path == "-" else open(path, encoding="utf-8").read()
    return json.loads(data)


def _print(obj):
    print(json.dumps(obj, indent=2, default=str))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python3 -m decisionkit.haggle",
                                description="Haggle: quote review and buying assistant. Simulated model; sandbox ledger only, no real money.")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("demo", help="run the no-key $33 example")
    d.add_argument("--full", action="store_true", help="print the whole result envelope")
    for name in ("evaluate", "compare"):
        s = sub.add_parser(name)
        s.add_argument("file")
        s.add_argument("--home", default=None, help="data folder (default: a fresh temporary folder)")
    sub.add_parser("samples")
    sub.add_parser("case-a")
    sub.add_parser("drill")
    r = sub.add_parser("receipts")
    r.add_argument("--home", required=True)
    r.add_argument("--format", choices=("csv", "json"), default="csv")
    a = p.parse_args(argv)

    if a.cmd == "demo":
        from . import samples
        kit = _kit()
        tok = kit.anonymous()["token"]
        res = kit.call(tok, "POST", "/quotes/evaluate", samples.evaluate_payload(1), purpose="evaluate_quote")
        if a.full:
            _print(res)
            return 0
        dd = res["data"]
        _print({"status": res["status"], "summary": dd["summary"], "budget": dd["budget"]["display"], "total": dd["total"]["display"],
                "over_by": dd["over_by"]["display"] if dd["over_by"] else None,
                "counter_offer": dd["counter_offer"]["text"] if dd["counter_offer"] else None,
                "lines": [f"{ln['label']}: {ln['amount']['display']}" for ln in dd["lines"]],
                "block_reasons": [b["code"] for b in dd["block_reasons"]], "pending_approval": [x["code"] for x in dd["pending_approval"]],
                "evidence": [{"quote": e["quote"], "text_range": e["text_range"], "source": e["source"]} for e in res["evidence"] if e["quote"]][:5],
                "result_id": res["result_id"], "rule_version": res["rule_version"], "checked_at": res["checked_at"],
                "simulated": "model proposals are simulated; no real money path exists"})
        return 0 if res["status"] == "blocked" and dd["total"]["minor"] == 3300 else 1
    if a.cmd in ("evaluate", "compare"):
        kit = _kit(a.home)
        tok = kit.anonymous()["token"]
        path, purpose = ("/quotes/evaluate", "evaluate_quote") if a.cmd == "evaluate" else ("/haggle/quotes/compare", "compare_quotes")
        _print(kit.call(tok, "POST", path, _load(a.file), purpose=purpose))
        return 0
    if a.cmd == "samples":
        from . import samples
        _print(samples.all_samples())
        return 0
    if a.cmd == "case-a":
        from .cases import case_a_step01, case_a_step02_haggle
        kit = _kit()
        tok = kit.sign_in(kit.anonymous()["token"], "case-a-buyer")["token"]
        _print({"step01": case_a_step01(kit, tok), "step02": case_a_step02_haggle(kit, tok)})
        return 0
    if a.cmd == "drill":
        from .drills import drill_concurrent_approval
        out = drill_concurrent_approval()
        _print(out)
        return 0 if out["passed"] else 1
    if a.cmd == "receipts":
        from .service import receipt_rows, CSV_FIELDS
        import csv
        kit = _kit(a.home)
        rows = []
        for w in kit.db.query("SELECT DISTINCT workspace_id FROM records WHERE product='haggle' AND kind='order'"):
            rows += receipt_rows(kit.db, w["workspace_id"])
        if a.format == "json":
            _print({"label": "Sandbox, no real money", "receipts": rows})
        else:
            wr = csv.DictWriter(sys.stdout, fieldnames=CSV_FIELDS, lineterminator="\n")
            wr.writeheader()
            for row in rows:
                wr.writerow(row)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
