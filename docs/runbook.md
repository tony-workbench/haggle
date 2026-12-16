# Runbook

Operator commands for one toolkit home. Every command reads `DK_HOME` (default `.dk-data` in the current folder). Use a
scratch home for drills: `export DK_HOME=$(mktemp -d)`. Output is JSON on stdout. Exit codes: 0 done, 1 refused
(bad target, nothing to retry, restore refused), 2 missing argument.

```bash
python3 -m decisionkit ops status                 # versions, switches (off / paused / samples_only), data sources
```

## Environment variables

| Variable | Default | Effect |
|---|---|---|
| `DK_HOME` | `./.dk-data` | data folder (SQLite database, blobs, outbox) |
| `DK_SIM_MODE` | `ok` | simulated model mode: `ok`, `noisy`, `adversarial`, `timeout` or `malformed` |
| `DK_NOW` | unset (real clock) | pin the clock to an ISO time, for example `2026-12-13T12:00:00Z` |
| `DK_NOTIFY_FAIL` | unset | `1` simulates a failed notification channel |
| `DK_LIVE_RECALLS` | unset (offline fixtures) | `1` turns on the live recall adapters (untested from the build machine) |
| `DK_RECALL_FAIL` | unset | comma list of recall sources to treat as down, for example `cpsc_recalls` |
| `DK_WORKER_SECONDS` | `3` | seconds between background queue and reminder runs in `serve` |
| `DK_HTTP_LOG` | unset | any value prints one access-log line per HTTP request in `serve` |
| `DK_DEBUG` | unset | any value prints the traceback of an unexpected server or worker error |

## Switches

An absent switch means on. Targets: `capability:<product>`, `rule:<product>:<rule>`, `source:<name>` (for example
`source:policybook`, `source:policybook:harbor-and-pine`, `source:cpsc`).

```bash
python3 -m decisionkit ops off source:policybook --reason "policy data service down"
python3 -m decisionkit ops on  source:policybook
```

Turning a `source:*` switch back on emits a `source.restored` event in the same transaction. Return By listens to it and
rematches the saved orders that were incomplete while the source was off, so their reminders appear without the user
doing anything. The queue runs it (`run_queue`, or the server's background loop).

## Stop conditions and resume

Stop conditions pause a capability (`state = paused`): `cross_account_read`, `unauthorized_transaction`,
`false_safety_claim`, `forged_quote`, `unknown_rule_as_deadline`. `ops on` refuses a paused capability; resume needs a
reference for every step:

```bash
python3 -m decisionkit ops resume capability:fineprint \
  --impact-review IR-12 --fix PR-345 --retest RT-6 --user-correction "not_needed: no other account saw a row"
```

`cross_account_read` is raised by the egress guard (`Toolkit._guard_egress`): every row that leaves `result`, `results`,
`todos`, `search` and `dossier` is checked against the session's workspace and its household shares. An ordinary refusal
(asking for someone else's result id) is a 403 and pauses nothing; only a row that got past the ordinary check pauses.

## Samples-only mode (milestone A fallback)

```bash
python3 -m decisionkit ops on  samples_only --reason "storage incident"
python3 -m decisionkit ops off samples_only
```

While on, uploads and pasted text (photos, files, `text`, `note_text`, `terms`, document references) are refused with
"Only the built-in synthetic samples can run right now (samples-only mode) ..." (`controls.SAMPLES_ONLY_MESSAGE`; HTTP 503 `paused`) The built-in samples, saved results and reading
keep working. `/capture` and the integration runners refuse user material too. `ops status` and `/status.html` show it.

## Jobs

```bash
python3 -m decisionkit ops jobs               # dead jobs (gave up after 5 attempts) and jobs waiting for a retry
python3 -m decisionkit ops retry evt_123      # make it due now and run the queue once; prints the job's new state
```

Payloads are not printed, only ids, types, attempts and the last error. A handler that already ran for an event is not
run again (`processed_events`).

## Costs and metrics

```bash
python3 -m decisionkit ops costs      # by kind and by product, cost per solved problem
python3 -m decisionkit ops metrics    # completions, next uses, payments, refunds per product; contribution per transaction
```

HTTP: `GET /api/usage` (quota and this workspace's costs), `GET /api/costs`, `GET /api/metrics`. Every reminder delivery
attempt, sent or failed, records one `notification` cost. Unit prices are placeholders for the simulated stand-ins.
Contribution per transaction is computed only from recorded rows (sandbox `revenue` metrics minus recorded costs of the
same workspace and month); with no revenue recorded it says "not measured". This build takes no payment. Savings count
only as a traceable same-spec price difference or a refund the user confirmed (`ledger.check_saving`).

Products record metrics with `ctx.metric(kind, value)` inside a handler, or
`ledger.record_metric(conn_or_db, workspace_id, product, kind, value=None, result_id=None)` elsewhere; kind is
`completion` (alias `task_completed`), `next_use`, `payment`, `refund`, `saving` or `revenue`.

## Backup and restore

```bash
python3 -m decisionkit ops backup /backups/2026-12-13
python3 -m decisionkit ops restore /backups/2026-12-01 --tombstones /backups/2026-12-13
python3 -m decisionkit ops restore /backups/2026-12-13 --newest
```

A backup holds the database, the private files and `tombstones.log` (every deletion made in that home). Restore merges
the home's log, the backup's log and every `--tombstones` folder or file, then re-applies all deletions, so a restore never
brings back data a user deleted. Restoring into a home that has no log (a new machine) is refused unless you pass the
newest backup (or the old home's `tombstones.log`) with `--tombstones`, or `--newest` when the backup being restored is
itself the newest.

## PostgreSQL

The build runs on SQLite (standard library only); `core/db.py` keeps to SQL both engines accept. Moving to PostgreSQL:

- Types: TEXT and INTEGER map directly. Timestamps are ISO-8601 TEXT in UTC; they can stay TEXT or become
  `timestamptz` (then compare with timestamps, not strings: `ledger.contribution_report` groups by `substr(created_at,1,7)`).
- `INSERT ... ON CONFLICT (...) DO NOTHING / DO UPDATE ... excluded.x` is the same syntax in both.
- `UPDATE OR IGNORE` (used when merging a device trial into an account in `accounts.merge_workspaces`) does not exist in
  PostgreSQL: rewrite as `UPDATE ... WHERE NOT EXISTS (SELECT 1 ... same unique key in the target workspace)` per table.
- The partial unique index `reminders_live ... WHERE state IN (...)` is supported as written.
- Writers are serialized with a process lock plus `BEGIN IMMEDIATE`. Use `SERIALIZABLE` transactions with retry on
  serialization failure, or `SELECT ... FOR UPDATE` / advisory locks for the budget and quota checks.
- WAL mode and the `-wal`/`-shm` files go away; backup becomes `pg_dump` plus the object store and `tombstones.log`
  (restore must still re-apply the log).
- Search uses `LIKE`; keep it or move to `tsvector`, still filtered by workspace and household share first.
- Private files move from per-workspace folders to an object store with one prefix per workspace; deletion must still
  cascade to derived files.
