#!/usr/bin/env python
"""Fetch -> parse -> reconcile -> store -> render.

    python scripts/refresh.py --imap you@gmail.com --full   # app password, all history
    python scripts/refresh.py --imap you@gmail.com          # incremental
    python scripts/refresh.py                               # Gmail API instead
    python scripts/refresh.py --source dump.jsonl           # ingest a saved dump

Runs entirely locally. No email content is sent anywhere.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from vatapi import gmail_client, imap_client, insights, report, store  # noqa: E402
from vatapi.classify import Classifier  # noqa: E402
from vatapi.parsers import hdfc, swiggy  # noqa: E402
from vatapi.reconcile import reconcile  # noqa: E402

DB_PATH = ROOT / "data" / "vatapi.db"
OUT_PATH = ROOT / "out" / "report.html"
LAST_SYNC_KEY = "last_sync"


def _route(sender: str) -> str | None:
    low = (sender or "").lower()
    if "swiggy" in low:
        return "swiggy"
    if "hdfcbank" in low:
        return "hdfc"
    return None


def ingest(conn, emails, classifier: Classifier) -> dict:
    stats = {"seen": 0, "orders": 0, "txns": 0, "skipped": 0}
    for email in emails:
        stats["seen"] += 1
        kind = _route(email.sender)

        if kind == "swiggy":
            order = swiggy.parse(email.html, email.id, email.date, email.subject)
            if order:
                store.upsert_order(conn, order)
                stats["orders"] += 1
            else:
                stats["skipped"] += 1  # marketing, or an unparseable receipt
        elif kind == "hdfc":
            txn = hdfc.parse(email.html, email.id, email.date)
            if txn:
                store.upsert_txn(conn, classifier.classify(txn))
                stats["txns"] += 1
            else:
                stats["skipped"] += 1
        else:
            stats["skipped"] += 1

        store.mark_seen(conn, email.id, kind or "unknown")
    return stats


def from_jsonl(path: Path):
    """Ingest a saved dump. One JSON object per line."""
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            yield gmail_client.RawEmail(
                id=rec["id"],
                subject=rec.get("subject", ""),
                sender=rec.get("sender", ""),
                date=datetime.fromisoformat(rec["date"].replace("Z", "")),
                html=rec.get("html") or rec.get("body") or "",
            )


def from_imap(conn, user: str, full: bool):
    """Fetch over IMAP with a Google app password. Returns complete bodies."""
    since = None
    if not full:
        last = store.get_state(conn, LAST_SYNC_KEY)
        if last:
            since = (datetime.fromisoformat(last) - timedelta(days=5)).strftime("%d-%b-%Y")
    skip = store.seen_ids(conn) if not full else set()
    yield from imap_client.fetch(user, since=since, skip_ids=skip)


def from_gmail(conn, full: bool):
    service = gmail_client.build_service(ROOT / "credentials.json", ROOT / "token.json")
    since = None
    if not full:
        last = store.get_state(conn, LAST_SYNC_KEY)
        if last:
            # Re-scan a few days back: alerts can arrive after the order date.
            since = (datetime.fromisoformat(last) - timedelta(days=5)).strftime("%Y/%m/%d")
    skip = store.seen_ids(conn) if not full else set()

    for query in (gmail_client.SWIGGY_QUERY, gmail_client.HDFC_QUERY):
        yield from gmail_client.fetch(service, query, since=since, skip_ids=skip)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", help="Path to a .jsonl dump instead of live Gmail")
    ap.add_argument("--imap", metavar="EMAIL",
                    help="Fetch over IMAP with a Google app password (set "
                         "VATAPI_GMAIL_APP_PASSWORD, or be prompted)")
    ap.add_argument("--full", action="store_true", help="Re-read all mail, ignore watermark")
    ap.add_argument("--no-report", action="store_true", help="Sync only, skip rendering")
    args = ap.parse_args()

    conn = store.connect(DB_PATH)
    classifier = Classifier()

    if args.source:
        emails = from_jsonl(Path(args.source))
    elif args.imap:
        emails = from_imap(conn, args.imap, args.full)
    else:
        emails = from_gmail(conn, args.full)
    stats = ingest(conn, emails, classifier)
    store.set_state(conn, LAST_SYNC_KEY, datetime.now().isoformat())
    conn.commit()

    orders = store.load_orders(conn)
    txns = store.load_txns(conn)
    events = reconcile(orders, txns)
    metrics = insights.build(events, orders, txns)

    print(
        f"ingested {stats['seen']} emails -> "
        f"{stats['orders']} receipts, {stats['txns']} debits, {stats['skipped']} skipped"
    )
    print(
        f"stored: {len(orders)} orders, {len(txns)} transactions -> "
        f"{len(events)} spend events after de-duplication"
    )
    q = metrics["data_quality"]
    print(
        f"  matched {q['matched']} | receipt-only {q['receipt_only']} | bank-only {q['bank_only']}"
    )
    h = metrics["headline"]
    print(f"  food spend Rs {h['total_spend']:,.0f} across {h['order_count']} events")

    if not args.no_report:
        OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        report.render(events, OUT_PATH)
        print(f"wrote {OUT_PATH}")

    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
