# Plan verification

One row per plan item in `docs/checklist.md` (52 items: page 3, Haggle, and the shared pages 1, 2 and 8 to 13), each checked against the code in this repository.
Statuses:

- **Met**: built, and checked here by reading the code and running the tests or commands named in the row.
- **Simulated**: built and tested against a local stand-in, because the real service needs a key, an account, network
  access, real people or real stores.
- **Not doable here**: the part that is left needs something this environment cannot provide (the reason is given).
- **In another repository**: the item belongs to another of the five tools and is checked in that tool's repository;
  the row says which and how this repository handles its side.
- **Gap**: not met by the current code; the row says what is missing.

Date checked: 2026-12-14.

The plan's numbers are targets, not results. Every measured number below is copied from `evidence/haggle/claims.json` (and the evidence file it points to); where a measured result falls short of a plan target, the row says so.

How it was checked: `./verify.sh` on a fresh copy of this repository (six steps: 214 tests, `eval/haggle/check.sh` rerun with the result compared byte for byte against the committed evidence, `python3 -m decisionkit validate` (20 claims, 6 evidence files, 0 marked doc lines in `docs/haggle/*.md`, 5 markers in `README.md`), the demo, the drills that apply, and an English-only scan), on Python 3.13 and on Python 3.9. Pages in a browser: `scripts/screens.py` opens all 8 pages of this repository at a 1440 x 900 page with the rules listed in the README; the cloud dry run (`tests/mac_dry_run.py`, see `evidence/mac-dry-run.json`) runs `run_on_mac.sh` against a stand-in browser and puts back every kind of fault the earlier real-browser rounds found. Real Chrome on the Mac: round 5 (2026-12-14) passed and the repository was made public after it. Round 6 (2026-12-14) failed one page, the over-budget sample, whose price-lines table broke short cells over two lines; that table and the page check were changed after it, the cloud dry run shows the old table fails, and round 7 (2026-12-16) passed all 8 pages, with each picture looked at.

Page 3 rows are carried over from the five-tool repository, where they were checked on the same code; their tests are in this repository and run in step 1.

**Counts: Met 32, Simulated 15, Not doable here 2, In another repository 3, Gap 0.**

## Page 1 · Portfolio

| ID | Status | Where built | How checked |
|---|---|---|---|
| P1.1 | Met | `decisionkit/haggle/` (`service.py`, `cli.py`, `__main__.py`), page `site/haggle/`, `skills/haggle/SKILL.md`; the other four tools are their own repositories | `python3 -m decisionkit.haggle demo` exits 0 and `test_haggle_service` passes (step 1 of `./verify.sh`); the four other tools are checked in their repositories. |
| P1.2 | Met | `decisionkit/cases.py:case_a`; `core/dossier.py` hand-offs; `core/handoff_file.py`; committed files in `handoffs/`; `site/dossier/` download and open | The five-tool path runs across five repositories through hand-off files: `test_integration.LinkedCases.test_case_a_five_handoffs` checks the part this tool does, that its written files equal the committed ones and that the files it reads are taken; `test_handoff_file` checks export, import, digest and the second yes. |
| P1.3 | Met | Case A step 01 in `decisionkit/cases.py` | `python3 -m decisionkit.cases` prints step 01; the other steps run in their own repositories from the committed hand-off files. |
| P1.4 | Met | Haggle: deal terms, approval and reject reason | `test_haggle_service` passes. |
| P1.5 | Met | `site/assets/app.js` (`PRODUCTS`, `header()`), called by every page | Every page script calls `header(...)`; the header names this tool and links the other four to their repositories. |
| P1.6 | Met | This repository holds only Haggle plus the shared `core/` and `shared/` packages | `./verify.sh` passes on a fresh copy with no other tool present; `python3 -m decisionkit.haggle demo` exits 0. |
| P1.7 | Met | Footer and `site/status.html` list simulated parts; `decisionkit/validate.py` ties claims to evidence | `test_server` passes; every evidence file names its simulated model and sample source; `python3 -m decisionkit validate` passes. |

## Page 2 · User experience

| ID | Status | Where built | How checked |
|---|---|---|---|
| P2.1 | Met | `site/index.html` ("What do you have?", Take a photo, Choose a file, Paste text), `server.py`, `router.py` | `test_core.Routing` passes; recognition is the simulated `simocr`; input for another tool is routed to that tool's repository (`installed: false`). |
| P2.2 | Met | `core/accounts.py`, `POST /session/open`, `/session/trial` | `test_platform_accounts.DeviceSyncHttp` and `test_core.Workspaces` pass; an anonymous call returns the full result and asks for sign-in only to save. |
| P2.3 | Met | `router.py` and the page hand-off through `sessionStorage` | `test_core.Routing` passes; a route to a tool that is not installed returns its repository address. |
| P2.4 | Met | `site/index.html` ("To handle today", "Already handled"), `core/reminders.py` | `test_core.Jobs` and `test_haggle_service` pass. |
| P2.5 | Met | `core/dossier.py`, `site/dossier/` (attach a saved result, download and open hand-off files) | `test_core.Handoffs` and `test_handoff_file.RoundTrip` pass. |
| P2.6 | Met | `core/dossier.py` (`HANDOFF_FIELDS`, propose, accept), `core/handoff_file.py` (import asks again) | `test_core.Handoffs` and `test_handoff_file.Import` pass: only listed fields, only after yes, declined files pass nothing, changed files refused. |
| P2.7 | Met | `site/assets/app.css` (mobile first, wider grids from 900 px), exports of the tool's results | `scripts/screens.py` rules and `tests/test_screens_layout.py`; the cloud dry run checks every page at 1440 x 900 with a stand-in browser. |
| P2.8 | Met | Badges carry text (`app.js` `badge()`), `:focus-visible`, skip link, `.sr-file` inputs | `tests/test_site_style.py` passes. |
| P2.9 | Met | `site/assets/app.js` `drafts`, bound on home and the tool's page | `tests/test_site_style.py` passes; the error text says the draft is kept. |
| P2.10 | Met | `core/kit.py:Toolkit.correct`; change list on the tool's page | `test_haggle_service` correction tests pass. |

## Page 3 · Haggle

| ID | Status | Where built | How checked |
|---|---|---|---|
| P3.1 | Met | `site/haggle/index.html` (three panels: need, seller quote, verifiable deal terms), `haggle/service.py:_deal_terms` | `test_haggle_service.Envelope.test_demo_result_envelope` OK; page HTML read. Mac round 2's picture showed the word "null" under the over-budget result (an empty reason list appended as text); fixed, and the page self-check now fails a stray "null". Round 3's pictures showed it right, and round 4's automated page check in real Chrome passed it. |
| P3.2 | Met | `haggle/samples.py`, `engine.evaluate`/`summary`, budget confirmation in `service.upsert_po` and the page dialog | `test_haggle_engine.Demo`, `test_haggle_service.Budget` (5 tests incl. confirmation inside the quote ignored) OK; claims haggle#0-#5. |
| P3.3 | Met | `engine.normalize_po`, `POST /haggle/orders`, PO versions | `test_haggle_engine.PurchaseOrder` (must-haves separate, advice-only default), `test_haggle_service.test_purchase_order_versions` OK. |
| P3.4 | Simulated | `h_compare` + `engine.rank`; quote versions, validity, seller identity and thread in `haggle/store.py`; `h_verify` (trial call, delivery sample); `seller_claim` evidence | `test_haggle_service.Compare`, `test_seller_claims_marked_separately` OK; 150 sessions against local seller bots (`eval/haggle/sellers.py`). Real sellers need network and accounts. Mac round 2's picture of the three-quote comparison was unreadable (narrow columns, cut-off inputs); now one card per seller with full-width inputs, and the self-check fails cut-off inputs and squeezed text. Round 3's pictures showed it right, and round 4's automated page check in real Chrome passed it. |
| P3.5 | Met | `haggle/engine.py` (`find_amounts`, `parse_number_words`, `_charge_without_amount`, `extract_lines`, `compute_total`), pauses for unknown fee, currency mismatch, version change, unclear identity, no acceptance check | `test_haggle_engine.AmountFormats` (11 tests) and `Pauses` OK. Probe: "45,00 EUR" reads 4500, "USD 5.00", "3.00 dollars", "five dollars", "5 bucks" all read; "Service fee: to be confirmed" goes to unknown fees; "5 dollars and 50 cents" goes to unclear amounts. |
| P3.6 | Simulated | `h_approve`, `engine.approval_binding`/`binding_digest`, `transactions.reverify`/`reserve`/`charge_with_ledger_check`, `SandboxRail` | `test_haggle_transactions.Submit`, `Timeouts` (ledger checked after a timeout, no second charge), `Concurrency` OK; claims haggle#16-#17 (stress 95 of 95, double charge 0). Sandbox ledger stands in for a payment rail. |
| P3.7 | Simulated | `h_delivery` (tracking or dispute, refund needs confirmation), receipt in `transactions.settle`, `engine.saving_value` + `ledger.check_saving` | `test_haggle_transactions.Delivery`, `Receipts`, `Savings` OK. |
| P3.8 | Simulated | `engine.check_proposal` (model only proposes), `transactions` as sole writer of charges (cumulative cap, reservations, duplicates), self-dealing block, `h_stop` | `test_haggle_transactions.BuyerStop.test_stop_between_reservation_and_charge` (buyer stop no longer pauses the capability), `StopConditions`, `test_haggle_engine.test_self_dealing_refused` OK. No real money path exists. |
| P3.9 | Not doable here | Standalone API `POST /quotes/evaluate` and `/haggle/quotes/compare`, app with compare, approval and receipt export (`site/haggle/`), `skills/haggle` | Built parts checked by `test_haggle_transactions.Receipts` and `test_haggle_eval.Entrypoints`. Testing whether buyers pay to skip a round of review needs real buyers and payments (marked not measured in `docs/haggle/README.md`). |

## Page 8 · Linked cases

| ID | Status | Where built | How checked |
|---|---|---|---|
| P8.1 | Met | `decisionkit/cases.py:case_a`, `handoffs/` | `python3 -m decisionkit.cases`: step 01 blocked $33.00, seller $29.00 all-in, budget kept; the quote's fields are written as the hand-off files to Fine Print and Store Policy Book; `test_integration.LinkedCases.test_case_a_five_handoffs` passes. The other steps run in their repositories from the same committed files. The model, the payment sandbox and the scam and source checks are stand-ins inside a fictional case. |
| P8.2 | In another repository | Fine Print (https://github.com/tony-workbench/fine-print) | Case B is a contract on its own; `python3 -m decisionkit.cases` reports it as not this tool's part, with that reason. |
| P8.3 | In another repository | Return By and Recall Check | The interruption case concerns Return By's outage and Recall Check's remedy; `python3 -m decisionkit.cases` reports it as not this tool's part. |

## Page 9 · Engineering

| ID | Status | Where built | How checked |
|---|---|---|---|
| P9.1 | Met | `core/kit.py` (Toolkit, Product, Endpoint), `decisionkit/haggle/`, shared `core/`, outbox worker in `server.py`, `core/db.py` | `docs/architecture.md` read against the code; `test_core` passes. |
| P9.2 | Met | `Toolkit.call` gateway, `server.py`, `chat.py`, `sdk.py`, `skills/haggle/scripts/_client.py` | `test_core.Workspaces` and `test_server` pass. |
| P9.3 | Met | `POST /quotes/evaluate` in `decisionkit/haggle/service.py`; the other four interfaces are in their repositories | `test_server` and `test_haggle_service` pass. |
| P9.4 | Met | `core/envelope.py` | `test_core.Envelope` passes. |
| P9.5 | Met | `Toolkit.correct`, `reminders.revoke_for_result`, `on_superseded` handlers | `test_haggle_service` passes. |
| P9.6 | Simulated | `core/db.py` (SQLite for PostgreSQL), `core/blobs.py` (folder for object storage), `core/outbox.py` | `test_core.Jobs` and `test_core.ChatAndSdk` pass. PostgreSQL and a real object store are not used (standard library only). |
| P9.7 | Met | `core/ledger.py` (`record_cost`, `cost_report`); `GET /costs`, `/usage`, `ops costs` | `test_platform_ops.CostsAndMetrics` passes. Unit prices are placeholders for the simulated stand-ins. |

## Page 10 · Quality and evaluation

| ID | Status | Where built | How checked |
|---|---|---|---|
| P10.1 | Simulated | `eval/haggle/`, `evidence/haggle/` (each batch names sample source, dataset version and denominator) | `sh eval/haggle/check.sh` reruns byte for byte (step 2 of `./verify.sh`). Measured on synthetic data with the simulated model: 150 simulated seller sessions, overspend, wrong purchase and double charge 0, stress 95 of 95. |
| P10.2 | Simulated | Two arms on the same inputs and seeded simulated model | `evidence/haggle/comparison.json`: prompt only 72 vs with rule checks 150 of 150. The prompt-only arm is a simulated error rate, not a real model. |
| P10.3 | Simulated | Rule and dataset versions per batch; truth specs apart from the product code (`eval/haggle/`); pending-evaluation text on the tool's page | `test_haggle_eval` passes. Truth labels are written apart from the product but by the same builder (an independent labeller needs real people). |
| P10.4 | Simulated | Five-stage traces in the tool's comparison evidence; injected faults | `test_haggle_eval` passes. The model is simulated. |

## Page 11 · Business

| ID | Status | Where built | How checked |
|---|---|---|---|
| P11.1 | Simulated | `core/ledger.py` (`PRICE_PLANS`, `meter`, `quota`), `GET /usage`, `site/help.html` | `test_platform_ops.CostsAndMetrics` passes; failures and replays are not billed. No payment is taken. |
| P11.2 | Met | Sample on the home page (Haggle's sample button) and anonymous calls | `test_server` passes; an anonymous call returns the full result with an invitation to save. |
| P11.3 | Simulated | No-key examples: `skills/haggle/`, `python3 -m decisionkit.haggle demo` | `test_haggle_service` passes. Real customer orders and review time need real customers and people. |
| P11.4 | Simulated | `ledger.record_metric`, `metrics_report` at `GET /metrics` and `ops metrics` | `test_haggle_transactions.Metrics` and `test_core.Money` pass. Payments are sandbox only. |
| P11.5 | Simulated | `ledger.contribution`, `contribution_report` at `GET /metrics` | `test_core.Money.test_contribution_formula` passes. Revenue is sandbox only. |

## Page 12 · Delivery route

| ID | Status | Where built | How checked |
|---|---|---|---|
| P12.1 | Not doable here | A: anonymous trial, workspaces, evidence, `/me/delete`, outbox retry, correct and recompute, `samples_only`; B: `decisionkit/haggle/` with its coverage limits; C: `decisionkit/cases.py`; E: `site/help.html`, `/support`, `site/status.html` | `test_platform_ops.SamplesOnlyAndJobs` and `test_server` pass. D (an outside pilot) and E's blind tests need outside people. |
| P12.2 | Met | `decisionkit/drills.py`, `core/lifecycle.py` | `python3 -m decisionkit.drills` runs the drills that apply here: concurrent approval and user exit (the stale-source drill is Store Policy Book's); `test_integration.Drills` and `test_platform_ops.RestoreWithTombstones` pass. |
| P12.3 | Met | Delivery pack `docs/haggle/`, `skills/haggle/`, `decisionkit/validate.py`, `README.md` with claim markers | `python3 -m decisionkit validate` returns PASS (20 claims, 6 evidence files, 0 marked doc lines in `docs/haggle/*.md`, 5 markers in `README.md`); `test_integration.Validator` passes. |
| P12.4 | Met | `core/controls.py` (`STOP_CONDITIONS`, `stop`, `resume`), `Toolkit._guard_egress` | `test_core.Controls`, `test_platform_accounts.CrossAccountEgress` and `test_haggle_transactions.StopConditions` pass. |

## Page 13 · Sources and limits

| ID | Status | Where built | How checked |
|---|---|---|---|
| P13.1 | Simulated | `core/integrations.py` (off by default, consent per request); `haggle/integrations.py` | `test_platform_ops.Integrations` passes. All are local stand-ins. |
| P13.2 | In another repository | Recall Check (official recall sources) and Store Policy Book (schema.org) | Official sources and the policy schema are used by those two tools; checked in their repositories. |
| P13.3 | Simulated | US-only region and holidays; `site/help.html`; `chat.py`; `decisionkit/agentverse.py` (offline manifest, not registered) | `test_platform_ops.AgentAdapter` and `test_core.ChatAndSdk` pass. Registering on an agent network needs an account. |

## Extras beyond the plan

| Extra | Where |
|---|---|
| Households with owner, member and viewer roles, invite codes, per-result or per-product sharing, shared to-dos | `decisionkit/core/household.py`, `core/accounts.py` (`ROLE_CAN`), `site/household/`, `tests/test_platform_accounts.py` |
| Device trial workspaces kept apart and merged only on a yes | `core/accounts.py`, `POST /session/trial`, `tests/test_platform_accounts.py` |
| Cross-account egress guard as a second check before any row leaves | `core/kit.py:_guard_egress`, `tests/test_platform_accounts.py` (`CrossAccountEgress`) |
| Metrics, usage and cost endpoints | `decisionkit/server.py` (`GET /metrics`, `/usage`, `/costs`), `core/ledger.py` |
| Backup and restore with a tombstone log (restore refuses a home without the log) | `decisionkit/core/lifecycle.py`, `ops backup` / `ops restore`, `tests/test_platform_ops.py` (`RestoreWithTombstones`) |
| Operator commands: status, jobs, retry, costs, metrics, off, on, resume, samples-only mode | `decisionkit/__main__.py` (`_ops`), `docs/runbook.md` |
| Support requests kept per workspace | `decisionkit/server.py` (`/support`), `tests/test_server.py` |
| Offline agent manifest and chat-protocol adapter | `decisionkit/agentverse.py`, `GET /agent/manifest`, `POST /agent/chat` |
| Python SDK and structured chat messages on the same gateway | `decisionkit/sdk.py`, `decisionkit/chat.py` |
| Hand-off files between the five repositories, with digest check and a second yes | `decisionkit/core/handoff_file.py`, `GET /links/<id>/export`, `POST /handoffs/import`, `site/dossier/`, `handoffs/`, `tests/test_handoff_file.py` |
