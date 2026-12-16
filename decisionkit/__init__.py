"""Haggle: one decision tool with its own evidence record; the other four tools are their own repositories."""

import re

__version__ = "0.1.0"
PRODUCTS = ("haggle",)
TITLE = "Haggle"

# Where each tool lives. Each tool has its own repository; tools that are not installed here are reached by a
# hand-off file (core/handoff_file.py) and the router points to their repository.
PEERS = {
    "haggle": {"title": "Haggle", "repo": "tony-workbench/haggle", "url": "https://github.com/tony-workbench/haggle"},
    "fineprint": {"title": "Fine Print", "repo": "tony-workbench/fine-print", "url": "https://github.com/tony-workbench/fine-print"},
    "policybook": {"title": "Store Policy Book", "repo": "tony-workbench/store-policy-book",
                   "url": "https://github.com/tony-workbench/store-policy-book"},
    "returnby": {"title": "Return By", "repo": "tony-workbench/return-by", "url": "https://github.com/tony-workbench/return-by"},
    "recallcheck": {"title": "Recall Check", "repo": "tony-workbench/recall-check", "url": "https://github.com/tony-workbench/recall-check"},
}
TOOLKIT = {"title": "Consumer Decision Toolkit (all five together)", "repo": "tony-workbench/consumer-decision-toolkit",
           "url": "https://github.com/tony-workbench/consumer-decision-toolkit"}


# What each tool simulates locally (the model is simulated in every tool). Pages, the status call and the demo
# case name only the parts of the tools installed here.
SIMULATED = {
    "haggle": ["payments (sandbox, no real money)", "scam and source checks (local stand-ins)"],
}


def simulated_parts(products=None) -> list:
    """The simulated parts of the given tools (default: the tools installed here), model first, no repeats."""
    parts = ["model (SimModel)"]
    for p in (PRODUCTS if products is None else products):
        for x in SIMULATED.get(p, []):
            if x not in parts:
                parts.append(x)
    return parts + ["notifications (in-app)"]


def simulated_sentence(products=None) -> str:
    """One sentence for the demo and the agent manifest, e.g. "The model and text recognition ... are simulated"."""
    names = [re.sub(r" \(.*\)$", "", x) for x in simulated_parts(products)]
    names[0] = "the model"
    text = ", ".join(names[:-1]) + " and " + names[-1]
    return text[0].upper() + text[1:] + " are simulated locally."


def installed(product: str) -> bool:
    return product in PRODUCTS
