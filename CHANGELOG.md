# Changelog

All notable changes to this project are documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Haggle is its own repository, split from the five-tool [consumer-decision-toolkit](https://github.com/tony-workbench/consumer-decision-toolkit): it holds only its own code, pages, data, evaluation, evidence and docs, plus a copy of the shared core.
- Hand-off files (`decisionkit-handoff/1`): download an accepted link on "Your purchases and links" and open it in another tool's repository, where you say yes again; the case A files are committed in `handoffs/` and checked byte for byte.
- The home page links the other four tools to their repositories.
- Browser page check: `run_on_mac.sh` and `scripts/screens.py` open all 8 pages of this repository at 1440 x 900 and fail on script errors, failed requests, error boxes, leftover loading text, broken text, layout faults or blank pictures.
- Cloud dry run of the Mac script (`tests/mac_dry_run.py`) with a jsdom stand-in browser, macOS differences and every kind of fault the earlier real-browser rounds found, put back to show the check catches it.

### Changed

- Tests, linked cases, drills, evaluation runner and validator run on the tools installed in this repository; tests that need two tools side by side are skipped here and covered by the hand-off file tests.

### Fixed

- Help page price table: plan names and prices no longer break over two lines ("$29 per / month"), and column headings never break. The page self-check now fails a short table cell broken over two lines, and the cloud dry run puts the old table back to show it is caught.
- The page footer, the status call, the demo case and the agent manifest name only what this tool simulates, not the other tools' stand-ins (for example the recall feeds, which only Recall Check uses).
- The page self-check also fails a table of three or more columns squeezed into a box under 420 px so that its cells wrap.
- Over-budget result: the price lines were a three-column table in a third of the page, so "Required service fee" and the quotes broke over two lines (real Chrome, round 6). They are now two columns, the line name and amount on one line each and where the line is in the quote under its name; the dry run puts the old table back to show it fails.
- Requests to the local server bypass any proxy setting, so a proxy on the machine cannot break the SDK, tests or page check.
- `eval/*/check.sh` use the Python chosen by `PYTHON`, like `verify.sh`.
- The page self-check no longer counts text hidden for screen readers as cut-off or too wide (`tests/measure_checker.js` covers it).
- The page check also saves a picture of each sample result (`<page>-result.png`), so results below the first screen can be seen.
- Haggle no longer shows the word "null" where a result has no reasons to list; the same mistake is fixed on the status page, Haggle's order panel, Fine Print's date question, Policy Book's subscription result and Recall Check's batch result, and `tests/test_site_nulls.py` scans every page script for it.
- Haggle's three-quote comparison shows one card per seller, and the quote fields use the full width, so names and IDs are not cut off.
- Dates and codes (such as 2026-12-01) no longer break across lines.
- The page self-check also fails a page on a stray "null", text or labels drawn over other text or boxes, values cut off in their inputs, text squeezed to a word or two per line, dates split across lines and tables sticking out of their panel; result pictures start where no line of text is cut (`tests/measure_checker.js`, `tests/test_screens_layout.py`).
- The page self-check's layout rules look only at what is drawn: the inside of a closed section, transparent text, a link parked off the page and anything behind an open dialog no longer count as overlapping (Chrome gives closed sections a place but does not draw them).
- The stand-in browser of the cloud dry run lays pages out in a simple way, so the layout rules run on every real page before a Mac run.

## [0.1.0] - 2026-12-13

### Added

- Haggle: quote review against a purchase order, all-in price in minor units, budget block, counter-offer text, quote comparison, sandbox approval and submission, regression set and 150-session simulated evaluation.
- Shared core: purchase records and confirmed field hand-offs, router, accounts and households, outbox, ledger and metrics, switches, backup and restore with tombstones, validator for every published number.
- Web app, command lines, HTTP API, Python SDK and an agent Skill for every tool.
- Delivery pack per tool, plan checklist and item-by-item verification.
