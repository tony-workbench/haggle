"""Evaluate one quote against a purchase order and print structured JSON.

Usage: evaluate_quote.py FILE.json | - | --sample N
"""
from __future__ import annotations

import argparse
import json
import sys

from _client import brief, client, emit


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Evaluate a seller quote (Haggle)")
    ap.add_argument("file", nargs="?", help="JSON with purchase_order (or po_id) and quote; '-' reads stdin")
    ap.add_argument("--sample", type=int, choices=(1, 2, 3), help="use a fictional sample quote version")
    a = ap.parse_args(argv)
    if a.sample:
        from decisionkit.haggle import samples
        payload = samples.evaluate_payload(a.sample)
    elif a.file:
        payload = json.load(sys.stdin if a.file == "-" else open(a.file))
    else:
        ap.error("give a file, '-' or --sample")
    emit(brief(client().evaluate_quote(payload)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
