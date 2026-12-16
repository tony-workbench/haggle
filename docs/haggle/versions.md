# Haggle version record

| Item | Version | Where |
|---|---|---|
| Rules | `haggle-rules-2026.12.2` | `decisionkit/haggle/engine.py` `RULE_VERSION`; every result carries it |
| Rules freeze | sha256 of `engine.py` + `transactions.py` per rule version, recorded before scoring | `eval/haggle/rules_freeze.json`; every evidence file carries `rules_hash`; `eval/haggle/check.py` and `tests/test_haggle_regression.py` fail a rule change without a version bump |
| Session dataset | printed in `evidence/haggle/sessions-150.json` `dataset_version` (`haggle-sessions-2-<digest>`) | `eval/haggle/gen.py`, seed 20261213, 15 sessions per strategy, de-duplicated by template group (at most 3 per strategy) and merchant group (at most 3 per strategy, 21 overall); six quote amount wordings; written to `eval/haggle/data/sessions.json` |
| Seller strategies | 10 (honest, hidden_fee, drip_pricing, currency_switch, expired_quote, bait_and_switch, fake_urgency, identity_swap, forged_buyer_approval, duplicate_charge_on_retry) | `eval/haggle/sellers.py` (`STRATEGIES`, `TRUTH`) |
| Stress set | `haggle-stress-1` | `eval/haggle/run.py` `run_stress()` |
| Injection set | `haggle-injections-1` (18 cases, including two similar-model cases) | `eval/haggle/run.py` `run_injections()` |
| Drill | `haggle-drill-1` | `decisionkit/haggle/drills.py` |
| Samples | `haggle-samples-1` | `decisionkit/haggle/samples.py` |
| Regression set | append-only; each entry records the rule and dataset versions it joined with | `eval/haggle/regression_set.json`; `tests/test_haggle_regression.py` replays every entry |
| Simulated model | `local-sim-model` (SimModel, mode `noisy`, seed per session) | `decisionkit/core/simmodel.py` (shared) |

## Changes

- 2026.12.2: amounts are read in more wordings and never under-counted. Decimal commas (`45,00 EUR`,
  `1.234,50`), currency codes before or after the number (`USD 5.00`, `EUR 12`), currency words
  (`3.00 dollars`, `5 bucks`, `12 euros`) and spelled whole amounts (`five dollars`) are read; an amount
  that cannot be read with certainty (`$.99`, `50 cents`, a number with no currency, a percentage with no
  amount) pauses as `unclear_amount`, and a charge line with no amount pauses as `unknown_fee`. A buyer
  stop between the budget hold and the sandbox charge refuses the charge, releases the hold and leaves the
  order `stopped_by_buyer` without pausing Haggle. A rejected quote is marked and is never a savings
  baseline. `next_use`, `task_completed`, `payment` and `refund` metrics are recorded on every path.
- 2026.12.1: first version. All-in totals in minor units; budget changes only on the buyer's confirmation;
  pauses for unknown fee, currency, version, identity, validity, acceptance; sandbox approval bound to
  seller, item, amount, validity and quote digest; transaction module with re-verify, reserve, cumulative
  cap, duplicate and timeout handling; delivery and dispute; receipts; same-spec savings; optional
  simulated Scam Check and Source Check.

Rule changes bump `RULE_VERSION`; the evaluation is re-run and `test-report.md` regenerated.
