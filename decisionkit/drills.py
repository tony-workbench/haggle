"""The three drills to pass before launch (plan p.9).

1. Stale data source: freeze automatic conclusions, keep historical evidence, list affected orders.
2. Concurrent approval: two quotes compete for one budget; only requests within the cumulative cap go on.
3. User exit: delete originals, extractions, reminders and index; restoring a backup does not bring them back.

Each drill runs on the tools installed here. In the toolkit that is all five; in a single-tool repository a drill
that concerns no part of that tool is reported as not applicable, with the reason (Haggle and Fine Print rely on no
outside data source; only Haggle approves spending). Run with `python3 -m decisionkit drills`. Everything runs on a
throwaway local toolkit with fictional data.
"""
from __future__ import annotations

import json
import sys
import base64
import tempfile
from pathlib import Path

from . import installed, sample_calls
from .core import controls, reminders, simocr
from .core.ids import pin_clock
from .core.kit import Toolkit


def _kit() -> Toolkit:
    k = Toolkit(tempfile.mkdtemp(prefix="dk-drills-"))
    k.register_all()
    return k


def _user(kit, handle):
    return kit.sign_in(kit.anonymous()["token"], handle)["token"]


def drill_stale_source(kit: Toolkit | None = None) -> dict:
    """Results that rely on an outside data source (a store's policy record, a recall feed). The source grows older
    than its maximum age, or is switched off: automatic conclusions freeze, historical evidence stays."""
    if not any(installed(p) for p in ("returnby", "policybook", "recallcheck")):
        return {"drill": "stale_source", "applies": False, "passed": True,
                "why": "This tool relies on no outside data source: its results rest only on what the user gives it and on its own rules."}
    kit = kit or _kit()
    tok = _user(kit, "drill-stale")
    relied = {}
    order = look = recall = after = None
    if installed("returnby"):
        from .returnby import samples as rb_samples
        order = kit.call(tok, "POST", "/returns/resolve", {"source": {"kind": "paste", "text": rb_samples.LOOP_WITH_NOTE}, "remind": True},
                         purpose="resolve_returns")
        relied[order["result_id"]] = "returnby"
    if installed("policybook"):
        look = kit.call(tok, "GET", "/policies", {"merchant": "loop-market", "seller": "third_party", "date": "2026-12-01"},
                        purpose="look_up_policy")
        relied[look["result_id"]] = "policybook"
    if installed("recallcheck"):
        m, p, body, purpose = sample_calls.request("recallcheck", 0)
        recall = kit.call(tok, m, p, body, purpose=purpose)
        relied[recall["result_id"]] = "recallcheck"
    ev = lambda rid: kit.db.one("SELECT COUNT(*) AS n FROM evidence WHERE result_id=?", (rid,))["n"]  # noqa: E731
    evidence_before = {rid: ev(rid) for rid in relied}
    frozen, sources, states = [], [], {}
    pin_clock("2027-06-01T00:00:00Z")
    try:
        if look is not None or order is not None:
            if installed("policybook"):
                from .policybook.service import stale_drill
                d = stale_drill(kit, "loop-market")
                after = kit.call(tok, "GET", "/policies", {"merchant": "loop-market", "seller": "third_party", "date": "2026-12-01"},
                                 purpose="look_up_policy")
            else:   # Return By on its own: the store's policy record comes from outside; switch it off
                controls.switch_off(kit.db, "source:policybook:loop-market", "drill: the store's policy record is unavailable")
                d = {"source": "policybook:loop-market", "state": "off", **controls.freeze_stale(kit.db, "policybook:loop-market")}
            frozen += d["frozen"]
            sources.append(d["source"])
            states[d["source"]] = d["state"]
        if recall is not None:
            st = controls.source_status(kit.db, "cpsc_recalls")
            d = controls.freeze_stale(kit.db, "cpsc_recalls") if st["state"] in ("stale", "off") else {"frozen": []}
            frozen += d["frozen"]
            sources.append("cpsc_recalls")
            states["cpsc_recalls"] = st["state"]
    finally:
        pin_clock(None)
    frozen_ids = {r["result_id"] for r in frozen}
    is_frozen = lambda rid: bool(kit.db.one("SELECT frozen FROM results WHERE result_id=?", (rid,))["frozen"])  # noqa: E731
    evidence_after = {rid: ev(rid) for rid in relied}
    history_kept = all(evidence_after[r] == evidence_before[r] for r in relied) and sum(evidence_before.values()) > 0
    affected = sorted({(r["product"], r["result_id"]) for r in frozen})
    out = {"drill": "stale_source", "applies": True, "source": sources[0] if len(sources) == 1 else sources, "state": states.get(sources[0]) if len(sources) == 1 else states}
    if order is not None:
        out["return_order_frozen"] = order["result_id"] in frozen_ids and is_frozen(order["result_id"])
    if look is not None:
        out["policy_result_frozen"] = look["result_id"] in frozen_ids
    if after is not None:
        out["lookup_after"] = {"status": after["status"], "automatic_conclusions": after["data"].get("automatic_conclusions")}
    if recall is not None:
        out["recall_result_frozen"] = recall["result_id"] in frozen_ids and is_frozen(recall["result_id"])
    out.update({"history_kept": history_kept, "evidence_rows_kept": sum(evidence_after.values()),
                "affected": [{"product": p, "result_id": r} for p, r in affected],
                "passed": all(rid in frozen_ids and is_frozen(rid) for rid in relied) and history_kept})
    return out


def drill_user_exit(kit: Toolkit | None = None) -> dict:
    """One user has a contract, an order with a reminder and a recall item; another user has their own order."""
    kit = kit or _kit()
    tok = _user(kit, "drill-exit")
    other = _user(kit, "drill-stays")
    ws = kit.session(tok)["workspace_id"]
    ws_other = kit.session(other)["workspace_id"]
    for product, m, p, body, purpose in sample_calls.installed_requests():
        kit.call(tok, m, p, body, purpose=purpose)
    if installed("returnby"):
        order = kit.call(tok, "POST", "/returns/resolve", {"sample": "can-i-return", "remind": True}, purpose="resolve_returns")
        receipt = simocr.make_png("Fictional receipt: order kept for the user-exit drill")   # an original image the exit must delete
        kit.call(tok, "POST", "/returns/evidence", {"order_key": order["data"]["order_key"], "kind": "receipt",
                                                    "data_base64": base64.b64encode(receipt).decode(), "filename": "receipt.png"},
                 purpose="add_return_evidence")
    if installed("recallcheck"):
        kit.call(tok, "POST", "/recalls/recognize", {"sample": "coffee-machine"}, purpose="recognize_label")
    product, m, p, body, purpose = sample_calls.installed_requests()[0]
    kit.call(other, m, p, body, purpose=purpose)

    def counts(w):
        q = lambda sql: kit.db.one(sql, (w,))["n"]
        blob_dir = Path(kit.blobs.root) / w
        return {"results": q("SELECT COUNT(*) AS n FROM results WHERE workspace_id=?"),
                "evidence": q("SELECT COUNT(*) AS n FROM evidence WHERE workspace_id=?"),
                "reminders_live": len(reminders.live(kit.db, w)),
                "index": q("SELECT COUNT(*) AS n FROM search_index WHERE workspace_id=?"),
                "originals": len([p for p in blob_dir.rglob("*") if p.is_file()]) if blob_dir.exists() else 0}

    before = counts(ws)
    backup_dir = tempfile.mkdtemp(prefix="dk-backup-")
    kit.lifecycle.backup(backup_dir)
    kit.lifecycle.exit_workspace(ws)
    after_exit = counts(ws)
    restored = kit.lifecycle.restore(backup_dir)
    after_restore = counts(ws)
    other_after = counts(ws_other)
    zero = {k: 0 for k in before}
    return {
        "drill": "user_exit", "before": before, "after_exit": after_exit, "after_restore": after_restore,
        "tombstones_reapplied": restored["tombstones_reapplied"], "other_user_kept": other_after,
        "applies": True,
        "passed": all(before[k] > 0 for k in ("results", "evidence", "index")) and after_exit == zero and after_restore == zero
                  and other_after["results"] > 0,
    }


def drill_concurrent(kit: Toolkit | None = None) -> dict:
    if not installed("haggle"):
        return {"drill": "concurrent_approval", "applies": False, "passed": True,
                "why": "Only Haggle approves spending against a budget; this tool approves nothing."}
    from .haggle.drills import drill_concurrent_approval
    return {"applies": True, **drill_concurrent_approval(kit)}


def run_all() -> dict:
    out = {"stale_source": drill_stale_source(), "concurrent_approval": drill_concurrent(), "user_exit": drill_user_exit()}
    out["all_passed"] = all(v["passed"] for v in out.values() if isinstance(v, dict) and v.get("applies"))
    out["not_applicable"] = sorted(k for k, v in out.items() if isinstance(v, dict) and not v.get("applies"))
    return out


def main(argv=None) -> int:
    out = run_all()
    json.dump(out, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")
    return 0 if out["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
