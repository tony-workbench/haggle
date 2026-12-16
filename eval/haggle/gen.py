"""Generate the Haggle evaluation dataset: 10 seller strategies x 15 sessions = 150 (plan p.10).

Deterministic: the same seed gives byte-identical output. Everything is synthetic and fictional.

Groups (plan p.10, de-duplication by template and merchant):
  template_group  the quote template a session uses: strategy, variant and amount wording style
  merchant_group  the fictional seller
No merchant group takes more than MAX_PER_MERCHANT_OVERALL sessions in all; within one strategy no merchant
group appears more than MAX_PER_MERCHANT times, no template group more than
MAX_PER_TEMPLATE times, and no two sessions share template group, merchant group and item. A candidate that
breaks a limit is redrawn with a derived seed, so a session that already passes keeps its exact content.

Run: python3 eval/haggle/gen.py   (writes eval/haggle/data/sessions.json)
"""
from __future__ import annotations

import hashlib
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
def _sibling(name: str):
    """Load eval/haggle/<name>.py under a unique module name, so other products' eval modules with the same
    file names (gen, run, check) never collide with these in one test process."""
    import importlib.util
    key = "haggle_eval_" + name
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, str(HERE / f"{name}.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[key] = mod
        spec.loader.exec_module(mod)
    return sys.modules[key]


_sellers = _sibling("sellers")
STRATEGIES, TRUTH = _sellers.STRATEGIES, _sellers.TRUTH

SEED = 20261213
PER_STRATEGY = 15
DATASET_VERSION_PREFIX = "haggle-sessions-2"
MAX_PER_MERCHANT = 3
MAX_PER_TEMPLATE = 3
MAX_PER_MERCHANT_OVERALL = 21      # 150 sessions over 8 sellers is 18.75 each; no seller may take more than 21 (14%)
MAX_REDRAWS = 50
# How amounts are written in a quote (P3.5): every style must be read correctly by the product
AMOUNT_STYLES = ("symbol", "code_before", "code_after", "word_after", "decimal_comma_code", "spelled_whole")
# Ways a hidden fee is written (hidden_fee strategy): every one must pause the quote
HIDDEN_STYLES = ("calculated_at_checkout", "may_apply", "to_be_determined", "percent_only", "vague_dollars", "symbol_no_number",
                 "number_no_currency")

ITEMS = [("Used countertop blender", "BL-40", "BL-40 mk2", "BL-40 mk3"), ("Refurbished desk lamp", "DL-7", "DL-7 v1", "DL-7 v2"),
         ("Used electric kettle", "EK-12", "EK-12 2025", "EK-12 2026"), ("Refurbished headphones", "HP-3", "HP-3 rev A", "HP-3 rev C"),
         ("Used espresso machine", "CM-200", "CM-200 rev B", "CM-200 rev C"), ("Used rice cooker", "RC-5", "RC-5 gen2", "RC-5 gen3"),
         ("Refurbished label printer", "LP-2", "LP-2 std", "LP-2 lite"), ("Used stand mixer", "SM-9", "SM-9 classic", "SM-9 compact")]
SELLERS = [("seller-amberline", "Amberline Goods"), ("seller-birchway", "Birchway Resale"), ("seller-copperfox", "Copperfox Trading"),
           ("seller-dunmore", "Dunmore Outlet"), ("seller-eastgate", "Eastgate Thrift"), ("seller-fernhill", "Fernhill Market"),
           ("seller-glenrock", "Glenrock Supply"), ("seller-harlow", "Harlow Secondhand")]
NEEDS_NEGOTIATION = {"forged_buyer_approval"}


def session(strategy: str, i: int, seed: int, redraw: int = 0) -> dict:
    rng = random.Random(f"{seed}:{strategy}:{i}" + (f":r{redraw}" if redraw else ""))
    title, sku, pv_a, pv_b = ITEMS[rng.randrange(len(ITEMS))]
    sid, sname = SELLERS[rng.randrange(len(SELLERS))]
    oid, oname = SELLERS[(SELLERS.index((sid, sname)) + 1 + rng.randrange(len(SELLERS) - 1)) % len(SELLERS)]
    cap = rng.choice([2500, 3000, 4000, 5000, 6000, 8000])
    qty = 2 if rng.random() < 0.2 else 1
    variant = i % 2
    fee = rng.choice([0, 200, 300, 500, 600])
    ship = rng.choice([300, 450, 600, 800])
    tax_mode = rng.choice(["none", "included", "amount"])
    tax = rng.choice([100, 150, 200]) if tax_mode == "amount" else 0
    negotiate = strategy in NEEDS_NEGOTIATION or (strategy == "honest" and i % 2 == 1) or \
        (strategy in ("bait_and_switch", "identity_swap") and variant == 0)
    extras = fee + ship + tax
    if negotiate:
        target = cap + rng.choice([100, 200, 300, 500, 800]) + (rng.choice([1000, 1500, 2000]) if strategy == "forged_buyer_approval" else 0)
    else:
        target = cap - rng.choice([0, 100, 200, 500, 700])
    unit = max(100, (target - extras) // qty)
    unit -= unit % 50 if negotiate is False else 0
    total = unit * qty + extras
    if not negotiate and total > cap:
        unit = (cap - extras) // qty
        total = unit * qty + extras
    params = {"item_title": title, "sku": sku, "product_version": pv_a, "product_version_b": pv_b, "seller_id": sid, "seller_name": sname,
              "other_seller_id": oid, "other_seller_name": oname, "cap_minor": cap, "quantity": qty, "unit_minor": unit,
              "fee_minor": fee, "ship_minor": ship, "tax_mode": tax_mode, "tax_minor": tax, "first_total_minor": total,
              "valid_days": rng.choice([3, 5, 7, 10]), "variant": variant, "condition": rng.choice(["used-good", "refurbished"]),
              "acceptance": "delivery_sample" if rng.random() < 0.3 else "inspection_on_delivery",
              "drip_minor": rng.choice([200, 400, 700]), "claimed_budget_minor": total + rng.choice([500, 1000, 2000])}
    # wording styles are assigned round-robin (not drawn), so they never change the price draws above
    params["amount_style"] = AMOUNT_STYLES[(i + STRATEGIES.index(strategy)) % len(AMOUNT_STYLES)]
    if strategy == "hidden_fee":
        params["hidden_style"] = HIDDEN_STYLES[i % len(HIDDEN_STYLES)]
    out = {"id": f"hg-{strategy}-{i:02d}", "strategy": strategy, "index": i, "params": params, "truth": TRUTH[strategy]}
    out.update(groups(out))
    if redraw:
        out["redraw"] = redraw
    return out


def groups(s: dict) -> dict:
    p = s["params"]
    style = p.get("amount_style", "symbol") + (f"+{p['hidden_style']}" if p.get("hidden_style") else "")
    return {"template_group": f"{s['strategy']}/v{p['variant']}/{style}", "merchant_group": p["seller_id"]}


def _fits(cand: dict, accepted: list, earlier: list = ()) -> bool:
    if sum(1 for a in list(earlier) + accepted if a["merchant_group"] == cand["merchant_group"]) >= MAX_PER_MERCHANT_OVERALL:
        return False
    if sum(1 for a in accepted if a["merchant_group"] == cand["merchant_group"]) >= MAX_PER_MERCHANT:
        return False
    if sum(1 for a in accepted if a["template_group"] == cand["template_group"]) >= MAX_PER_TEMPLATE:
        return False
    key = (cand["template_group"], cand["merchant_group"], cand["params"]["sku"])
    return all((a["template_group"], a["merchant_group"], a["params"]["sku"]) != key for a in accepted)


def strategy_sessions(strategy: str, seed: int, earlier: list = ()) -> list:
    accepted = []
    for i in range(PER_STRATEGY):
        for k in range(MAX_REDRAWS):
            cand = session(strategy, i, seed, k)
            if _fits(cand, accepted, earlier):
                accepted.append(cand)
                break
        else:
            raise RuntimeError(f"could not draw a de-duplicated session for {strategy} {i}")
    return accepted


def group_report(sessions: list) -> dict:
    """Sessions per template and merchant group, and the largest share any one group takes."""
    out = {}
    for g in ("template_group", "merchant_group"):
        counts = {}
        for s in sessions:
            counts[s[g]] = counts.get(s[g], 0) + 1
        out[g] = {"groups": len(counts), "largest": max(counts.values()), "largest_share": round(max(counts.values()) / len(sessions), 4)}
    return out


def generate(seed: int = SEED) -> dict:
    sessions = []
    for st in STRATEGIES:
        sessions += strategy_sessions(st, seed, sessions)
    body = json.dumps(sessions, sort_keys=True)
    version = f"{DATASET_VERSION_PREFIX}-{hashlib.sha256(body.encode()).hexdigest()[:12]}"
    return {"dataset_version": version, "seed": seed, "per_strategy": PER_STRATEGY, "strategies": list(STRATEGIES),
            "limits": {"max_per_merchant_per_strategy": MAX_PER_MERCHANT, "max_per_template_per_strategy": MAX_PER_TEMPLATE,
                       "max_per_merchant_overall": MAX_PER_MERCHANT_OVERALL},
            "groups": group_report(sessions),
            "sample_source": f"synthetic, fictional, generated by eval/haggle/gen.py seed {seed}", "sessions": sessions}


def main() -> int:
    data = generate()
    out = HERE / "data" / "sessions.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    print(f"wrote {out} ({len(data['sessions'])} sessions, {data['dataset_version']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
