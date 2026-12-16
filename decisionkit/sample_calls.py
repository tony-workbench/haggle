"""Two saving calls per tool, with fictional sample inputs. The shared platform tests and the user-exit drill use them
so the same checks run in the toolkit (all five tools) and in each single-tool repository."""
from decisionkit import PRODUCTS

SAMPLES = {
    "fineprint": [("POST", "/clauses/review", {"sample": "gym"}, "review_clauses"),
                  ("POST", "/clauses/review", {"sample": "page4-demo"}, "review_clauses")],
    "haggle": [("POST", "/quotes/evaluate", {"sample": "over_budget_33"}, "evaluate_quote"),
               ("POST", "/quotes/evaluate", {"sample": "counter_29"}, "evaluate_quote")],
    "policybook": [("POST", "/policies/seller-note", {"sample": "loop-15-days"}, "apply_seller_note"),
                   ("POST", "/policies/seller-note", {"sample": "loop-30-days"}, "apply_seller_note")],
    "returnby": [("POST", "/returns/resolve", {"sample": "can-i-return"}, "resolve_returns"),
                 ("POST", "/returns/resolve", {"sample": "can-i-return", "remind": False}, "resolve_returns")],
    "recallcheck": [("POST", "/recalls/sample", {"name": "missing-number"}, "run_recall_sample"),
                    ("POST", "/recalls/sample", {"name": "missing-number-retake"}, "run_recall_sample")],
}


def request(product: str, n: int = 0):
    """(method, path, payload, purpose) of the n-th sample call of `product`."""
    method, path, payload, purpose = SAMPLES[product][n % 2]
    return method, path, dict(payload), purpose


def installed_requests():
    return [(p,) + request(p, n) for p in PRODUCTS for n in (0, 1)]
