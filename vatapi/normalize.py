"""Shared data model and money/date helpers.

Money is Decimal everywhere. Floats are never used for currency.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation

ZERO = Decimal("0")

# Matches "₹ 538.00", "₹929", "- ₹200", "Rs.195.00", "Rs. 463.83"
_AMOUNT_RE = re.compile(r"(-)?\s*(?:₹|Rs\.?)\s*([\d,]+(?:\.\d+)?)", re.IGNORECASE)


def parse_money(text: str | None) -> Decimal | None:
    """Parse a currency string to Decimal.

    Returns ZERO for "FREE". Returns None when there is no parseable number,
    which is how the junk "Line Separator ₹" row in Swiggy's 2026 template is
    rejected -- it carries a currency symbol but no digits.
    """
    if text is None:
        return None
    cleaned = text.strip()
    if not cleaned:
        return None
    if "free" in cleaned.lower():
        return ZERO
    m = _AMOUNT_RE.search(cleaned)
    if not m:
        return None
    sign, digits = m.groups()
    try:
        value = Decimal(digits.replace(",", ""))
    except InvalidOperation:
        return None
    return -value if sign else value


def parse_year_less_datetime(text: str, reference: datetime) -> datetime | None:
    """Parse Swiggy's 2026 timestamps, e.g. "Jul 18, 8:23 PM".

    These omit the year, so it is taken from the email's own Date header. When
    the parsed month sits far ahead of the reference month the order belongs to
    the previous calendar year (a late-December order mailed in January).
    """
    m = re.search(r"([A-Za-z]{3,9})\s+(\d{1,2}),\s*(\d{1,2}):(\d{2})\s*([AaPp][Mm])", text)
    if not m:
        return None
    month_s, day_s, hour_s, minute_s, meridiem = m.groups()
    for fmt in ("%b", "%B"):
        try:
            month = datetime.strptime(month_s[:3] if fmt == "%b" else month_s, fmt).month
            break
        except ValueError:
            continue
    else:
        return None

    hour = int(hour_s) % 12
    if meridiem.lower() == "pm":
        hour += 12

    year = reference.year
    if month - reference.month > 6:
        year -= 1
    elif reference.month - month > 6:
        year += 1

    try:
        return datetime(year, month, int(day_s), hour, int(minute_s))
    except ValueError:
        return None


def parse_full_datetime(text: str) -> datetime | None:
    """Parse Swiggy's legacy timestamps, e.g. "Tuesday, June 10, 2025 9:24 PM"."""
    cleaned = " ".join(text.split())
    for fmt in ("%A, %B %d, %Y %I:%M %p", "%B %d, %Y %I:%M %p", "%A, %b %d, %Y %I:%M %p"):
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
    return None


@dataclass
class Addon:
    name: str
    price: Decimal = ZERO


@dataclass
class LineItem:
    name: str
    qty: int = 1
    price: Decimal = ZERO
    addons: list[Addon] = field(default_factory=list)


@dataclass
class Order:
    """One food order parsed from a Swiggy receipt email."""

    order_id: str
    vertical: str  # food | gourmet | instamart | dineout
    merchant: str
    email_id: str
    email_date: datetime
    merchant_address: str | None = None
    placed_at: datetime | None = None
    delivered_at: datetime | None = None
    items: list[LineItem] = field(default_factory=list)
    item_total: Decimal = ZERO
    packaging: Decimal = ZERO
    platform_fee: Decimal = ZERO
    discount: Decimal = ZERO  # positive == amount saved
    coupon_code: str | None = None
    delivery_fee: Decimal = ZERO
    taxes: Decimal = ZERO
    total_paid: Decimal = ZERO
    payment_method: str | None = None
    distance_km: float | None = None
    template: str = "modern"  # modern | legacy

    @property
    def fees(self) -> Decimal:
        """Everything paid on top of food value: packaging + platform + delivery + tax."""
        return self.packaging + self.platform_fee + self.delivery_fee + self.taxes

    @property
    def occurred_at(self) -> datetime:
        return self.placed_at or self.delivered_at or self.email_date


@dataclass
class BankTxn:
    """One debit parsed from an HDFC alert email."""

    ref: str
    amount: Decimal
    merchant_raw: str
    instrument: str  # upi | credit_card
    txn_date: date
    email_id: str
    email_date: datetime
    vpa: str | None = None
    account: str | None = None
    txn_time: time | None = None
    platform: str | None = None  # swiggy | zomato | instamart | ...
    category: str = "unclassified"
    # Canonical name for display. One platform reaches the bank under many
    # spellings, so the raw string is kept for auditing and this is what the
    # dashboard groups on.
    merchant_display: str | None = None

    @property
    def display_name(self) -> str:
        return self.merchant_display or self.merchant_raw or "Unknown"
