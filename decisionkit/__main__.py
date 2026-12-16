"""python3 -m decisionkit <command>

  serve [--port N] [--host H]   run the web app and API (data in DK_HOME or ./.dk-data)
  validate [--root DIR]         check every published number against its evidence file (repository root by default)
  demo                          run the linked demo cases (A, B, interruption) end to end and print what happened
  drills                        run the three recovery drills (stale source, concurrent approval, user exit)
  products                      list the tools, their entry points and where the others live
  ops status                    switches, data sources and paused capabilities (operator)
  ops off TARGET --reason R     switch off one rule, data source or capability (rule:..., source:..., capability:...)
  ops on TARGET                 switch it back on (not for paused capabilities: use resume)
  ops resume TARGET --impact-review R --fix R --retest R --user-correction R
                                resume a capability paused by a stop condition; every step needs a reference
  ops on samples_only --reason R  samples-only mode (milestone A fallback): only built-in samples run, uploads refused
  ops off samples_only          leave samples-only mode
  ops jobs                      failed and dead background jobs (outbox events) with their last error
  ops retry EVENT_ID            retry one job now (manual task retry) and run the queue once
  ops costs                     recorded costs by kind and product, and the cost per solved problem
  ops metrics                   completion, next use, payment and refund per product, and contribution per transaction
  ops backup DIR                back up the database, the files and the tombstone log to DIR
  ops restore DIR [--tombstones DIR_OR_LOG ...] [--newest]
                                restore a backup; deletions in every tombstone log stay deleted
"""
from __future__ import annotations

import argparse
import sys


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python3 -m decisionkit", description="Consumer decision toolkit")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--host", default="127.0.0.1")
    v = sub.add_parser("validate")
    v.add_argument("--root", default=None)
    sub.add_parser("demo")
    sub.add_parser("drills")
    sub.add_parser("products")
    o = sub.add_parser("ops")
    o.add_argument("action", choices=["status", "off", "on", "resume", "jobs", "retry", "costs", "metrics", "backup", "restore"])
    o.add_argument("target", nargs="?")
    o.add_argument("--reason", default="")
    o.add_argument("--impact-review", default="")
    o.add_argument("--fix", default="")
    o.add_argument("--retest", default="")
    o.add_argument("--user-correction", default="")
    o.add_argument("--tombstones", action="append", default=[])
    o.add_argument("--newest", action="store_true")
    a = p.parse_args(argv)
    if a.cmd == "ops":
        return _ops(a)
    if a.cmd == "serve":
        from .server import serve
        serve(a.host, a.port)
        return 0
    if a.cmd == "validate":
        from .validate import main as vmain
        return vmain([a.root] if a.root else [])
    if a.cmd == "demo":
        from .cases import main as cmain
        return cmain()
    if a.cmd == "drills":
        from .drills import main as dmain
        return dmain()
    if a.cmd == "products":
        from decisionkit import PRODUCTS
        for name in PRODUCTS:
            print(f"{name:12s} python3 -m decisionkit.{name} --help    web: /{name}/")
        return 0
    return 2


def _ops(a) -> int:
    import json

    from .core import controls, ledger, outbox
    from .core.lifecycle import RestoreRefused
    from .server import build
    kit, platform = build()
    try:
        if a.action == "status":
            out = platform.status()
        elif a.action == "jobs":
            out = outbox.jobs(kit.db)
        elif a.action == "costs":
            out = ledger.cost_report(kit.db)
        elif a.action == "metrics":
            out = {"products": ledger.metrics_report(kit.db), "contribution": ledger.contribution_report(kit.db)}
        elif not a.target:
            print("ops: TARGET is required", file=sys.stderr)
            return 2
        elif a.target == controls.SAMPLES_ONLY and a.action in ("on", "off"):
            if a.action == "on" and not a.reason.strip():
                print("ops on samples_only: --reason is required", file=sys.stderr)
                return 2
            out = controls.set_samples_only(kit.db, a.action == "on", a.reason)
        elif a.action == "retry":
            if not outbox.retry_now(kit.db, a.target):
                print(f"ops retry: no waiting or dead job {a.target}", file=sys.stderr)
                return 1
            queue = kit.run_queue()
            row = kit.db.one("SELECT state, attempts, last_error FROM events WHERE event_id=?", (a.target,))
            out = {"event_id": a.target, "retried": True, "queue": queue, "job": dict(row) if row else None}
        elif a.action == "backup":
            out = {"backup": kit.lifecycle.backup(a.target)}
        elif a.action == "restore":
            out = kit.lifecycle.restore(a.target, a.tombstones, newest=a.newest)
        elif a.action == "off":
            if not a.reason.strip():
                print("ops off: --reason is required", file=sys.stderr)
                return 2
            controls.switch_off(kit.db, a.target, a.reason)
            out = {"target": a.target, "state": "off", "reason": a.reason}
        elif a.action == "on":
            row = controls.state(kit.db, a.target)
            if row and row["state"] == "paused":
                print("ops on: this capability was paused by a stop condition; use ops resume", file=sys.stderr)
                return 2
            controls.switch_on(kit.db, a.target)
            out = {"target": a.target, "state": "on"}
        else:
            out = controls.resume(kit.db, a.target, {"impact_review": a.impact_review, "fix": a.fix,
                                                     "independent_retest": a.retest, "user_correction": a.user_correction})
    except (ValueError, RestoreRefused) as exc:
        print(f"ops: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
