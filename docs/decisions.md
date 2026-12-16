# Decisions

Choices made while building from the plan, with the reason for each. Dated 2026-12-13.

## Five repositories, one per tool

The plan asks for five separately deliverable products that can still carry one purchase from quote to after-sale (p.1). They were first built together in one repository; the owner then asked for one repository per tool. This repository holds Haggle, its pages, data, evaluation and evidence, and a copy of the shared `core/` and `shared/` packages. The other tools are not imported or vendored. What crossed between tools in process now crosses as a hand-off file that the user downloads and opens again in the next tool, saying yes in both places, so the plan's rule that fields move only after confirmation still holds and nothing of the five-tool path is lost. The case A files are committed in `handoffs/` so each repository checks its own output and input byte for byte without the others present. Tests that need two tools side by side are skipped here (they run in the five-tool repository).

## Local stand-ins for everything that needs a key, an account or the network

| Plan asks for | Here | Why |
|---|---|---|
| A language model | `decisionkit/core/simmodel.py`, seeded, with injectable errors | No API key; the program checks every model proposal anyway |
| PostgreSQL, object storage, a queue | SQLite, a blob folder, an outbox table | Nothing to install |
| Payments | A sandbox ledger | Real money needs its own review |
| Scam and source checks for sellers | Local stand-ins with fictional answers | No accounts with outside check services |
| Email, push, webhooks | A local outbox and local receivers | No accounts |

Every stand-in is labelled "simulated" in the evidence it produces, and `python3 -m decisionkit validate` fails an evidence file that does not say whether the model was simulated.

## Numbers

The plan says its scenarios, prices, sample counts and thresholds are examples or targets. Every number this repository shows comes from a stored run that the validator checks, and published evidence is byte-reproducible (no timings, generated ids or timestamps). A target that is not met is reported with its misses, never gated away silently.

## Fine Print evaluation sets

The synthetic planted set was used while writing the rules, so a separate held-out set was written afterwards and 20 real public agreements (Common Paper, CC BY 4.0, unmodified, with attribution and hashes) were labelled by one annotator. Both are reported, not gated: their results are well below the synthetic set's, and that gap is the honest state of the rules.

## Owner rules over the generic checklist

Where the repository owner's own rules differ from the generic GitHub checklist (`docs/plugin-check.md`), the owner's rules win:

- one commit on `main`, kept at one commit by amending and force-pushing after each round;
- a one-sentence commit message, files staged by explicit path;
- English only in code, pages and docs; no event names;
- MIT license (same as the owner's other public projects).

## Fictional data

All stores, sellers and products are fictional and use `.example` domains, so no real business is described or rated. The only real documents are the 20 public agreements above.
