# Architecture

One modular service (plan p.9). Web, background jobs and storage are separate layers; this repository holds one
of the five products (Haggle) behind the gateway, and the other four are their own repositories; account, upload, notification, evidence, evaluation and cost accounting are shared.

```text
site/ (web, mobile web)   chat.py (structured messages)   sdk.py (Python)   skills/ (Skill scripts)
            \                     |                          |                  /
             +------------- Toolkit.call  (gateway: identity, permission, purpose, input, switches, idempotency)
                                  |
     haggle/      (business rules; the other four tools: their own repositories, reached by hand-off files)
                                  |
   core/: envelope (Result, Evidence, Missing) · db (SQLite, stands in for PostgreSQL) · blobs (private object store)
          outbox (transactional events, de-duplicated by event id) · reminders/to-dos · dossier (links between products)
          controls (kill switches, stop conditions, source freshness) · ledger (costs, quota, metrics, savings)
          lifecycle (exit, purge, backup, restore with tombstones) · simmodel (stand-in model) · simocr (stand-in OCR)
          accounts (sessions, devices, household roles) · household (sharing) · integrations (optional, consent, simulated)
   router.py (what to use: keywords + store names from the catalogs)   agentverse.py (offline agent manifest + chat adapter)
```

Operator commands are in `docs/runbook.md`.

## Accounts, devices and households

- A new handle claims the device's anonymous workspace. The same handle on a second device opens the account's
  workspace; that device's own trial results are kept apart as a `trial` workspace and offered (`sign_in` returns
  `trial`; `POST /session/trial {workspace_id, accept}` merges or keeps them separate). `POST /session/open` and
  `Client.open_on_device` open the account on a device without a trial. Nothing merges without a yes.
- Households (the planned Family plan; payment simulated, none taken): roles owner, member, viewer
  (`accounts.ROLE_CAN`). Nothing is shared by default; a member shares one result or one product area. Viewers read only;
  members can also correct, share and add shared to-dos; owners also invite and remove. Leaving or being removed revokes
  access at once (the person's shares are revoked too). UI: `/household/`.
- Reads check access twice: `Toolkit._access` (ordinary 403, never pauses) and `_guard_egress` right before a row leaves
  (`result`, `results`, `todos`, `search`, dossier views). A row that reaches the guard without a right to it triggers the
  `cross_account_read` stop condition and the capability pauses until every resume step is recorded.

## Purchases and links (dossier)

- A hand-off passes only the fields listed in `dossier.HANDOFF_FIELDS` and only after the user accepts. Accepting
  without a purchase record creates one titled from the item and attaches the source result.
- The receiving product reads the passed fields with `ctx.handoff_fields(handoff_id)` (or
  `dossier.accepted_fields(db_or_conn, workspace_id, handoff_id, to_product)`, which raises `PermissionError` unless the
  hand-off is accepted, in this workspace and addressed to that product). A call whose payload holds `handoff_id` joins
  the hand-off's purchase record automatically. `/dossier/` can also attach any saved result; open links are
  `/<product>/?result=<id>`.
- Unlink keeps every original and reports `originals_checked` / `originals_changed` measured from content digests.

## Operations

- Switches: absent row = on. Turning a `source:*` switch back on emits `source.restored` (Return By rematches).
- `samples_only` refuses user material everywhere while the built-in samples keep working.
- Costs: every model, recognition, retry, storage, notification (per delivery attempt) and review unit is a row in
  `costs`; `ledger.cost_report`, `metrics_report` and `contribution_report` read only recorded rows.
- Backups carry `tombstones.log`; restore merges logs and re-applies deletions, and refuses a home with no log unless the
  newest log is given.
- `python3 -m decisionkit validate` checks every claim in `evidence/*/claims.json`, every evidence file's denominator
  (only `*-traces.json` files are exempt), the top-level `README.md` (required) and the claim markers
  `<!-- claim:<product>#<index> value:<v> -->` in `README.md` and `docs/<product>/*.md`: the marker must equal the
  evidence and its number must be typed on the same line.

## Optional connections

`core/integrations.py`: Agent Memory, Photo Check, Bill Split and Agent Test Pack run here; Source Check and Scam Check
live in Haggle, Subscription Finder in Fine Print. All are off per workspace, need consent to turn on and consent again in
every run, and are simulated local stand-ins (nothing leaves the machine). `agentverse.py` describes the toolkit as an
agent and maps chat-protocol messages to `chat.handle`; it is not registered with any network (registration needs an
account).

## Stand-ins (no keys, no accounts, no network needed)

| Real service in the plan | Stand-in here | Where |
|---|---|---|
| PostgreSQL | SQLite in WAL mode with portable SQL | `core/db.py` |
| Private object storage | per-workspace folder, files 0600, delete cascades to derived files | `core/blobs.py` |
| Background task queue | outbox table written in the same transaction as the business change; `run_queue()` | `core/outbox.py` |
| Language model | `SimModel`: returns the rule-checked answer, or injects seeded errors (`noisy`, `adversarial`, `timeout`, `malformed`) | `core/simmodel.py` |
| OCR | `simocr`: reads text embedded in demo PNGs; labeled "Simulated recognition" | `core/simocr.py` |
| CPSC, NHTSA, openFDA | fixtures shaped like the real API responses, with snapshot time; live adapters exist but were not reachable from the build machine | `recallcheck/` |
| Notifications | in-app delivery; `DK_NOTIFY_FAIL=1` simulates a failed channel | `core/reminders.py` |
| Payment rail | sandbox ledger only; no real money path (household plan revenue is a sandbox row) | `haggle/`, `core/household.py` |
| Agent network registration | offline manifest and chat adapter, not registered | `agentverse.py` |

## Shared HTTP routes

Besides each product's own routes (listed in `docs/<tool>/README.md`), `decisionkit/server.py` serves these shared
routes. Call each one under `/api/` (for example `GET /api/session`); send `Authorization: Bearer <token>` and, where a product route needs
one, `X-Purpose: <purpose>` (or `purpose` in the body).

| Route | What it does |
|---|---|
| `POST /session/anonymous` | start an anonymous session (token and workspace) |
| `POST /session/sign-in` | sign in with `handle`; `merge_trial` keeps the anonymous trial's results |
| `POST /session/open` | open the account on another device with `handle` and `proof` |
| `POST /session/trial` | accept or refuse merging a pending trial workspace (`workspace_id`, `accept`) |
| `GET /session` | this session: workspace, signed in or not, handle, pending trials |
| `POST /route` | suggest a product for `text`, `filename` or `recognized` text |
| `POST /capture` | read a photo, file or pasted text and suggest a product; nothing is saved |
| `GET /results`, `GET /results/<id>` | own results (and household shares), optionally `?product=`; one result |
| `POST /results/<id>/correct` | correct a result with `corrections` and a `reason` |
| `GET /todos` | own to-dos and reminders, plus household ones |
| `GET /dossiers`, `POST /dossiers`, `GET /dossiers/<id>` | list, create (`title`) and open purchase records |
| `POST /dossiers/<id>/attach` | attach a saved `result_id` to a purchase record |
| `POST /links/propose` | propose a field hand-off from `result_id` to `to_product` |
| `POST /links/<id>/accept`, `/decline`, `/unlink` | decide on a hand-off, or unlink it (the originals stay) |
| `POST /search` | search this workspace (and household shares) for `text` |
| `POST /chat` | structured messages (`request`, `correct`, `todos`, `route`, `describe`) reaching the same calls as HTTP and the SDK |
| `GET /status`, `GET /health` | versions, switches and sources; liveness |
| `GET /usage`, `GET /costs`, `GET /metrics` | quota and costs, cost report, product metrics and contribution |
| `GET /households`, `POST /households`, `GET /households/<id>` | own households, create one (`name`), view one |
| `POST /households/invite`, `/accept`, `/leave`, `/remove` | invite with a `role`, accept a `code`, leave, remove a member by `handle` |
| `POST /households/share`, `/unshare` | share a result or a product's results into a household; take a share back |
| `POST /households/todos`, `/todos/done` | add a household to-do; mark one done |
| `GET /integrations`, `GET /integrations/memory` | optional integrations and their state; Agent Memory entries |
| `POST /integrations/<name>/enable`, `/disable`, `/run` | turn an optional integration on (with `consent`) or off, or run it |
| `GET /agent/manifest`, `POST /agent/chat` | offline agent manifest and chat adapter |
| `POST /me/delete` | delete this workspace; needs `confirm: "delete everything"` |
| `POST /support`, `GET /support` | send a support request (`topic`, `message`); list this workspace's requests |

## Writing a product

Each product is `decisionkit/<name>/` with:

- `service.py` exposing `PRODUCT = Product(name, title, rule_version, endpoints=[Endpoint(...)], setup=..., on_superseded=..., event_handlers=...)`.
- `engine.py` (pure rules, no I/O), `cli.py` + `__main__.py` (standalone: `python3 -m decisionkit.<name>`), data files.
- A handler is `fn(ctx: Context, payload: dict) -> Result | dict`. Return a `Result` for anything a user can act on; the
  toolkit stores it with its evidence, sources, costs and a `result.created` event in one transaction.
- Raise `InputError` for bad input, `NeedsSignIn` (or call `ctx.require_signed_in`) for saving/reminders, never write
  reminders without sign-in: check `ctx.signed_in` and add a `Missing(..., ask="Sign in to turn on the reminder")` instead.
- Every `Evidence` quote must be an exact substring of its source text at `text_range` (`verify_quote`). Never invent a quote.
- Use `ctx.model.run(task, correct, errors)` where the plan has the model propose something; the program then checks it.
- Use `ctx.cost(kind, units)` for recognition/model/notification/review costs; `ctx.metric(kind, value)` for completion,
  next use, payment, refund, saving (outside a handler: `ledger.record_metric(conn_or_db, workspace_id, product, kind,
  value=None, result_id=None)`).
- Read fields passed from another product with `ctx.handoff_fields(handoff_id)`; put `handoff_id` in the payload.
- Corrections go through `Toolkit.correct`; implement `on_superseded(ctx, conn, old_body, new_result)` to expire approvals.

Every result carries `result_id, status, evidence, missing, rule_version, checked_at` and each evidence item carries
`source, version, text_range, digest, permitted_use` (`core/envelope.check_envelope`).

## Hand-off files between repositories

`decisionkit/__init__.py` names the installed tool (`PRODUCTS`) and where the others live (`PEERS`). An accepted link is exported by `core/handoff_file.py` (`GET /links/<id>/export`) as `decisionkit-handoff/1`: the confirmed fields, the sending and receiving tool, the purchase title and a SHA-256 digest of the fields. `POST /handoffs/import` checks the format, the receiving tool and the digest, keeps only the fields `core/dossier.py` allows for that pair, records an accepted link and attaches it to a purchase record. The router (`router.py`) returns `installed: false` and the repository address for a tool that is not here.
