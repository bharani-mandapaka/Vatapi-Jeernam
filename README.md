# Vatapi Jeernam

Food-spend intelligence built from the mail you already receive.

> *vātāpi jīrṇam* — "Vatapi has been digested." Agastya's line after the demon
> Vatapi, served to him as a meal, failed to survive the encounter.

Swiggy order receipts and HDFC transaction alerts are parsed locally into a
SQLite database, de-duplicated against each other, and rendered as a single
self-contained HTML dashboard.

## Why not the Swiggy / Zomato MCP servers?

Both exist and are official, but they are **ordering** surfaces — discovery,
menu, cart, checkout, live tracking. Neither documents a past-orders, receipts
or spend tool, and both are gated (Swiggy production access is invite-based
with a partner agreement; Zomato is personal-use-only and explicitly forbids
third-party apps built on it).

Email is the better source anyway. Swiggy receipts are fully itemised, and bank
alerts cover everything the apps cannot see: Zomato (which sends almost no
receipts), District, Zepto, and direct UPI payments to local restaurants and
tiffin centres. In practice a large share of food spend never touches a
delivery app at all.

## What it measures

The dashboard is interactive: a **date range** (presets plus a custom range) and
an **app filter** scope every figure on the page at once, so the stat tiles,
charts and tables can never disagree with each other. Aggregation runs in the
browser against an embedded event list — there is no server.

- Spend by month, stacked by channel — plus by app, by channel, by weekday
- **Convenience premium** — packaging, platform fee, delivery and tax as a
  share of the food itself
- **Coupon effectiveness** — which codes actually saved money, and how much
- Merchant leaderboard, most-ordered dishes, ordering times
- Food as a share of total classified outflow

## Setup

```bash
pip install -r requirements.txt
```

Then give it read-only access to Gmail. **IMAP with an app password is the
quickest route** and needs no Google Cloud project:

1. Google Account → Security → turn on **2-Step Verification** (if it isn't).
2. Search settings for **App passwords**, generate one named `vatapi`.
3. Run it — the password is prompted for, never passed as an argument:

```bash
python scripts/refresh.py --imap you@gmail.com --full
```

Set `VATAPI_GMAIL_APP_PASSWORD` instead if you'd rather not be prompted. The
password is read locally and sent only to `imap.gmail.com`; the mailbox is
opened `readonly=True`, so nothing is ever marked read or modified.

<details>
<summary>Gmail API alternative (OAuth, no app password)</summary>

1. In [Google Cloud Console](https://console.cloud.google.com/), create a
   project and enable the **Gmail API**.
2. Create an **OAuth client ID** of type *Desktop app*.
3. Download the JSON and save it as `credentials.json` in the repo root.

Then run `python scripts/refresh.py` with no `--imap`. The first run opens a
browser for consent and caches the grant in `token.json`. Both files are
gitignored. The scope requested is `gmail.readonly`.
</details>

## Use

```bash
python scripts/refresh.py          # incremental sync, then render
python scripts/refresh.py --full   # re-read everything
python scripts/refresh.py --no-report
```

Output lands in `out/report.html` — open it directly, or publish it as a
private Claude artifact for a stable URL.

Re-runs are incremental and idempotent: already-seen messages are skipped, and
re-ingesting one cannot create duplicate rows.

### Ingesting saved search results

`scripts/mcp_dump_to_jsonl.py` converts saved mail-search results into the
JSONL that `refresh.py --source` ingests. Useful for a first look, but not for
a real backfill:

- Snippets truncate before Swiggy's bill table, so **no itemisation**.
- Assistant connectors only persist a result to disk when it is large enough;
  smaller pages return inline and are lost. Whether a given page spills is not
  predictable, so coverage ends up patchy.

Use IMAP or the Gmail API for anything beyond a first look.

## How it avoids double-counting

Every Swiggy order is recorded twice — once as a receipt email, once as a bank
debit. Summing both roughly doubles reported spend.

Receipts and debits are paired **only when the amounts agree** (within a rupee)
and the dates are close. An earlier version also paired on platform-and-date
proximity, to catch orders part-paid from Swiggy Money; on real data that
immediately mispaired an ₹831 receipt with an unrelated ₹276 debit from the
previous day, erasing a genuine transaction. For anyone ordering several times
a week, near-in-time debits are the norm — proximity cannot imply identity.

Unmatched records are kept, never discarded: a debit with no receipt is real
spend, and a receipt with no debit is a real order. The residual is reported in
the dashboard's data-quality section rather than hidden.

## Classification

`config/merchants.yaml` maps VPAs and merchant names to platforms and
categories. Rule order matters — Instamart and Dineout precede the generic
Swiggy rule because their VPAs also contain `swiggy`.

Keyword heuristics catch direct-to-restaurant payments. They match **whole
words**: a bare `bar` substring once matched `BARBERCO STUDIO` and booked a
haircut as a restaurant meal.

Anything matching no rule is left `unclassified` and surfaced in the report's
review list — excluded from food totals rather than guessed in either
direction. Person-name UPI payees are the common case: some are local food
vendors, some are rent, and only you can tell them apart. Add them to the
config to fold them in.

## Layout

```
vatapi/
  gmail_client.py   OAuth + incremental fetch
  parsers/
    swiggy.py       receipts, both template eras
    hdfc.py         UPI and credit-card alerts
  classify.py       merchant -> platform / category
  reconcile.py      receipt <-> debit matching
  store.py          SQLite (money as TEXT, never float)
  insights.py       aggregates
  report.py         self-contained HTML
config/merchants.yaml
scripts/refresh.py
tests/
```

## Privacy

The repository is public; the data is not. `data/`, `out/`, `credentials.json`
and `token.json` are gitignored from the first commit. Email bodies are parsed
on your machine and never sent anywhere.

A generated report contains restaurant-level spend detail. Published artifacts
are private by default — treat the URL as sensitive.

## Tests

```bash
python -m pytest
```

Parser fixtures cover both Swiggy template eras and all three HDFC alert
formats. The Swiggy tests are anchored on a real receipt — item total ₹929,
packaging ₹43.95, platform fee ₹17.58, `CELEBRATIONS` −₹200, taxes ₹40.65,
total ₹831 — so a template change breaks the build loudly.
