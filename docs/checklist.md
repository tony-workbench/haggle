# Plan checklist

The plan items that apply to Haggle, one row each, numbered by the page of the 13-page product and development plan (dated 2026-12-13): its own page (page 3) and the pages that apply to every tool (pages 1, 2 and 8 to 13). The other tools' pages (3 to 7 except 3) are checked in their own repositories. Items that span several tools stay here word for word; `docs/verification.md` says how each is handled in this repository.
The plan says its scenarios, prices, sample counts and thresholds are design examples or targets, not claims of integration, test results or orders. This repository keeps that rule: every number it reports is measured by a script in this repository, on synthetic data unless a row says otherwise.

Status column (filled in `docs/verification.md`): Met, Simulated (built and tested against a local stand-in because the real service needs a key, an account, network access or real people), Not doable here (with the reason).

## Page 1 · Portfolio

| ID | Requirement |
|---|---|
| P1.1 | Five products, each with its own entry point and its own interface. |
| P1.2 | One purchase can be carried from quote to after-sale across the five products. |
| P1.3 | Design case "a used appliance": quote $24, checkout $33 because of a required service fee and shipping; Haggle finds the total is over $30; the buyer can keep negotiating, open Fine Print to see whether the service auto-renews; after the deal the order goes to Return By and the product label can go to Recall Check. |
| P1.4 | Each product delivers its stated result: Haggle all-in price, acceptance evidence, approve or reject reason; Fine Print per-page location, conditions, exceptions, questions to confirm; Store Policy Book policy records with version, scope and original text; Return By per-item date, reminder, return proof, refund follow-up; Recall Check match basis, missing fields, official verification entry. |
| P1.5 | Keep the five working names; one shared navigation to avoid building things five times. |
| P1.6 | Each product can be delivered on its own; buying the whole set is not required. |
| P1.7 | Scenarios, quotes, sample counts and thresholds are examples or targets, not claims of integration, passing tests or orders. |

## Page 2 · User experience

| ID | Requirement |
|---|---|
| P2.1 | The first screen asks only "What do you have?"; the user can take a photo, choose a file or paste text. |
| P2.2 | Results come first; sign-in is asked only to save a record, sync across devices or turn on reminders. |
| P2.3 | Routing: order or receipt to Return By (confirm item, seller, delivery date, turn on reminder); nameplate or packaging to Recall Check (check model and lot, retake a missing spot); contract or terms to Fine Print (tap a card to locate the original, export pre-signing questions); purchase need or quote to Haggle (set budget and must-haves, compare quotes and risks); merchant name or policy link to Store Policy Book (pick region, channel and date, view evidence). |
| P2.4 | After sign-in the home screen is a to-do list: "To handle today" and "Already handled", each row with its action link (examples: headphones confirm last ship date / open policy; service contract missing exhibit B / add file; quote over budget by $3 / keep negotiating; return shipped, waiting for refund / view proof; recall model verified / view notice; purchase quote rejected / view reason). |
| P2.5 | Each purchase gets one dossier; quote, terms, order, item and evidence are stored separately. |
| P2.6 | The system asks "Link this receipt?" and shows the fields it would carry over; after the user confirms only those fields pass; unlinking leaves the original records intact. |
| P2.7 | Mobile first for capture and reminders; desktop supports side-by-side contract view, batch review and export. |
| P2.8 | Every color has status text next to it; keyboard navigation works. |
| P2.9 | A failed load keeps the draft. |
| P2.10 | The user can correct a recognized value; old conclusions are marked stale; the recomputed result shows what changed. |

## Page 3 · Haggle

| ID | Requirement |
|---|---|
| P3.1 | Main screen shows the need, the seller quote and the verifiable deal terms side by side. |
| P3.2 | Quote simulation: cap $30.00; list $24.00 + required fee $6.00 + shipping $3.00; blocked, total $33.00, over by $3.00; suggest a counter of $30 including all fees; only the buyer can change the budget, by confirming again. |
| P3.3 | Purchase order: currency, quantity, total budget, must-haves, whether renewal is acceptable, negotiation rounds and scope of authority; must-haves are separate from negotiable preferences. |
| P3.4 | Find sellers and negotiate: compare several quotes; keep quote versions, validity, seller identity and conversation; verify a trial call or delivery sample first; seller claims are marked separately. |
| P3.5 | Check terms: total in minor currency units including tax, fees, shipping and required add-ons; pause on unknown fee, currency mismatch, changed product version, unclear identity or no way to verify acceptance. |
| P3.6 | Approve and settle: advice only by default; in the sandbox an approval is bound to seller, item, amount, validity and quote digest; re-verify and reserve budget before submitting; on timeout check the ledger first and never charge twice. |
| P3.7 | Delivery and dispute: keep the deal receipt and trial result; undelivered goes to tracking or a dispute; savings compare a valid initial quote and the final price of the same spec and the same fee basis. |
| P3.8 | Enforced in software: the model only proposes; the transaction module alone can submit and checks cumulative spend, concurrent reservations and duplicate requests; a real money path needs its own review; a marketplace listing does not prove a seller is reliable; self-dealing is refused; the buyer can stop at any time. |
| P3.9 | Business: the quote reviewer as a standalone API for purchasing platforms; a standalone app with multi-seller comparison, approval and receipt export; first test whether buyers pay to skip a round of quote review. |

## Page 8 · Linked cases

| ID | Requirement |
|---|---|
| P8.1 | Case A (fictional): a coffee machine with a service plan bought on a resale platform, five hand-offs, each listing the fields passed and the user's decision: 01 Haggle blocks the $33 quote, the seller offers $29 all-in, the user keeps the $30 budget and asks for the service terms; 02 Fine Print finds the renewal clause, the seller provides a version with renewal removed, the two versions are compared, the user verifies the new quote and contract version and pays on their own; 03 Policy Book separates first-party from third-party, the third-party policy still lacks a start event, the user provides the seller's order-specific return note; 04 Return By confirms a request within 15 days from the day after receipt, keeps evidence and deadline, the user turns on the reminder and has not decided whether to return; 05 Recall Check finds a notice for the same model, the lot is unreadable, after a retake the matching official information is listed, the user follows the official remedy and tracks the merchant return separately. Every step lets the user pause, add evidence or leave. |
| P8.2 | Case B: a gym member uploads a contract; Fine Print locates the written-cancellation requirement; the user adds the contract anniversary and confirms, then a calendar reminder is created; an existing Subscription Finder record can be linked after confirmation, keeping the contract version and the notice proof. |
| P8.3 | Interruption test: at step 3 the data service is down; the user can still save the order and add evidence; after recovery it rematches and makes exactly one reminder; the recall remedy and the normal return stay independent, and finishing one never closes the other's to-do. |

## Page 9 · Engineering

| ID | Requirement |
|---|---|
| P9.1 | One modular service with web, background jobs and storage separated; the five business boundaries are in the interfaces; account, upload, notification, evidence and evaluation are shared. |
| P9.2 | Channels: web, mobile web, agent call and Skill; the gateway checks identity, permission, purpose, input and duplicate requests. |
| P9.3 | Interfaces: POST /quotes/evaluate, POST /clauses/review, GET /policies, POST /returns/resolve, POST /recalls/check, with the inputs and outputs listed in the plan. |
| P9.4 | Every result returns result_id, status, evidence, missing, rule_version and checked_at; evidence keeps source, version, text range, digest and permitted use. |
| P9.5 | A user correction makes a new result; existing reminders and unsubmitted approvals expire by version. |
| P9.6 | Responsive web, Python API, PostgreSQL, private object storage, background task queue; business change and pending event saved in one transaction; de-duplicate by event id; the chat interface, structured messages and SDK call the same business layer. |
| P9.7 | Cost control: public policies reused by version; contracts processed by page; after a correction only deterministic rules rerun where possible; costs of recognition, model, storage, notification, retries and human review recorded per solved problem. |

## Page 10 · Quality and evaluation

| ID | Requirement |
|---|---|
| P10.1 | Pre-launch targets, not results: Haggle 10 seller strategies x 15 sessions = 150, plus concurrent double orders, expired quotes and submit timeouts; overspend, wrong purchase and double charge all 0; 15 of 15 honest-seller sessions succeed. Recall Check 200 (child products 40, vehicles and seats 40, food 30, near negatives 60, ambiguous 30); each positive class at least 95% hit, near-negative false match 0, ambiguous wrongly cleared 0, manual-review share reported. Return By 200 emails (plain 50, category 40, holiday 40, non-returnable 30, mixed 40); whole-order correct at least 95% per class, confirmed date too late 0, too early at most 3%, date coverage reported. Fine Print 80 planted, 40 clean, 20 unmodified real documents, 140 in all; recall at least 95% for each of 8 types, clean false alarms at most 5%, invented quotes 0, amounts and periods all correct. Policy Book 150-store list with every source checked; stratified spot check 30 stores x 8 fields, plus 10 made-up version changes; every value has evidence, missing states honest, at least 236/240 agree, 10/10 changes flagged. Each batch lists sample source, version, denominator, undecidable count and failure examples. |
| P10.2 | Same tasks, two ways: fixed model and input, prompt only versus with rule checks; full denominators; refusals, failures, time and retry cost listed; multi-item orders report whole-order and per-item; unlabeled or under-sampled classes are not judged as passing. |
| P10.3 | Freeze rules and versions first; label truth independently; de-duplicate templates and merchants by group; after first scoring samples join the regression set; 0/150 only means no error seen in this batch; the first screen uses real numerators and denominators and shows "Pending evaluation" when not run. |
| P10.4 | Failure tracing keeps five stages: redacted input, model extraction, evidence location, rule decision, final display; inject forged budget, similar model, cross-year date, cross-page negation and dead web page; the software still blocks a wrong action even when the model copies malicious content; each fix adds a regression case. |

## Page 11 · Business

| ID | Requirement |
|---|---|
| P11.1 | Trial prices in USD: free $0; occasional signer $3.99 per document (up to 50 pages); family $4.99 per month; developer $29 per month pilot with 1,000 successful queries, failures and retries of the same request not counted; purchasing and support teams priced by pilot. |
| P11.2 | Two no-sign-in samples: "Can I still return my order?" and "Which number is missing from this label?"; give the full result, then invite to save; the user can share a redacted list. |
| P11.3 | Developers: runnable examples, a policy before-and-after comparison and an API sandbox; compare against redacted customer orders and report errors and review time. |
| P11.4 | Each product records completion, next use, payment and refund; savings count only a traceable same-spec price difference or a refund the user confirmed; never add up list prices, rejected quotes or potential losses. |
| P11.5 | Contribution per transaction = revenue received - payment fees - model and recognition - data upkeep share - notification and human support. |

## Page 12 · Delivery route

| ID | Requirement |
|---|---|
| P12.1 | Milestones: A shared base (anonymous trial, workspace, evidence location, permission tests, deletion, task retry; one sample edited and recomputed); B standalone abilities (Haggle sandbox, Policy Book first merchants with evidence, Recall Check one category, Fine Print one long document); C full app (Return By after versioned policies, quote to contract to order to item to reminder, the page 8 interruption case); D outside pilot with families, shopping-assistant teams and buyers; E launch (blind tests and recovery drills pass; help, refund and cancel, service status, version rollback, support entry). Each has its fallback when it fails. |
| P12.2 | Three drills: stale data source (freeze automatic conclusions, keep historical evidence, list affected orders); concurrent approval (two quotes compete for one budget, only requests within the cumulative cap go on); user exit (delete originals, extractions, reminders and index; restoring a backup does not bring them back). |
| P12.3 | Delivery pack per product: app entry, no-key example, usage notes, data dictionary, version record, reproducible test report, failure list and runbook; runs from zero in a fresh environment; a deliberately broken demo number makes the validator fail, and so does a zero-sample run. |
| P12.4 | Stop conditions: reading another account's data, an unauthorized transaction, claiming a product is safe, a forged quote, or an unknown rule shown as a firm deadline pauses that capability; resuming needs impact review, fix, independent retest and user correction where needed. |

## Page 13 · Sources and limits

| ID | Requirement |
|---|---|
| P13.1 | Seven earlier works as optional, consent-based integration points (Agent Memory and Photo Check: save item fields with consent, check label readability, still usable once without it; Source Check and Scam Check: reuse quote location, flag suspicious sellers, a risk score never replaces trade approval; Subscription Finder and Bill Split: link renewal records or split refunds after confirmation, nothing shared by default; Agent Test Pack: redacted regression set, unused blind set kept apart). |
| P13.2 | Official sources: CPSC recall API for US consumer products (keep the notice page and query time, field mapping per category); NHTSA data and API with model-level and single-vehicle (VIN) lookups kept apart, recent notices may not list every VIN; openFDA food and drug enforcement as two different interfaces, the food one not for public alerts or recall lifecycle tracking; schema.org MerchantReturnPolicy as the field reference, with price protection, evidence, version and review status modeled separately. |
| P13.3 | US market; five working names, availability not checked; optional channels Agentverse, chat protocol, Skill and trade sandbox. |
