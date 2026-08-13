# Product Requirements Document: Vatapi Jeernam

**Author**: Bharani Mandapaka
**Date**: 2026-07-19
**Status**: Draft
**Repo**: https://github.com/bharani-mandapaka/Vatapi-Jeernam

> **Assumptions made without confirmation.** Four scoping decisions were taken to
> keep this document concrete. Overrule any of them and the phasing changes:
> **(a)** v1 generalises via a provider-adapter interface, shipping Indian
> adapters first, rather than staying HDFC-only or going country-agnostic;
> **(b)** the "one step" is an interactive first-run wizard, not a config file;
> **(c)** this is intended as a real open-source project others contribute to;
> **(d)** there will never be a hosted version, accounts, or telemetry.

---

## 1. Executive Summary

Vatapi Jeernam turns the transaction alerts and order receipts already sitting in
a person's inbox into a private, interactive dashboard of what they actually
spend on food. It runs entirely on the user's machine in one command.

It exists because **no app can show you this number.** Delivery platforms show
you their own slice; banks show you undifferentiated debits. The interesting
figure — total food spend across delivery apps, quick commerce, dining out and
direct payments to local restaurants — lives only in email, and only after
reconciling two sources that describe the same purchase differently.

The working prototype covers one person (HDFC Bank + Swiggy, India) across 31
months and 833 transactions. This PRD is about turning that into something a
stranger can clone and run.

## 2. Background & Context

### What prompted this

The original request was to connect Swiggy and Zomato MCP servers to analyse
spend. Investigation showed that path is closed: both servers exist and are
official, but they are **ordering** surfaces — discovery, cart, checkout,
tracking. Neither exposes order history or spend. Swiggy production access is
invite-based under a partner agreement; Zomato is personal-use-only and
explicitly forbids third-party apps built on it.

Email turned out to be a strictly better source, and the prototype proved it.

### What the prototype established

Four findings from building against 5,392 real emails shape the requirements
below:

1. **Bank alert formats are unstable and undocumented.** HDFC alone used two
   sender domains and four message wordings across the period. Missing one
   silently dropped a year of history — and the failure presents as "the data
   doesn't go back further," not as an error. **Adapter fragility is the
   defining technical risk of this product**, not parsing difficulty.

2. **Reconciliation must key on amount, never proximity.** Every platform order
   appears twice (receipt + bank debit). An early matcher that paired on
   platform-and-date proximity mispaired an ₹831 receipt with an unrelated ₹276
   debit from the previous day, erasing a real transaction. Strict amount
   matching then achieved a **98.6% match rate** (288 of 292) at full scale.

3. **A large share of food spend never touches a delivery app.** For the
   prototype user, direct-to-restaurant UPI payments were ₹30,212 — 6.5% of
   food spend, and completely invisible to Swiggy and Zomato.

4. **Classification must refuse to guess.** UPI payee names are frequently just
   a person's name, which may be a tiffin vendor or a landlord. Guessing in
   either direction produces a confidently wrong number. Unmatched merchants are
   surfaced for review instead.

### Prior art

Indian personal-finance apps (Walnut, Money View, ET Money) parse SMS alerts,
but require account creation, upload data to a server, and have historically
monetised the resulting dataset. Spreadsheet exports from delivery apps cover
one platform each and omit fees. **Nothing local-first, cross-platform and
inspectable appears to exist.** That gap is the product.

## 3. Objectives & Success Metrics

### Goals

1. **One command, no reading.** A new user goes from `git clone` to an open
   dashboard without opening documentation.
2. **Correct by construction, or visibly incomplete.** The tool never reports a
   confident total it cannot substantiate. Gaps in collection are rendered as
   gaps, not as low months.
3. **Extensible by strangers.** Adding a bank or merchant means writing one
   adapter and one fixture, touching no core code.
4. **Privacy as an architectural property, not a promise.** There is no server
   to leak from.

### Non-Goals

1. **No hosted service, accounts, or telemetry — ever.** A backend would
   invalidate the only claim that matters. This is not a phase-2 item; it is
   permanently out of scope.
2. **No budgeting, targets, nudges, or recommendations.** The tool describes
   spending; it does not advise on it. Straying into "you should spend less"
   invites financial-advice framing and undermines the analytical posture.
3. **No ordering, cart, or platform automation.** Read-only, always.
4. **No SMS or bank-statement PDF ingestion in v1.** Email is a single coherent
   surface; adding channels multiplies adapter surface before the adapter
   contract is proven.
5. **No non-Gmail mail providers in v1.** IMAP generalises later; Gmail is where
   validation exists today.

### Success Metrics

| Metric | Current | Target | Measurement |
|---|---|---|---|
| Time from clone to rendered dashboard | ~15 min (manual, documented) | **< 5 min**, ≤ 1 command + password paste | Timed first-run on a clean machine |
| Alert emails parsed from a supported bank | 100% HDFC (after 4 format fixes) | **≥ 98%** per supported bank | `unparsed / total` counter emitted by every run |
| Food spend left `unclassified` | Not measured | **≤ 15%** of food-plausible debits | Review-bucket total ÷ classified total |
| Reconciliation false-match rate | 0 observed | **0** | Amount equality is the key; any match with unequal amounts is a defect |
| Setup abandonment | Unknown | **< 20%** of starts fail to reach a dashboard | Wizard exit-code telemetry — *local log only, never transmitted* |
| Community adapters merged | 0 | **≥ 3 banks** contributed by non-authors within 6 months of v1 | GitHub |

## 4. Target Users & Segments

**Primary — the instrumented individual (India).** Orders food several times a
week across two or more platforms, pays local vendors by UPI, receives bank
alerts by email, and is comfortable running a command. Wants a number nobody
will sell them. Prototype user is the archetype: 833 transactions across 31
months, seven platforms, ₹4.08L.

**Secondary — the privacy-refusing quantified-self user.** Would use a
commercial app but will not hand a third party their transaction history. Values
that the code is inspectable and the data never moves more than the tool's claims
about accuracy.

**Tertiary — the developer-as-user.** Arrives for the parsing problem, stays
because it works. This is the segment that writes adapters, and the only
realistic source of coverage beyond the authors' own banks.

**Explicitly not targeted:** users wanting a mobile app, users without email
alerts enabled, users outside India (v1), and users seeking budgeting advice.

## 5. User Stories & Requirements

### P0 — Must Have

| # | User Story | Acceptance Criteria |
|---|---|---|
| 1 | As a new user, I run one command and get a dashboard, without reading docs. | `python -m vatapi` on a fresh clone: creates a venv or verifies deps, detects first run, prompts for email + app password, fetches, parses, renders, opens the browser. No other command is required. Re-running syncs incrementally. |
| 2 | As a user whose bank isn't hardcoded, the tool figures out which providers I use. | On first run the tool samples the mailbox, reports which known bank and merchant adapters matched with counts, and asks the user to confirm before a full fetch. Unrecognised high-volume senders are reported as "possible unsupported provider." |
| 3 | As a user, I am never shown a total the tool cannot substantiate. | Months with no ingested mail render as visually distinct gaps, never as zero-spend. Every derived metric states the sample it rests on. Unclassified merchants are excluded from food totals and listed for review. |
| 4 | As a privacy-motivated user, I can verify nothing leaves my machine. | No network calls except to the configured mail host. No analytics library. `data/`, `out/`, and all credential files gitignored from the first commit. README states the network surface explicitly. |
| 5 | As a contributor, I can add my bank without touching core code. | A documented `BankAdapter` interface: given an email, return `BankTxn | None`. Registration by entry point or directory drop-in. A new adapter plus one fixture makes the test suite cover it. |
| 6 | As a user, I can see spend over time and switch what's measured. | Monthly trend chart with metric switching (total, orders, average order, fees, savings), range presets, and a moving average. All filters scope every figure on the page simultaneously. |
| 7 | As a user with a partial mailbox, incremental sync never duplicates or loses data. | Re-running is idempotent; already-seen message IDs are skipped; upserts are keyed so double-ingestion cannot create duplicate rows. Verified by a test that ingests the same corpus twice. |

### P1 — Should Have

| # | User Story | Acceptance Criteria |
|---|---|---|
| 8 | As a user of a bank other than HDFC, my alerts parse. | Adapters for ICICI, Axis, SBI and Kotak, each with fixtures drawn from real (redacted) alerts. Each meets the ≥98% parse target. |
| 9 | As a user of other delivery apps, my receipts are itemised. | Merchant adapters for Zomato, Zepto, Blinkit and Instamart receipt emails, where those emails carry itemisation. |
| 10 | As a user, I can correct a misclassified merchant without editing code. | Unclassified merchants are listed in the dashboard with a copyable YAML snippet; editing `config/merchants.yaml` and re-running reclassifies historically. |
| 11 | As a user, I can export the underlying data. | `--export csv|json` writes the reconciled event list for use elsewhere. |
| 12 | As a contributor, I know my adapter didn't break anything. | CI runs the full suite on PRs. Adapter fixtures are mandatory for new adapters. |

### P2 — Nice to Have / Future

| # | User Story | Acceptance Criteria |
|---|---|---|
| 13 | As a user, I can analyse categories beyond food. | The category taxonomy becomes configurable; the food-specific framing is one preset among several. |
| 14 | As a non-Gmail user, I can use my own IMAP host. | Host and port configurable; validated against at least one non-Gmail provider. |
| 15 | As a user, the tool warns me when a provider changes its format. | A parse-rate regression on incremental sync emits a warning naming the sender — turning the prototype's silent-data-loss failure mode into a loud one. |
| 16 | As a user, I get a shareable dashboard link. | Documented path for publishing `out/report.html` as a private artifact, with an explicit warning about the sensitivity of the URL. |

## 6. Solution Overview

### Architecture

The existing pipeline stays; the change is generalising its edges.

```
mail source ──> adapter registry ──> normalize ──> reconcile ──> store ──> render
 (IMAP/API)      bank + merchant      BankTxn      amount-keyed  SQLite   self-contained
                     adapters          Order        matching              HTML
```

**Key design decisions**

- **Adapters own format volatility; core owns correctness.** Reconciliation,
  storage and rendering never learn a bank's wording. This is what makes
  community contribution viable — the risky, changeable part is isolated to one
  file per provider.
- **Amount is the reconciliation key.** Non-negotiable, per the prototype's
  false-match incident. Unmatched records on both sides are retained and
  reported.
- **Money is `Decimal`, stored as `TEXT`.** SQLite's `REAL` is a float and
  silently corrupts currency.
- **Aggregation happens in the browser** against an embedded event list, so
  filters can never produce disagreeing figures, and the artifact needs no
  server.
- **Refusal over guessing.** Unmatched merchants stay unclassified and visible.

### The one-step experience

```
$ python -m vatapi

  Vatapi Jeernam — first run
  ✓ Python 3.11, dependencies present
  ? Gmail address: you@gmail.com
  ? App password (hidden, see docs/APP_PASSWORD.md): ****
  ✓ Connected. Sampling mailbox…
  ✓ Found: HDFC Bank (2,185 alerts) · Swiggy (293 receipts) · Zomato (126 debits)
  ⚠ Unrecognised frequent sender: alerts@icicibank.com (412) — adapter wanted
  ? Fetch all history? [Y/n]
  ✓ 5,392 emails → 833 food events across 31 months
  ✓ out/report.html — opening…
```

Subsequent runs take the same command and sync incrementally.

### Technical risks

| Risk | Mitigation |
|---|---|
| A bank changes its wording; data silently stops parsing | P2 #15 parse-rate regression warning. Until then, every run prints an unparsed count. |
| Contributors can't share real fixtures (they contain personal data) | Ship a redaction helper that strips amounts, names and account digits while preserving structure. |
| Gmail restricts app passwords | Gmail API path already exists as a fallback and stays maintained. |
| Adapter interface churns and breaks contributions | Version the interface; don't publicise contribution until after the second and third adapters have shaken it out. |

## 7. Open Questions

| Question | Owner | Deadline |
|---|---|---|
| Which bank has the second-largest share among likely users — ICICI or SBI? Determines adapter order after HDFC. | Bharani | Before Phase 2 |
| Can contributors legally share redacted bank-alert fixtures, or does that need synthetic reconstruction? | Bharani | Before opening contributions |
| Is `pip install vatapi` worth the packaging burden, or is clone-and-run sufficient for the target user? | Bharani | Before Phase 3 |
| Should the four assumptions at the top of this document stand? | Bharani | Before Phase 1 starts |
| Does the category taxonomy generalise beyond food (P2 #13), or is food-specificity the point? | Bharani | Post-v1 |

## 8. Timeline & Phasing

### Phase 1 — Make it runnable by one stranger *(the v1 bar)*

P0 #1–#7. Extract the `BankAdapter` / `MerchantAdapter` interfaces from the
existing HDFC and Swiggy parsers without changing their behaviour — the 60
existing tests are the regression net. Build the first-run wizard. Write the app
password guide. Ship with HDFC + Swiggy only, but through the adapter contract.

*Exit criterion: someone who is not the author, with an HDFC account, reaches a
dashboard in under five minutes without asking a question.*

### Phase 2 — Make it runnable by most people in India

P1 #8–#12. Four more bank adapters, four more merchant adapters, CI, export, and
in-dashboard reclassification. Each adapter is a test of whether the Phase 1
contract actually holds; expect to revise it during this phase, which is why
contribution docs come after.

*Exit criterion: parse rate ≥ 98% for every shipped bank, on real mailboxes.*

### Phase 3 — Make it contributable

Freeze and document the adapter interface, add contribution guide, issue
templates for "unsupported bank", and the redaction helper. Announce.

*Exit criterion: an adapter merged from someone the authors don't know.*

### Deliberately unscheduled

P2 items, and everything in Non-Goals. The temptation after Phase 3 will be a
hosted version "for convenience." That is the one change that would destroy the
product's only durable advantage.
