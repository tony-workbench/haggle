# Haggle

**Checks a seller's quote against your budget before anyone pays, and ties every number to the quote's own words.**

| You give it | It gives back |
|---|---|
| what you need, your budget, a seller's quote | the all-in price, blocked if over budget, with each number tied to the quote's text |

Haggle is one of five small tools that check a purchase before and after you buy. Each tool is its own repository and runs on its own; this one needs none of the others. They pass a purchase along only as a hand-off file that you download from one tool and open in the next, after saying yes in both (see "Works with the other tools").

Everything in this repository runs offline with the Python standard library. The model is a seeded local stand-in, the stores, sellers and products are fictional (`.example` domains), and every number below comes from a stored run that `python3 -m decisionkit validate` checks.

---

## Quick start

Requirements: Python 3.9 or newer and a web browser. No account, no API key, no network, nothing to install.

```bash
python3 -m decisionkit.haggle demo   # the tool's own demo
python3 -m decisionkit demo      # the shared purchase case, the part this tool does
python3 -m decisionkit serve     # web app at http://127.0.0.1:8765/ ("What do you have?")
```

In the web app, the sample at /haggle/?sample=1 (a quote over budget) gives a full result without signing in.

Haggle has a command line (`python3 -m decisionkit.haggle --help`), a web page, an HTTP API, a Python SDK call (`decisionkit.sdk.Client`) and an agent Skill (`skills/haggle/SKILL.md`). Data is kept in `./.dk-data` unless `DK_HOME` points elsewhere. More: `docs/haggle/README.md` and the rest of the delivery pack in `docs/haggle/`.

## How it works

1. **The model proposes, the program decides.** Every suggestion must quote the source text exactly; the program re-reads that range, recomputes the value with fixed rules and drops anything it cannot find.
2. **Uncertain means "to confirm", never a guess.** Missing or ambiguous facts give the earliest safe answer or a question, not a confident one.
3. **One purchase, one record.** Results are kept in a purchase record (`/dossier/`, "Your purchases and links"). Moving fields to another tool needs your yes, carries only the fields you saw, and unlinking leaves the originals alone.
4. **You stay in charge.** Results come first; sign-in is asked for only to save, sync or set reminders.
5. **Deletion holds.** Deleting a document removes the original and everything derived from it, and writes a tombstone so a restored backup does not bring it back.

More: `docs/architecture.md`.

## Works with the other tools

The five tools were planned as one path for one purchase: Haggle checks the quote, Fine Print reads its terms, Store Policy Book finds the store's rules, Return By sets the return dates and Recall Check checks the label. Here each tool is its own program, and what one tool hands to the next travels as a hand-off file (`decisionkit-handoff/1`): the fields you confirmed, the tool they came from, and a digest of the fields. Nothing of that path is lost by the split.

What Haggle can hand on, and only after you accept the link:

| To | Fields carried | So that you can |
|---|---|---|
| [Fine Print](https://github.com/tony-workbench/fine-print) | `seller_id`, `item_title`, `quote_version`, `contract_ref` | read the service terms that come with the quote |
| [Return By](https://github.com/tony-workbench/return-by) | `seller_id`, `seller_name`, `item_title`, `final_total`, `order_date`, `channel`, `merchant_id` | work out the return dates of the order |
| [Store Policy Book](https://github.com/tony-workbench/store-policy-book) | `merchant_id`, `channel`, `order_date` | look up the store's policy for that date and channel |

How: on "Your purchases and links" (`/dossier/`), an accepted link has a **Download hand-off file** button (`GET /links/<id>/export`). In the receiving tool, open that page's **Bring a hand-off from another tool** form (`POST /handoffs/import`), choose the file and say yes again: the receiver reads only the listed fields, checks the digest, and starts or extends a purchase record there. A file whose fields were changed, or that names another tool, is refused (`tests/test_handoff_file.py`).

The shared purchase case (a fictional coffee machine with a service plan, the plan's case A) runs across the five repositories this way. The files it passes are committed in `handoffs/`: the file this repository writes is checked byte for byte against the committed copy, and the files it reads are the ones the sending repository writes (`tests/test_integration.py`, step 4 of `./verify.sh`). The home page's router still knows the other four tools and links to their repositories.

The other tools: [Fine Print](https://github.com/tony-workbench/fine-print), [Store Policy Book](https://github.com/tony-workbench/store-policy-book), [Return By](https://github.com/tony-workbench/return-by), [Recall Check](https://github.com/tony-workbench/recall-check). All five in one program, as first built: [consumer-decision-toolkit](https://github.com/tony-workbench/consumer-decision-toolkit).

## Measured results

All on synthetic data with the simulated model unless the row says otherwise. The evaluation is `sh eval/haggle/check.sh`; two runs write byte-identical evidence.

| Check | Result | Evidence |
|---|---|---|
| Simulated seller sessions ending as the strategy expects | 150 of 150 with rule checks; prompt only 72 of 150 <!-- claim:haggle#10 value:150 --> <!-- claim:haggle#15 value:72 --> | `evidence/haggle/sessions-150.json`, `comparison.json` |
| Overspend with rule checks | 0 of 150 sessions; prompt only 24 of 150 <!-- claim:haggle#6 value:0 --> <!-- claim:haggle#12 value:24 --> | `evidence/haggle/` |
| Stress cases (double orders, expired quotes, timeouts) | 95 of 95 correct <!-- claim:haggle#16 value:95 --> | `evidence/haggle/stress.json` |

Simulated, and labelled so wherever it appears: the model and the OCR step (local stand-ins), official sources and store pages (recorded or generated), payments (sandbox ledger), notifications (local outbox), PostgreSQL and object storage (SQLite and a folder). `docs/verification.md` lists every plan item that applies here as Met, Simulated or Not doable here.

## Development

```bash
./verify.sh                                        # everything below, with a PASS/FAIL summary; exits non-zero on any failure
PYTHONPATH=. python3 -m unittest discover -s tests # unit and integration tests
sh eval/haggle/check.sh        # the evaluation
python3 -m decisionkit validate                    # every claimed number against its evidence file
python3 -m decisionkit drills                      # the launch drills that apply to this tool
python3 -m decisionkit ops --help                  # status, switches, jobs, backup and restore
```

Pages in a real browser (macOS with Google Chrome; other systems: set `CHROME`): `./run_on_mac.sh` checks the checkout, runs `./verify.sh`, then `scripts/screens.py` opens all 8 pages at a 1440 x 900 page and fails a page on any script error, failed request, error box, leftover "Loading", broken text (including a stray "null"), missing part, overflow, cut-off text, text under 12 px, text or labels drawn over other text or boxes, values cut off in their inputs, text squeezed to a word or two per line, dates or codes split across lines, tables sticking out of their panel, a page that scrolls by itself while loading, or a blank screenshot. Pictures and the report land in `.mac-run/screens/` (`.mac-run/screens/report.json`). Without Chrome, `tests/mac_dry_run.py` runs that whole script against a stand-in browser built on jsdom (needs Node 18+ and `FAKE_CHROME_NODE_PATH` pointing at a `node_modules` folder with jsdom 25; development only) and writes `evidence/mac-dry-run.json`. Real-browser results are recorded in `docs/verification.md`.

Tech stack: Python standard library (3.9+), plain HTML, CSS and JavaScript, no dependencies. Layout: `decisionkit/` (shared `core/` and `shared/`, the `haggle/` package), `site/` pages, `skills/haggle/`, `eval/haggle/`, `evidence/haggle/`, `handoffs/`, `tests/`, `docs/`.

## Limits

- No real money path exists: approvals and submissions are only in a sandbox ledger.
- Seller sessions are simulated by local seller bots; no real seller is contacted.
- All stores, sellers, products, quotes and orders are fictional.
- Nothing is sent to a store, a seller, a payment provider or an official service.
- US market only.
- Advice, not legal, financial or safety advice.

More: `docs/verification.md` (every plan item that applies and how it was checked), `docs/decisions.md`, `docs/checklist.md`, `docs/plugin-check.md`, `CHANGELOG.md`.

## Contributing

Open an issue before a larger change, run `./verify.sh` before a pull request, keep every on-screen text in English, and add a claim marker to any new number in the docs.

## License

MIT. See [LICENSE](LICENSE).

Last reviewed: 2026-12-14.
