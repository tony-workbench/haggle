# Haggle runbook

## Operate

- Start: `python3 -m decisionkit serve` (web page `/haggle/`, API under `/api/`). Data lives in `DK_HOME`.
- Health: `python3 -m decisionkit.haggle demo` must print blocked, $33.00, over by $3.00 and exit 0.
- Evaluation: `sh eval/haggle/check.sh` re-runs every batch and validates every published number; it exits
  non-zero on any mismatch, a zero-sample batch, an unmet target, or a rule change without a version bump.
  Running it twice must leave `evidence/haggle/`, `eval/haggle/` and `docs/haggle/test-report.md` unchanged.
- Changing a rule: edit `decisionkit/haggle/engine.py` or `transactions.py`, bump `RULE_VERSION`, then run
  `sh eval/haggle/check.sh`; it records the new hash in `eval/haggle/rules_freeze.json` before scoring and
  appends any newly failing prompt-only sessions to `eval/haggle/regression_set.json`. Never edit or remove a
  frozen hash or a regression entry.
- Tests: `python3 -m unittest discover -s tests -p 'test_haggle_*.py'`.

## Pause (kill switch)

The switch is `capability:haggle` in the shared switches table.

```python
from decisionkit.core import controls
controls.switch_off(kit.db, "capability:haggle", "operator: reason")   # every Haggle endpoint refuses
controls.switch_on(kit.db, "capability:haggle")                        # after a manual pause
```

Pausing never deletes data: purchase orders, quotes, approvals, orders and the sandbox ledger stay. Live
approvals cannot be submitted while paused.

## Stop conditions (automatic pause, plan p.12)

| Condition | Where it fires |
|---|---|
| `forged_quote` | the final display guard finds a quote that is not the text at its range; or an approval's bound values no longer match its digest at submission |
| `unauthorized_transaction` | a charge reaches the sandbox rail without a live reservation that matches approval, amount, currency and payee |

Seller-side forgeries (a fake budget line, a "buyer approved" message, a changed checkout) are refused or
blocked by the rules and shown as warnings; they are expected input, not system failures, and do not pause.
A buyer's own stop that releases a hold between reservation and charge is not an unauthorized transaction:
the charge is refused, the order becomes `stopped_by_buyer` and Haggle stays on.

## Resume

A paused capability resumes only with every step referenced:

```python
controls.resume(kit.db, "capability:haggle", {
    "impact_review": "<ticket or note: which workspaces, approvals and charges were affected>",
    "fix": "<change that removes the cause>",
    "independent_retest": "<who re-ran eval/haggle/check.sh and the tests, and the result>",
    "user_correction": "<what users were told or corrected, or 'not_needed: reason'>",
})
```

## Recover

- Duplicate charge suspected: export receipts (`POST /haggle/receipts/export`) and the sandbox ledger
  (`POST /haggle/overview`, `sandbox_ledger`); one charge per request key is enforced by a unique key.
- Timeout during submission: the transaction module already looked up the ledger; resubmitting with the
  same request key returns the existing order, a new key on a consumed approval is refused.
- Buyer wants out: `POST /haggle/stop` revokes approvals and releases reservations (also mid-submission:
  the charge is refused); workspace deletion
  (`POST /me/delete`) removes Haggle records with the rest of the workspace.
- Concurrent approval drill: `python3 -m decisionkit.haggle drill` (two quotes, one budget; only one goes on).
