# GitHub checklist

This page checks the Haggle repository rule by rule against the 80-rule GitHub checklist the owner uses, derived from the GitHub plugin in tony-workbench/claude-code-templates (`cli-tool/components/`: its git, documentation and security agents, commands, hooks and skills). Rules 1-23 cover repository content, rules 24-58 staging, committing and pushing, and rules 59-80 pull requests. Where a plugin rule conflicts with the owner's own rules, the owner's rules win and the row says "Overridden by owner rule": exactly one commit on `main`, kept at one commit by amend and force-push after each round, with no feature branch or pull request flow; a commit message of one plain English sentence plus the trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; files staged by explicit path; author `tony-workbench <tony-workbench@users.noreply.github.com>`; English only in code, pages and docs, with no event names; MIT license; the owner checks the result himself. Checked on 2026-12-14, at the push, on Python 3.13 (also 3.12, 3.11 and 3.9 where noted).


Counts: 33 Met, 37 Overridden by owner rule, 10 Not applicable, 0 Fails.

| # | Rule (short English paraphrase) | Status | How checked |
|---|---|---|---|
| 1 | README has the name and a one-line description of what and why | Met | Title "Haggle" and a bold one-line summary, then a table of what you give it and what it gives back. |
| 2 | README has install and quick start with requirements (runtime versions) | Met | "Quick start" section states the requirement (Python 3.9 or newer, a browser, nothing to install) and three commands; whether 3.9 works is row 10. |
| 3 | README has usage with a minimal working example | Met | Ran `python3 -m decisionkit.haggle demo`, `python3 -m decisionkit demo` and `python3 -m decisionkit products` with a temp `DK_HOME`: all exit 0 (steps 4 of `./verify.sh` and the drills run the same code). |
| 4 | README documents dev setup and the test command | Met | "Development" section lists `./verify.sh`, the unittest command, per-tool evaluation, `validate`, `drills`, `ops --help`; all run (row 44). |
| 5 | README has Contributing and License sections | Met | Both present; License points to `LICENSE`. |
| 6 | README optional parts: badges, features, configuration, docs links, roadmap, last reviewed date | Met | How it works, measured results, works with the other tools, limits, docs links and "Last reviewed: 2026-12-14" present; no badges because there is no CI to report. |
| 7 | README checked against the actual project state; stale parts flagged and updated | Met | Every command and file path in the README is checked by `tests/test_docs_refs.py` (step 1 of `./verify.sh`); the stated "Python 3.9 or newer" holds: `PYTHON=python3.9 ./verify.sh` passes all six steps (row 44). |
| 8 | README updated when features or usage change, with usage examples | Met | The entry points the README names (CLI, web page, HTTP API, SDK `decisionkit.sdk.Client`, Skill `skills/haggle/SKILL.md`) and the data location exist and are exercised by the tests; `tests/test_server.py` starts the server and calls it over HTTP. |
| 9 | When commands, agents or skills change, the README changes too | Met | `skills/haggle/SKILL.md` and its scripts are named in the README; the CLI subcommands are listed in `docs/haggle/README.md` (row 21). |
| 10 | README claims (numbers, local-only, install commands) reproduce from a clean clone; named license and links exist | Met | Numbers: `python3 -m decisionkit validate` passes (20 claims, 6 evidence files, 0 marked doc lines, every marked line in the README) and `./verify.sh` reruns the evaluation byte for byte. Local-only: no network call outside the switched-off live adapters. License and links: row 11 and row 20. |
| 11 | LICENSE file exists and matches the README and any manifest | Met | `LICENSE` is MIT, "Copyright (c) 2026 tony-workbench"; README says MIT; there is no package manifest. |
| 12 | CHANGELOG follows Keep a Changelog: Unreleased, typed sections, dated SemVer versions | Met | Header cites Keep a Changelog 1.1.0 and SemVer 2.0.0; `[Unreleased]`, then `[0.1.0] - 2026-12-13` with an `Added` section. |
| 13 | Changelog entries are user-facing, breaking changes first, issues and PRs linked | Met | Entries describe what each tool does for a user; first release, so no breaking changes and no issues or PRs exist to link. |
| 14 | CHANGELOG and version files updated before a release | Met | `decisionkit/__init__.py` `__version__ = "0.1.0"` matches the CHANGELOG's latest release; the split is under `[Unreleased]`. |
| 15 | .gitignore not trusted alone: no .env, editor folder, credential store or local database tracked | Met | `git ls-files` filtered for `.env`, `.dk-data`, `__pycache__`, `.pyc`, `.sqlite`, `.db`, `.idea`, `.vscode`, `.DS_Store`, `.mac-run`: nothing tracked. |
| 16 | No secrets in the tree or the history, including fake credential shapes in fixtures | Met | The history is one commit, so a tree scan is a history scan: every committed text file searched for AWS, Stripe, GitHub, GitLab, SendGrid, Slack, Anthropic, Twilio, Google API key and private-key shapes: no hits. |
| 17 | No machine or organization leakage: home paths, internal hostnames, private IPs | Met | Every committed text file except this one, which lists the patterns, searched for home paths, `C:\Users`, private IP ranges and `.internal`/`.corp`/`.lan` hosts: no hits; every email address is `.example`, `example.` or a noreply address. |
| 18 | Commit author emails reviewed before going public; each Co-Authored-By trailer becomes a contributor | Met | `git log --all --format='%an <%ae> / %cn <%ce>'` shows only `tony-workbench <tony-workbench@users.noreply.github.com>`; the one trailer is the owner's `Co-Authored-By` line. |
| 19 | Large binaries only if intentional; no file over the size limit | Met | Largest file 213.8 KB (`eval/haggle/regression_set.json`); 122 tracked files, 1.6 MB in all. |
| 20 | Docs: valid links, existing images, code blocks tagged with a language, consistent headings, alt text | Met | Every code block in the 15 project Markdown files has a language tag and every relative link resolves (checked by script). |
| 21 | Docs cover every public API, CLI flag and config option; docs build without warnings | Met | Every HTTP route of `decisionkit/haggle/` (14 routes) appears in `docs/haggle/` or the README, and every CLI subcommand (demo, evaluate, compare, samples, case-a, drill, receipts) is in `docs/haggle/README.md` (checked by script). |
| 22 | Add a focused regression test that fails without the fix | Not applicable | No bug fix is part of this content; the repository carries regression suites (`tests/test_haggle_regression.py`) and the evaluation's regression files in `eval/haggle/`. |
| 23 | No debug statements, unused imports or production TODOs | Met | No `breakpoint()`, `pdb`, TODO, FIXME or XXX in code, pages or styles (checked by script). |
| 24 | Inspect git status and diff before staging; review the staged diff before committing | Met | `git status --short` read before staging; `git diff --cached --name-only` read before committing and compared with the intended list. |
| 25 | Stage only intended files; never stage everything | Met | Staged by explicit path (`git add -- .gitignore CHANGELOG.md LICENSE README.md run_on_mac.sh verify.sh decisionkit docs eval evidence handoffs scripts site skills tests`), then `git diff --cached --name-only` compared with the intended list. |
| 26 | Stage everything automatically (`git add .`, `-A`, `commit -am`) | Overridden by owner rule | Owner stages explicit paths only (row 25). |
| 27 | Use patch staging (`git add -p`) for mixed files | Overridden by owner rule | Owner stages whole files by explicit path, non-interactively. |
| 28 | Hooks that stage every edited file or commit after every edit | Overridden by owner rule | One reviewed commit per round; no such hook is installed (`.git/hooks` holds only samples). |
| 29 | Do not commit scratch or task files | Met | No scratch files in the tree (no task notes, `*.local.json`, `.cache/`, `.dk-data/`, `__pycache__/` after cleanup). |
| 30 | Split work into several logical commits | Overridden by owner rule | Exactly one commit on `main`. |
| 31 | Each commit is one logical, working, revertible change; no unrelated changes mixed | Overridden by owner rule | The single commit holds the whole round by owner rule; it is a working tree (row 44). |
| 32 | Commit message uses Conventional Commits `type(scope): subject` | Overridden by owner rule | Message is one plain English sentence plus the trailer. |
| 33 | Prefix commit messages with an emoji | Overridden by owner rule | Plain sentence only. |
| 34 | Default message `chore: update code` when none is given | Overridden by owner rule | The owner's sentence is always written. |
| 35 | Subject in imperative mood, saying why rather than what | Met | Subject "Add Haggle, an offline check of a seller's quote against your budget": imperative verb, says what the repository is for. |
| 36 | Subject at most 72 characters | Met | The subject is 68 characters. |
| 37 | No trailing period on the subject; first letter capitalized | Met | Capitalized, no final period. |
| 38 | Add a body explaining what and why | Overridden by owner rule | Message is one sentence plus the trailer, no body. |
| 39 | Footers such as `BREAKING CHANGE:`, `Fixes #n`, task metadata | Overridden by owner rule | The only line after the sentence is the owner's trailer. |
| 40 | Generic co-author trailer plus a "Generated with Claude Code" line | Overridden by owner rule | The trailer is exactly `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`, with no extra line; checked with `git log -1 --format=%B`. |
| 41 | Setting that drops the co-author line | Overridden by owner rule | The owner requires the trailer. |
| 42 | Preserve existing authorship and trailers when taking over work | Not applicable | New repository with no earlier commits or other authors. |
| 43 | Show the proposed message and get confirmation before committing; verify with `git log -1` | Overridden by owner rule | The owner checks the result himself instead of confirming beforehand; `git log -1 --format=full` is still run after the commit. |
| 44 | Run lint, build and tests before committing; block on failure | Met | `./verify.sh` ended "All checks passed." on Python 3.13 and with `PYTHON=python3.9` (214 tests, the evaluation byte-identical, validate, demo, drills, English-only) before the commit; the cloud dry run of `run_on_mac.sh` passed 37 of 37 cases. Real Chrome on the Mac (round 6, 2026-12-14) failed one page, the over-budget sample: its price lines were a three-column table in a third of the page, so "Required service fee" and the quotes broke over two lines. The table is now two columns, the page check also fails a table of three or more columns squeezed under 420 px, and the dry run puts the old table back to show the page fails. Real Chrome on the Mac (round 7, 2026-12-16) then passed all 8 pages, with each picture looked at and no price cell broken over two lines. |
| 45 | Never skip hooks with `--no-verify` | Met | The commit command carries no `--no-verify`. |
| 46 | Amend the last commit to fix the message or add forgotten files | Overridden by owner rule | The owner's rule decides amending: every later round is amended into the one commit. |
| 47 | Never commit on main; create a branch first | Overridden by owner rule | The one commit lives on `main`. |
| 48 | Never push to main or develop | Overridden by owner rule | The owner pushes `main`. |
| 49 | Push the current branch with `git push -u origin <branch>` | Overridden by owner rule | One branch, `main`, kept at one commit: `git commit --amend` then `git push --force origin main`; a fresh clone shows one commit. The repository was created private and made public after real-browser round 5 on the Mac passed on 2026-12-14; it stays public, and every later change is checked by the cloud dry run and a Mac round before the forced push. |
| 50 | The agent never runs `git push` | Overridden by owner rule | The owner's workflow pushes once the round is done. |
| 51 | Do not push during a review loop; push only when asked | Met | This check pushed nothing; the push happens when the owner's round is complete. |
| 52 | Fetch or pull the latest base before starting; rebase when behind | Not applicable | New repository with no remote base yet. |
| 53 | After a rebase, push with `--force-with-lease` | Overridden by owner rule | Later rounds amend and force-push by owner rule (`--force-with-lease` recommended); the first push needs no force. |
| 54 | Never force-push | Overridden by owner rule | Owner keeps one commit by amend and force-push. |
| 55 | Fix each CI failure or review finding with a new commit | Overridden by owner rule | Fixes are amended into the one commit. |
| 56 | Merge to main, tag releases and delete branches (git-flow finish, release, hotfix) | Overridden by owner rule | No branches; the one commit is on `main`. |
| 57 | Release with a SemVer tag, version bump and separate release commit | Overridden by owner rule | No separate release commit; version 0.1.0 is already in `CHANGELOG.md` and `__version__`. |
| 58 | Before going public, audit the full history and author emails, then decide on any rewrite | Met | Before going public: `git rev-list --all --count` is 1; author check as in row 18; secret patterns as in row 16; path, IP and email patterns as in row 17. |
| 59 | Check whether a PR already exists and review the diff against the base | Overridden by owner rule | No pull request flow for this repository; the staged diff is reviewed in row 24. |
| 60 | Everything committed and pushed before opening a PR | Overridden by owner rule | No pull request; `git status --short` must be empty after the push. |
| 61 | Run tests before creating a PR | Overridden by owner rule | No pull request; tests run before the commit (row 44). |
| 62 | Open the PR as a draft | Overridden by owner rule | No pull request. |
| 63 | Open a ready (non-draft) PR so bots run | Overridden by owner rule | No pull request. |
| 64 | `gh pr create` without `--draft` | Overridden by owner rule | No pull request. |
| 65 | Use the repository's PR template exactly | Not applicable | No `.github/pull_request_template.md` and no pull request. |
| 66 | PR title follows conventions and says why it matters | Overridden by owner rule | No pull request. |
| 67 | PR body has a summary and a test plan | Overridden by owner rule | No pull request. |
| 68 | PR body opens with the problem, then the fix | Overridden by owner rule | No pull request. |
| 69 | PR body links the issue | Not applicable | No pull request and no issue. |
| 70 | PR body ends with a model and harness line | Overridden by owner rule | The commit carries only the owner's trailer. |
| 71 | Credit original contributors when continuing someone's work | Not applicable | No one else's work is continued. |
| 72 | Check titles, descriptions, comments and attachments for secrets and private details before posting | Met | No PR or comments. The commit message (one sentence plus trailer) holds no private detail or event name. |
| 73 | One PR per feature or fix; keep it small | Overridden by owner rule | One commit holds the whole round. |
| 74 | Labels by branch type; one to three reviewers | Overridden by owner rule | No pull request; the owner reviews himself. |
| 75 | Agent PR comments start with a note callout naming the model | Not applicable | No pull request comments. |
| 76 | Verify each bot or review finding; fix real ones, reply to the rest, then resolve | Not applicable | No pull request reviews or bots. |
| 77 | Implement every review recommendation now and post the review to GitHub | Overridden by owner rule | No pull request; nothing is posted outward. |
| 78 | Watch CI with one watcher and act only on events after the last push | Not applicable | No CI workflows (`.github/` absent). |
| 79 | Merge only when asked and the gate passes; never `--admin` | Overridden by owner rule | No pull request to merge. |
| 80 | Do not close another PR or change its base without permission | Not applicable | New repository with no pull requests. |
