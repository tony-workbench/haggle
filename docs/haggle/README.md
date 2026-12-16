# Haggle: quote review and buying assistant

Haggle checks a seller's quote against the buyer's purchase order before anyone pays. It adds up the
all-in price in minor currency units (item x quantity, required fees, shipping, tax, required add-ons,
minus discounts), blocks a quote over the buyer's budget, pauses when something cannot be checked, and
ties every number to an exact text range of the quote. It is advice only by default. Approvals and
submissions exist only in a sandbox ledger: **no real money path exists in this build**, and adding one
needs its own review.

Everything here runs offline with the Python standard library. The model that proposes price lines is
**simulated** (`decisionkit.core.simmodel`, seeded); the program checks every proposal against the quote
text. All sellers, items and quotes are fictional (`.example` domains).

## Entry points

| Entry | Command or path |
|---|---|
| CLI | `python3 -m decisionkit.haggle --help` (`demo`, `evaluate FILE`, `compare`, `samples`, `case-a`, `drill`, `receipts`) |
| Web page | `python3 -m decisionkit serve`, then open `/haggle/` (need, seller quote, verifiable deal terms side by side; corrections, trial or sample checks, sandbox approval and submission, and delivery, acceptance and refund for your sandbox orders; `?result=<id>` reopens a saved result) |
| API | `POST /api/quotes/evaluate` with purpose `evaluate_quote` (header `X-Purpose` or body `purpose`) |
| SDK | `decisionkit.sdk.Client().evaluate_quote(payload)` |
| Skill | `skills/haggle/SKILL.md`, scripts in `skills/haggle/scripts/` |
| Evaluation | `sh eval/haggle/check.sh` (runs `eval/haggle/run.py`, then `eval/haggle/check.py`) |
| Tests | `python3 -m unittest discover -s tests -p 'test_haggle_*.py'` |

## No-key example

```bash
python3 -m decisionkit.haggle demo
```

The plan's quote simulation: cap $30.00; list $24.00 + required service fee $6.00 + shipping $3.00.
Haggle answers **blocked**, total $33.00, over by $3.00, and suggests a counter of "$30.00 including all
fees". These values come from `evidence/haggle/demo.json` (written by `eval/haggle/run.py`) and are
checked against `evidence/haggle/claims.json` by `eval/haggle/check.py`.

## Usage notes

- **Purchase order** (`POST /haggle/orders`, `create_purchase_order`, or inline in every evaluation):
  currency, quantity, total budget (all-in), must-haves (`field`, `op` eq/in/lte/gte, `value`), negotiable
  preferences (kept separate; a field cannot be both), whether renewal is acceptable, negotiation rounds,
  scope of authority (`advice_only` default, or `sandbox_submit`), and how acceptance is checked
  (`inspection_on_delivery`, `delivery_sample`, `trial_call`). Every change makes a new version.
- **Only the buyer changes the budget.** A changed budget needs `buyer_confirmation`
  `{"confirmed": true, "new_budget": "<the new amount>"}` from the buyer's own request (not inside the
  quote). A budget, approval or decision written by the seller, or proposed by the model, is ignored and
  shown as a warning.
- **Statuses**: `blocked` (over budget, expired, must-have unmet, renewal not acceptable, failed trial,
  self-dealing, quantity mismatch, buyer stop), `paused` (unknown fee or tax, currency mismatch, unclear
  amount, parts that do not add up, unclear quantity or validity, unclear seller identity or unreachable
  listing, changed product version, no way to check acceptance), `within_budget` (fits; `approvable` says
  whether anything is still pending), `needs_input` (purchase order incomplete).
- **Amounts** are read with a currency symbol (`$24.00`, `€12`, `US$5`), a currency code before or after
  (`USD 5.00`, `45.00 EUR`), a currency word (`3.00 dollars`, `5 bucks`, `12 euros`), either decimal
  convention (`1,234.50` and `1.234,50`, `45,00 EUR`) and spelled whole amounts (`five dollars`). Nothing is
  silently dropped: an amount that cannot be read with certainty (`$.99`, `fifty cents`, `five dollars and
  fifty cents`, `Shipping: 5.00` with no currency, `8% of the order`) pauses as `unclear_amount`, and a
  charge line with no amount (`Handling: by courier`, `Platform fee: calculated at checkout`) pauses as
  `unknown_fee`. Each pause says what to ask the seller.
- **Quotes and sellers**: quote versions, validity, seller identity and the conversation are kept per
  thread (`POST /haggle/overview`). Seller statements are evidence of kind `seller_claim` and never count
  as verified. A marketplace listing or rating does not prove a seller is reliable.
- **Acceptance**: `POST /haggle/verify` records a trial call or delivery sample; a failed one blocks.
- **Decisions**: `POST /haggle/decide` with `reject` (needs a reason, kept and shown later),
  `keep_negotiating` (records a counter-offer for the buyer to send; never above the budget) or
  `ask_terms` (proposes a hand-off to Fine Print with seller id, item, quote version and contract
  reference; the user accepts or declines the link).
- **Sandbox approval** (`POST /haggle/approve`, signed in, `confirm: true`): bound to seller, payee, item,
  amount, currency, validity (at most 24 hours, never past the quote's validity), purchase order version
  and quote digest. A correction or a new purchase order version expires unsubmitted approvals.
- **Sandbox submission** (`POST /haggle/submit`, signed in, `request_key`): the transaction module alone
  submits. It re-verifies everything against the seller's checkout, reserves budget against the
  cumulative cap under a database lock, refuses duplicate request keys and consumed approvals, and after a
  timeout checks the sandbox ledger before any retry, so a charge is never made twice.
- **Delivery and dispute** (`POST /haggle/delivery`): delivered, trial passed or failed, undelivered (to
  tracking, or to a dispute after the expected date), refund received (only when the user confirms it).
- **Stop**: `POST /haggle/stop` at any time revokes approvals and releases reservations. A stop that lands
  after the budget hold but before the sandbox charge refuses the charge: the submission answers `stopped`,
  the order is `stopped_by_buyer`, nothing is charged, and Haggle itself stays on (a buyer stop is not a
  stop condition).
- **Receipts**: `POST /haggle/receipts/export` returns CSV and JSON.
- **Metrics** (plan p.11): `POST /haggle/metrics` (purpose `view_metrics`) returns this workspace's counts of
  `task_completed` (a quote evaluated, quotes compared, a quote approved, an order accepted after delivery),
  `next_use` (another purchase order after the first, on any path: `/quotes/evaluate`, compare,
  `/haggle/orders`, corrections), `payment` (sandbox charges), `refund` (only refunds the buyer confirmed)
  and `saving`, with the counted savings.
- **Samples and evaluation**: `POST /haggle/samples` (purpose `get_samples`) returns the fictional sample
  payloads; `POST /haggle/evaluation` (purpose `view_evaluation`) returns the evaluation numbers from the evidence
  files, or "Pending evaluation" when they are missing.
- **Savings** count only the difference between a valid initial quote and the final price of the same
  spec on the same fee basis (`core.ledger.check_saving`); list prices, rejected or expired quotes are
  never counted. A quote rejected with `POST /haggle/decide` is marked `status_for_saving: rejected`, so a
  later version of that thread never uses it as the starting price.
- **Optional integrations** (off by default, per request with consent): Scam Check and Source Check are
  local, simulated stand-ins. A risk score is advisory and never replaces the buyer's approval.

## The quote reviewer as a standalone API

Purchasing platforms can call the quote reviewer alone, without accounts: it reads, computes and explains;
it does not approve or pay.

Request:

```http
POST /api/quotes/evaluate
Content-Type: application/json
X-Purpose: evaluate_quote
Authorization: Bearer <token from POST /api/session/anonymous>

{
  "purchase_order": {
    "po_id": "po-coffee-demo", "title": "Used coffee machine for the office",
    "currency": "USD", "quantity": 1, "budget": "$30.00",
    "must_haves": [{"field": "product_version", "op": "eq", "value": "CM-4410 rev B"}],
    "preferences": [{"field": "color", "op": "eq", "value": "black"}],
    "renewal_acceptable": false, "max_rounds": 2,
    "authority": {"mode": "advice_only"}, "acceptance": {"method": "inspection_on_delivery"}
  },
  "quote": {
    "quote_id": "Q-1001", "thread_id": "Q-1001", "version": 1, "currency": "USD",
    "valid_until": "2026-12-20T23:59:59Z",
    "seller": {"seller_id": "seller-brightwater", "display_name": "Brightwater Resale"},
    "item": {"title": "Brewlane CM-4410 coffee machine with 2-year service plan", "sku": "CM-4410", "product_version": "CM-4410 rev B",
             "quantity": 1, "condition": "used-good"},
    "text": "Quote Q-1001 from Brightwater Resale (seller id seller-brightwater)\nItem: Brewlane coffee machine, model CM-4410 rev B, with 2-year service plan, condition used-good\nList price: $24.00\nRequired service fee: $6.00\nShipping: $3.00\n..."
  }
}
```

Response (shortened; every result has `result_id`, `status`, `evidence`, `missing`, `rule_version`,
`checked_at`):

```json
{
  "result_id": "res_...",
  "status": "blocked",
  "rule_version": "haggle-rules-2026.12.2",
  "data": {
    "summary": "Blocked. Total $33.00, over by $3.00. You can counter at $30.00 including all fees. ...",
    "total": {"minor": 3300, "currency": "USD", "display": "$33.00"},
    "budget": {"minor": 3000, "currency": "USD", "display": "$30.00"},
    "over_by": {"minor": 300, "currency": "USD", "display": "$3.00"},
    "lines": [{"key": "fee", "kind": "fee", "label": "Required service fee",
               "amount": {"minor": 600, "currency": "USD", "display": "$6.00"}, "required": true, "evidence_index": 1}],
    "block_reasons": [{"code": "over_budget", "detail": "..."}],
    "pause_reasons": [], "pending_approval": [...],
    "counter_offer": {"amount": {"minor": 3000, "currency": "USD", "display": "$30.00"},
                      "text": "$30.00 including all fees"},
    "deal_terms": [{"term": "All-in total", "value": "$33.00", "verifiable": true}],
    "model_check": {"model": "local-sim-model", "simulated": true, "caught": [], "fallback": false}
  },
  "evidence": [{"source": "quote:Q-1001:v1", "kind": "document", "quote": "$6.00", "text_range": [176, 181],
                "locator": {"line": "fee", "label": "Required service fee", "field": "amount"},
                "permitted_use": "user_private", "digest": "sha256:..."}],
  "missing": []
}
```

Exact ranges depend on the quote text; `quote` is always the text at `text_range`. Corrections:
`POST /api/results/<result_id>/correct` with `{"corrections": {"quote.corrections.fee": "$3.00"}}`
recomputes, marks the old result out of date and lists what changed. Comparing several quotes:
`POST /api/haggle/quotes/compare` (purpose `compare_quotes`) with `purchase_order` and `quotes`.

## Business (plan p.3, p.11)

- The quote reviewer as a standalone API for purchasing platforms (above), and a standalone app with
  multi-seller comparison, approval and receipt export (the web page).
- Trial prices from the plan, in USD, shown here as design examples only; nothing is charged in this
  build: free $0; occasional signer $3.99 per document (up to 50 pages); family $4.99 per month; developer
  $29 per month pilot with 1,000 successful queries (failures and retries of the same request not
  counted); purchasing and support teams priced by pilot.
- The plan's first test, whether buyers pay to skip a round of quote review, needs real buyers and is
  **not measured** here.

## Limits

- Synthetic, fictional data and a simulated model only. The evaluation shows how well the program's rules
  catch injected errors; it is not a measure of a real model, real sellers or real buyers.
- Haggle never contacts sellers; counter-offers are recorded for the buyer to send.
- Sandbox only. The sandbox rail can simulate a timeout after or before commit and a decline.
- Haggle does not say a quote, seller or contract is safe, valid or guaranteed.

See also: `data-dictionary.md`, `versions.md`, `test-report.md`, `failures.md`, `runbook.md`.
