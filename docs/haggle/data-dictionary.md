# Haggle data dictionary

All amounts are integers in minor currency units (cents for USD) with an ISO currency code. Floats are
refused. Display strings (`"$33.00"`) are for people only.

## Purchase order (`purchase_order`, stored as record kind `po_version`)

| Field | Type | Meaning |
|---|---|---|
| `po_id` | string | stable id; every change makes a new `version` |
| `version` | int | 1, 2, ...; approvals bind to one version |
| `title` | string | what is being bought |
| `currency` | ISO code | the budget currency; a quote in another currency pauses |
| `quantity` | int | units needed; a quote for another quantity blocks |
| `budget` / `budget_minor` | money / int | all-in cap set by the buyer |
| `buyer_confirmation` | `{confirmed: true, new_budget}` | required to change the budget; only from the buyer's own request |
| `budget_set_by` | string | "buyer (first version)" or "buyer (confirmed again)" |
| `must_haves[]` | `{field, op, value}` | op is `eq`, `in`, `lte` or `gte`; unmet blocks, unknown is pending |
| `preferences[]` | `{field, op, value}` | negotiable; never blocks; a field cannot also be a must-have |
| `renewal_acceptable` | bool | whether an automatic renewal is acceptable |
| `max_rounds` | int | negotiation rounds (default 2) |
| `authority` | `{mode, may_counter}` | `advice_only` (default) or `sandbox_submit` |
| `acceptance` | `{method, detail}` | `inspection_on_delivery`, `delivery_sample`, `trial_call`; `none` pauses |
| `state` | string | `open` or `stopped` |

## Quote (`quote`, stored as record kind `quote_version`)

| Field | Type | Meaning |
|---|---|---|
| `quote_id`, `thread_id`, `version` | string, string, int | one thread per seller conversation; versions are kept |
| `currency` | ISO code | declared quote currency |
| `valid_until` | ISO date or time | validity; a date without a year is never guessed (pauses) |
| `seller` | `{seller_id, display_name, payee_ref, account_ref, listed_on, listing_url, listing_status, account_age_days}` | payee other than the seller, a seller change between versions, or an unreachable listing pauses |
| `item` | `{title, sku, product_version, quantity, condition, color}` | compared with must-haves and earlier versions |
| `text` | string | the quote as written; every amount must be found here |
| `lines[]` | optional structured lines | rendered to canonical text and read the same way |
| `seller_claims[]`, `messages[]` | strings / `{from, text}` | kept as `seller_claim` evidence; never verified facts |
| `corrections` | `{line_key: amount}` | user corrections applied through `POST /results/<id>/correct` |
| `status_for_saving`, `rejected_reason` | string (stored record only) | set to `rejected` with the buyer's reason by `POST /haggle/decide` `reject`; a rejected version is never a savings baseline |

## Price line (`data.lines[]`)

`key`, `kind` (`item`, `fee`, `shipping`, `tax`, `add_on`, `discount`, `all_in`), `label`, `amount`,
`required`, `counted_in_total`, `times_quantity`, `corrected`, `evidence_index` (into `evidence`).

## Evaluation result (`POST /quotes/evaluate`)

Envelope: `result_id`, `status`, `evidence[]` (`source`, `kind`, `quote`, `version`, `text_range`,
`digest`, `permitted_use`, `locator`), `missing[]`, `rule_version`, `checked_at`.

`data`: `summary`, `status_label`, `total`, `total_basis`, `budget`, `remaining_budget`, `over_by`,
`headroom`, `block_reasons[]`, `pause_reasons[]`, `pending_approval[]` (each `{code, detail, ask, blocking}`),
`warnings[]`, `notes[]`, `counter_offer` (`amount`, `text`, `message`, `rounds_left_after`), `deal_terms[]`
(`term`, `value`, `verifiable`), `next_steps[]`, `must_haves[]`, `preferences[]`, `renewal`,
`valid_until`, `fee_basis`, `quantity`, `approvable`, `model_check` (`model`, `simulated`,
`errors_applied`, `caught`, `fallback`, `ignored_fields`), `integrations`, `quote`, `purchase_order`.

Pause codes added in `haggle-rules-2026.12.2`: `unclear_amount` (an amount on a line cannot be read with
certainty; `detail` names the reason, `ask` asks for digits with the currency). `unknown_fee` details now say why
(a charge line with no amount, a percentage without the amount it comes to).

## Approval (record kind `approval`)

`approval_id`, `state` (`live`, `consumed`, `expired_by_version`, `revoked_by_buyer`), `submittable`,
`binding` (`seller_id`, `payee_ref`, `item`, `amount_minor`, `currency`, `valid_until`, `po_id`,
`po_version`, `thread_id`, `quote_version`, `quote_digest`, `eval_result_id`, `binding_digest`).

## Reservation, order, sandbox charge

- `reservation` (one per approval): `po_id`, `amount_minor`, `quantity`, `state` (`reserved`, `charged`, `released`),
  `released_by` (`buyer_stop` when `POST /haggle/stop` released it).
- `order` (one per request key): `order_id`, `request_key`, `approval_id`, `state` (`reserved`, `charged`,
  `not_charged`, `stopped_by_buyer`, `delivered`, `accepted`, `tracking`, `dispute`, `refunded`), `receipt`, `events[]`,
  `trial`, `dispute`, `refund`, `saving`.
- `sandbox_charge` (one per request key, unique): the sandbox ledger. No real money.

## Receipt export columns (CSV and JSON)

`order_id, request_key, state, seller_id, payee_ref, item_title, product_version, quantity, amount,
currency, approval_id, quote_digest, receipt_id, charged_at, delivery_state, sandbox`.

## Evidence files (`evidence/haggle/*.json`)

`product, batch, generated_by, rule_version, rules_hash, dataset_version, sample_source, simulated_model, denominator,
undecidable, per_class{cls: {n, correct, rate}}, targets, measured, met, failures[{id, stage, detail}],
notes`. `claims.json` lists every published number with the file and path it comes from. `sessions-150.json`
adds `groups` (correct sessions per `template_group`, `merchant_group` and `amount_style`), `group_limits` and
`group_shares`; `comparison.json` adds `groups_prompt_only`. Stress cases keep `status_counts` and
`spent_within_cap` and the drill keeps counts and `ledger_total_within_cap`, because which concurrent order wins
depends on thread scheduling. No file holds a wall-clock time, a generated id or a timestamp, so two runs of
`eval/haggle/check.sh` leave every file byte-identical.

## Sessions and regression set (`eval/haggle/`)

- `data/sessions.json` (written by `run.py`): each session has `id`, `strategy`, `template_group`
  (`strategy/variant/amount wording[+hidden fee wording]`), `merchant_group` (the seller id) and `params`
  (including `amount_style`: `symbol`, `code_before`, `code_after`, `word_after`, `decimal_comma_code`,
  `spelled_whole`).
- `regression_set.json`: `entries[]` (`id` = digest of the session snapshot, `session_id`, `strategy`,
  `template_group`, `merchant_group`, `joined_with {rule_version, dataset_version}`, `reason`, `session`) and
  `injections[]`. Append-only.
- `rules_freeze.json`: `versions {RULE_VERSION: sha256 of engine.py and transactions.py}`. Append-only.
