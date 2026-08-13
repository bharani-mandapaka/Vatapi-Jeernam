"""Parse HDFC Bank debit-alert emails into `BankTxn` objects.

HDFC has changed both its sending domain and its alert wording over time --
older mail comes from `alerts@hdfcbank.net`, newer from
`alerts@hdfcbank.bank.in` -- so four shapes appear in practice:

1. **UPI to a merchant, current wording** -- "is debited from your account
   ending 0000 towards VPA <vpa> (<Merchant>)". Merchant in parentheses.
2. **UPI to a merchant, legacy wording** -- "has been debited from account
   **0000 to VPA <vpa> <Merchant>". No parentheses, different reference
   phrasing, and the account number sometimes masked with asterisks. This
   covers everything before roughly February 2026; missing it silently drops
   more than a year of history.
3. **UPI account-to-account** -- no merchant, just a masked destination
   account. Captured as a transfer so totals reconcile, never counted as spend.
4. **Credit card** -- names the merchant in caps but has no VPA. This is the
   only place much Zomato spend appears, since Zomato sends almost no receipts.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time

from bs4 import BeautifulSoup

from ..normalize import BankTxn, parse_money

_UPI_MERCHANT_RE = re.compile(
    r"Rs\.?\s*([\d,]+(?:\.\d+)?)\s*is\s+debited\s+from\s+your\s+account\s+ending\s+(\w+)"
    r".*?towards\s+VPA\s+(\S+?)\s*\(([^)]*)\)\s*on\s+(\d{2}-\d{2}-\d{2})",
    re.IGNORECASE | re.DOTALL,
)

# Legacy wording: no parentheses around the merchant, so it runs from after the
# VPA up to " on DD-MM-YY". The account may be masked with leading asterisks.
_UPI_VPA_RE = re.compile(
    r"Rs\.?\s*([\d,]+(?:\.\d+)?)\s*has\s+been\s+debited\s+from\s+account\s+(\**\w+)"
    r"\s+to\s+VPA\s+(\S+)\s+(.*?)\s+on\s+(\d{2}-\d{2}-\d{2})",
    re.IGNORECASE | re.DOTALL,
)

_UPI_TRANSFER_RE = re.compile(
    r"Rs\.?\s*([\d,]+(?:\.\d+)?)\s*has\s+been\s+debited\s+from\s+account\s+(\**\w+)"
    r"\s+to\s+account\s+(\**\w+)\s+on\s+(\d{2}-\d{2}-\d{2})",
    re.IGNORECASE | re.DOTALL,
)

# The reference number is matched separately and treated as optional: it sits at
# the very end of the alert, which is exactly where a truncated body gets cut.
# Dropping the whole transaction over a missing reference would lose real spend.
_UPI_REF_RE = re.compile(r"reference\s+(?:no\.?|number\s+is)\s*:?\s*(\d+)", re.IGNORECASE)

# Legacy credit-card wording. Note "Credit Card" is required: ATM withdrawals
# use a near-identical sentence with "Debit Card", and their trailing location
# is not a merchant.
_CARD_LEGACY_RE = re.compile(
    r"using\s+your\s+HDFC\s+Bank\s+Credit\s+Card\s+ending\s+(\w+)\s+for\s+"
    r"Rs\.?\s*([\d,]+(?:\.\d+)?)\s+at\s+(.+?)\s+on\s+"
    r"(\d{2}-\d{2}-\d{4})\s+(\d{2}:\d{2}:\d{2})",
    re.IGNORECASE | re.DOTALL,
)

# Card alerts vary in three independent ways: "has been debited" vs "is
# debited", Credit vs Debit card, and "towards <merchant>" vs "at <merchant>".
# One pattern covers all eight combinations.
_CARD_RE = re.compile(
    r"Rs\.?\s*([\d,]+(?:\.\d+)?)\s*(?:has\s+been|is)\s+debited\s+from\s+your\s+HDFC\s+Bank\s+"
    r"(?:Credit|Debit)\s+Card\s+ending\s+(\w+)\s+(?:towards|at)\s+(.+?)\s+on\s+"
    r"(\d{1,2}\s+\w{3},?\s+\d{4})\s+at\s+(\d{2}:\d{2}:\d{2})",
    re.IGNORECASE | re.DOTALL,
)

# Refunds and pre-auth reversals are not spend. They share enough wording with
# real debits to match otherwise, so they are rejected up front.
_NOT_SPEND_RE = re.compile(
    r"(transaction\s+reversal|is\s+successfully\s+credited|has\s+been\s+credited"
    r"|could\s+not\s+be\s+completed|payment\s+unsuccessful)",
    re.IGNORECASE,
)


def _to_text(html: str) -> str:
    if "<" in html and ">" in html:
        return BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    return " ".join(html.split())


def _parse_short_date(raw: str) -> date | None:
    """DD-MM-YY as used in UPI alerts."""
    try:
        return datetime.strptime(raw, "%d-%m-%y").date()
    except ValueError:
        return None


def _parse_card_date(raw: str) -> date | None:
    """'22 Jun, 2026' as used in credit-card alerts."""
    cleaned = " ".join(raw.replace(",", " ").split())
    for fmt in ("%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def parse(html: str, email_id: str, email_date: datetime) -> BankTxn | None:
    """Parse one HDFC alert email. Returns None when nothing matches."""
    text = _to_text(html)

    # Credits, refunds and reversals move money the other way. Counting them as
    # spend would inflate every total, so they are dropped before matching.
    if _NOT_SPEND_RE.search(text):
        return None

    if m := _UPI_MERCHANT_RE.search(text):
        amount, account, vpa, merchant, raw_date = m.groups()
        txn_date = _parse_short_date(raw_date)
        if txn_date is None:
            return None
        ref_m = _UPI_REF_RE.search(text)
        vpa = vpa.strip().rstrip(".")
        return BankTxn(
            ref=ref_m.group(1) if ref_m else f"upi:{txn_date.isoformat()}:{amount}:{vpa}",
            amount=parse_money(f"Rs.{amount}") or _zero(),
            merchant_raw=merchant.strip() or vpa,
            instrument="upi",
            txn_date=txn_date,
            email_id=email_id,
            email_date=email_date,
            vpa=vpa,
            account=account,
        )

    # Checked before the transfer pattern: both start "has been debited from
    # account", and only the "to VPA" / "to account" tail tells them apart.
    if m := _UPI_VPA_RE.search(text):
        amount, account, vpa, merchant, raw_date = m.groups()
        txn_date = _parse_short_date(raw_date)
        if txn_date is None:
            return None
        ref_m = _UPI_REF_RE.search(text)
        vpa = vpa.strip().rstrip(".")
        merchant = " ".join(merchant.split()).strip()
        return BankTxn(
            ref=ref_m.group(1) if ref_m else f"upi:{txn_date.isoformat()}:{amount}:{vpa}",
            amount=parse_money(f"Rs.{amount}") or _zero(),
            merchant_raw=merchant or vpa,
            instrument="upi",
            txn_date=txn_date,
            email_id=email_id,
            email_date=email_date,
            vpa=vpa,
            account=account.lstrip("*"),
        )

    if m := _UPI_TRANSFER_RE.search(text):
        amount, account, dest, raw_date = m.groups()
        txn_date = _parse_short_date(raw_date)
        if txn_date is None:
            return None
        ref_m = _UPI_REF_RE.search(text)
        return BankTxn(
            ref=ref_m.group(1) if ref_m else f"xfer:{txn_date.isoformat()}:{amount}:{dest}",
            amount=parse_money(f"Rs.{amount}") or _zero(),
            merchant_raw=f"Account transfer to {dest}",
            instrument="upi",
            txn_date=txn_date,
            email_id=email_id,
            email_date=email_date,
            account=account,
            platform="transfer",
            category="transfer",
        )

    if m := _CARD_RE.search(text):
        amount, card, merchant, raw_date, raw_time = m.groups()
        txn_date = _parse_card_date(raw_date)
        if txn_date is None:
            return None
        try:
            txn_time = datetime.strptime(raw_time, "%H:%M:%S").time()
        except ValueError:
            txn_time = None
        return BankTxn(
            # Card alerts carry no reference number; synthesise a stable one so
            # re-ingesting the same email cannot create a duplicate row.
            ref=f"card:{card}:{txn_date.isoformat()}:{raw_time}:{amount}",
            amount=parse_money(f"Rs.{amount}") or _zero(),
            merchant_raw=" ".join(merchant.split()),
            instrument="credit_card",
            txn_date=txn_date,
            email_id=email_id,
            email_date=email_date,
            account=card,
            txn_time=txn_time,
        )

    if m := _CARD_LEGACY_RE.search(text):
        card, amount, merchant, raw_date, raw_time = m.groups()
        try:
            txn_date = datetime.strptime(raw_date, "%d-%m-%Y").date()
            txn_time = datetime.strptime(raw_time, "%H:%M:%S").time()
        except ValueError:
            return None
        return BankTxn(
            ref=f"card:{card}:{txn_date.isoformat()}:{raw_time}:{amount}",
            amount=parse_money(f"Rs.{amount}") or _zero(),
            merchant_raw=" ".join(merchant.split()),
            instrument="credit_card",
            txn_date=txn_date,
            email_id=email_id,
            email_date=email_date,
            account=card,
            txn_time=txn_time,
        )

    return None


def _zero():
    from ..normalize import ZERO

    return ZERO
