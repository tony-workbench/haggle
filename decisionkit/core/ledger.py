"""Costs, metering, product metrics, savings and contribution (plan p.9, p.11).

- Costs are recorded per kind (recognition, model, storage, notification, retry, human_review)
  and reported per solved problem.
- The developer pilot counts successful queries only: failures and replays of the same request
  are not counted.
- Savings count only a traceable same-spec price difference or a refund the user confirmed.
- Product metrics (completion, next use, payment, refund) are recorded with record_metric() and reported per product
  by metrics_report(). Contribution per transaction is computed by contribution_report() from recorded rows only:
  sandbox revenue and fees (metric "revenue"), and the per-result costs of the same workspace and month.
"""
from __future__ import annotations

import json

from .ids import new_id, now, now_iso

COST_KINDS = ("recognition", "model", "storage", "notification", "retry", "human_review")
# Unit prices are placeholders for the simulated stand-ins, in millionths of a dollar per unit.
UNIT_USD_MICROS = {"recognition": 1500, "model": 40, "storage": 1, "notification": 200, "retry": 40, "human_review": 250000}
DEV_PILOT_QUOTA = 1000
METRIC_NAMES = ("task_completed", "next_use", "payment", "refund", "saving", "revenue")
# record_metric() accepts these short names too
METRIC_ALIASES = {"completion": "task_completed", "completed": "task_completed", "next_use": "next_use", "payment": "payment",
                  "refund": "refund", "saving": "saving", "revenue": "revenue", "task_completed": "task_completed"}
REPORT_NAMES = {"task_completed": "completion", "next_use": "next_use", "payment": "payment", "refund": "refund",
                "saving": "saving", "revenue": "revenue"}
SAVING_BASES = ("same_spec_price_difference", "user_confirmed_refund")
PRICE_PLANS = {
    "free": {"usd": "0", "unit": "", "includes": "one basic check, official notices and evidence links"},
    "per_document": {"usd": "3.99", "unit": "per document", "includes": "contract up to 50 pages: location, version comparison, question list export"},
    "family": {"usd": "4.99", "unit": "per month",
               "includes": "household sharing: shared results, reminders and to-dos by role (owner, member, viewer); payment not taken in this build"},
    "developer_pilot": {"usd": "29", "unit": "per month", "includes": "policy lookup and date calculation, 1,000 successful queries; failures and retries of the same request are not counted"},
    "team": {"usd": None, "unit": "quoted per pilot", "includes": "purchase approval, audit, policy change subscription"},
}


class SavingError(ValueError):
    pass


def record_cost(conn, workspace_id: str, product: str, kind: str, units: int, result_id: str | None = None):
    if kind not in COST_KINDS:
        raise ValueError(f"unknown cost kind {kind}")
    conn.execute("INSERT INTO costs VALUES (?,?,?,?,?,?,?,?)",
                 (new_id("cost"), workspace_id, result_id, product, kind, int(units), int(units) * UNIT_USD_MICROS[kind], now_iso()))


def cost_report(db, workspace_id: str | None = None) -> dict:
    """Recorded costs by kind and by product, and the cost per solved problem (non-stale results marked solved)."""
    where, args = ("WHERE workspace_id=?", (workspace_id,)) if workspace_id else ("", ())
    by_kind = {r["kind"]: {"units": r["u"], "usd_micros": r["m"]} for r in
               db.query(f"SELECT kind, SUM(units) u, SUM(usd_micros) m FROM costs {where} GROUP BY kind ORDER BY kind", args)}
    total = sum(v["usd_micros"] for v in by_kind.values())
    solved = db.one(f"SELECT COUNT(*) n FROM results {where + (' AND' if where else 'WHERE')} solved=1 AND stale=0", args)["n"]
    by_product = {}
    for r in db.query(f"SELECT product, SUM(usd_micros) m FROM costs {where} GROUP BY product ORDER BY product", args):
        n = db.one(f"SELECT COUNT(*) n FROM results {where + (' AND' if where else 'WHERE')} product=? AND solved=1 AND stale=0",
                   args + (r["product"],))["n"]
        by_product[r["product"]] = {"usd_micros": r["m"], "solved_problems": n, "usd_micros_per_solved": (r["m"] // n) if n else None}
    return {"by_kind": by_kind, "by_product": by_product, "total_usd_micros": total, "solved_problems": solved,
            "usd_micros_per_solved": (total // solved) if solved else None,
            "note": "unit prices are placeholders for the simulated stand-ins"}


def meter(conn, workspace_id: str, outcome: str):
    period = now().strftime("%Y-%m")
    col = {"success": "successful", "failure": "failed", "replay": "replays"}[outcome]
    conn.execute("INSERT INTO meter (workspace_id, period) VALUES (?,?) ON CONFLICT (workspace_id, period) DO NOTHING", (workspace_id, period))
    conn.execute(f"UPDATE meter SET {col}={col}+1 WHERE workspace_id=? AND period=?", (workspace_id, period))


def quota(db, workspace_id: str) -> dict:
    period = now().strftime("%Y-%m")
    row = db.one("SELECT * FROM meter WHERE workspace_id=? AND period=?", (workspace_id, period))
    used = row["successful"] if row else 0
    return {"period": period, "billable_successful": used, "quota": DEV_PILOT_QUOTA, "remaining": max(0, DEV_PILOT_QUOTA - used),
            "not_billed_failures": row["failed"] if row else 0, "not_billed_replays": row["replays"] if row else 0}


def metric(conn, workspace_id: str, product: str, name: str, value: dict) -> str:
    name = METRIC_ALIASES.get(name, name)
    if name not in METRIC_NAMES:
        raise ValueError(f"unknown metric {name}")
    if name == "saving":
        check_saving(value)
    if name == "revenue":
        for k in ("revenue_minor", "fee_minor"):
            if not isinstance(value.get(k), int) or value[k] < 0:
                raise ValueError(f"revenue needs a non-negative integer {k}")
    mid = new_id("met")
    conn.execute("INSERT INTO metrics VALUES (?,?,?,?,?,?)",
                 (mid, workspace_id, product, name, json.dumps(value, sort_keys=True), now_iso()))
    return mid


def record_metric(conn_or_db, workspace_id: str, product: str, kind: str, value: dict | None = None,
                  result_id: str | None = None) -> str:
    """Record one product metric. The API products call (plan p.11).

    kind: "completion" (or "task_completed"), "next_use", "payment", "refund", "saving" or "revenue".
    value: a dict of details (amount_minor and currency for payment and refund; the saving rules for saving;
           revenue_minor and fee_minor, both integers, for sandbox revenue). result_id, when given, is stored in it.
    conn_or_db: an open connection inside a transaction (e.g. in a ctx.after callback) or the Database.
    Returns the metric id. Inside a product handler, ctx.metric(kind, value) does the same in the result's transaction.
    """
    value = dict(value or {})
    if result_id:
        value["result_id"] = result_id
    if hasattr(conn_or_db, "tx"):
        with conn_or_db.tx() as c:
            return metric(c, workspace_id, product, kind, value)
    return metric(conn_or_db, workspace_id, product, kind, value)


def check_saving(value: dict):
    """A saving must be traceable. List price, rejected quotes and potential losses never count."""
    basis = value.get("basis")
    if basis not in SAVING_BASES:
        raise SavingError("saving basis must be a same-spec price difference or a user-confirmed refund")
    if basis == "same_spec_price_difference":
        need = ("initial_quote_id", "final_quote_id", "same_spec", "same_fee_basis", "initial_total_minor", "final_total_minor")
        gaps = [k for k in need if k not in value]
        if gaps:
            raise SavingError(f"missing {', '.join(gaps)}")
        if not (value["same_spec"] and value["same_fee_basis"]):
            raise SavingError("quotes differ in spec or fee basis; no saving counted")
        if value.get("initial_status") in ("rejected", "expired", "list_price"):
            raise SavingError("a rejected or expired quote or a list price is not a valid starting point")
    if basis == "user_confirmed_refund" and not value.get("user_confirmed"):
        raise SavingError("refund savings need the user's confirmation of the amount received")


def contribution(revenue_minor: int, payment_fees_minor: int, model_and_recognition_minor: int,
                 data_upkeep_share_minor: int, notification_and_support_minor: int) -> int:
    """Contribution per transaction (plan p.11), in minor units."""
    return revenue_minor - payment_fees_minor - model_and_recognition_minor - data_upkeep_share_minor - notification_and_support_minor


def metrics_report(db, product: str | None = None, workspace_id: str | None = None) -> dict:
    """Per product: how many completions, next uses, payments and refunds were recorded (counts, plus amounts)."""
    conds, args = [], []
    if product:
        conds.append("product=?")
        args.append(product)
    if workspace_id:
        conds.append("workspace_id=?")
        args.append(workspace_id)
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    out: dict = {}
    for r in db.query(f"SELECT product, name, value_json FROM metrics {where} ORDER BY product, name, metric_id", tuple(args)):
        row = out.setdefault(r["product"], {k: 0 for k in ("completion", "next_use", "payment", "refund")})
        key = REPORT_NAMES.get(r["name"], r["name"])
        row[key] = row.get(key, 0) + 1
        v = json.loads(r["value_json"])
        if key in ("payment", "refund", "saving") and isinstance(v.get("amount_minor"), int):
            row[key + "_amount_minor"] = row.get(key + "_amount_minor", 0) + v["amount_minor"]
    return out


MODEL_KINDS = ("model", "recognition", "retry")
UPKEEP_KINDS = ("storage",)
NOTIFY_SUPPORT_KINDS = ("notification", "human_review")


def contribution_report(db, workspace_id: str | None = None) -> dict:
    """Contribution per transaction (plan p.11) computed from recorded rows, in millionths of a dollar.

    A transaction is one recorded sandbox revenue row (metric "revenue": revenue_minor, fee_minor). Its costs are the
    costs recorded for the same workspace in the same month (model and recognition including retries; data upkeep
    = storage; notification and support = notifications and human review), split evenly over that month's
    transactions of the workspace. Months with costs but no revenue are listed as unrecovered cost.
    """
    where, args = ("AND workspace_id=?", (workspace_id,)) if workspace_id else ("", ())
    groups: dict = {}
    for r in db.query(f"SELECT workspace_id, value_json, created_at FROM metrics WHERE name='revenue' {where} ORDER BY created_at, metric_id", args):
        v = json.loads(r["value_json"])
        g = groups.setdefault((r["workspace_id"], r["created_at"][:7]), {"transactions": 0, "revenue_minor": 0, "fee_minor": 0,
                                                                         "plans": [], "sandbox": True})
        g["transactions"] += 1
        g["revenue_minor"] += v["revenue_minor"]
        g["fee_minor"] += v["fee_minor"]
        g["plans"].append(v.get("plan"))
        g["sandbox"] = g["sandbox"] and bool(v.get("sandbox", True))
    cost_rows = db.query(f"SELECT workspace_id, substr(created_at,1,7) AS month, kind, SUM(usd_micros) m FROM costs WHERE 1=1 {where} "
                         "GROUP BY workspace_id, month, kind", args)
    costs: dict = {}
    for r in cost_rows:
        costs.setdefault((r["workspace_id"], r["month"]), {})[r["kind"]] = r["m"]
    rows, total_tx, total_contrib, unrecovered = [], 0, 0, 0
    for key in sorted(set(groups) | set(costs)):
        c = costs.get(key, {})
        model = sum(c.get(k, 0) for k in MODEL_KINDS)
        upkeep = sum(c.get(k, 0) for k in UPKEEP_KINDS)
        notify = sum(c.get(k, 0) for k in NOTIFY_SUPPORT_KINDS)
        g = groups.get(key)
        if g is None:
            unrecovered += model + upkeep + notify
            continue
        contrib = contribution(g["revenue_minor"] * 10000, g["fee_minor"] * 10000, model, upkeep, notify)
        n = g["transactions"]
        rows.append({"workspace_id": key[0], "month": key[1], "transactions": n, "plans": g["plans"], "sandbox": g["sandbox"],
                     "revenue_usd_micros": g["revenue_minor"] * 10000, "fees_usd_micros": g["fee_minor"] * 10000,
                     "model_and_recognition_usd_micros": model, "data_upkeep_usd_micros": upkeep,
                     "notification_and_support_usd_micros": notify, "contribution_usd_micros": contrib,
                     "contribution_per_transaction_usd_micros": contrib // n})
        total_tx += n
        total_contrib += contrib
    return {"transactions": total_tx, "rows": rows, "contribution_usd_micros": total_contrib,
            "contribution_per_transaction_usd_micros": (total_contrib // total_tx) if total_tx else None,
            "unrecovered_cost_usd_micros": unrecovered,
            "note": ("computed from recorded sandbox revenue, simulated fees and recorded per-result costs; no real payment is taken "
                     "and unit costs are placeholders for the simulated stand-ins" if total_tx else
                     "not measured: no revenue has been recorded (this build takes no payment)")}
