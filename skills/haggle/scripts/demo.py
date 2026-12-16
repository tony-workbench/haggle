"""The plan's quote simulation: cap $30.00, list $24.00 + required service fee $6.00 + shipping $3.00."""
from __future__ import annotations

import sys

from _client import brief, client, emit

if __name__ == "__main__":
    from decisionkit.haggle import samples
    out = brief(client().evaluate_quote(samples.evaluate_payload(1)))
    emit(out)
    sys.exit(0 if out["status"] == "blocked" and out["total"]["minor"] == 3300 else 1)
