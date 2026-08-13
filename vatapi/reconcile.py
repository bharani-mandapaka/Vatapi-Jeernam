"""Fold Swiggy receipts and bank debits into a single non-duplicated timeline.

Every Swiggy order is recorded twice -- once as an itemised receipt email and
once as a bank debit. Summing both sources naively roughly doubles reported
spend, which is the single largest correctness risk in this pipeline.

Matching is deliberately strict: a receipt pairs with a debit only when the
amounts agree (within a rupee of rounding) and the dates are close.

An earlier version also ran a "fuzzy" pass that paired a receipt with any
same-platform debit a day either side, to catch orders part-paid from Swiggy
Money. On real data that immediately mispaired an 831 receipt with an unrelated
276 debit from the previous day, silently erasing a genuine transaction. For
somebody ordering several times a week, near-in-time debits are the norm, so
proximity alone can never imply identity. Amount is the only reliable key.

The residual is reported rather than hidden: `bank_only` debits on a platform
that does send receipts are surfaced in the dashboard's data-quality section,
because that count is where a missing receipt -- or a part-wallet payment --
would show up.

Anything unmatched is kept, not discarded: a bank debit with no receipt is real
spend (all Zomato activity looks like this), and a receipt with no debit is a
real order paid by some instrument that sends no alert.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from .normalize import BankTxn, Order

# A debit can post a day or two after the order is placed.
_DATE_WINDOW = timedelta(days=3)
_EXACT_TOLERANCE = Decimal("1.00")


@dataclass
class SpendEvent:
    """One real-world spend, after de-duplication."""

    when: date
    amount: Decimal
    category: str
    merchant: str
    platform: str
    source: str  # matched | receipt_only | bank_only
    order: Order | None = None
    txn: BankTxn | None = None

    @property
    def has_detail(self) -> bool:
        return self.order is not None


def _platform_family(name: str | None) -> str:
    return (name or "").split("_")[0]


def reconcile(orders: list[Order], txns: list[BankTxn]) -> list[SpendEvent]:
    events: list[SpendEvent] = []
    used: set[int] = set()

    swiggy_txns = [
        (i, t) for i, t in enumerate(txns) if _platform_family(t.platform) == "swiggy"
    ]

    for order in orders:
        order_day = order.occurred_at.date()
        match_idx = _find_exact(order, order_day, swiggy_txns, used)

        if match_idx is not None:
            used.add(match_idx)
            events.append(
                SpendEvent(
                    when=order_day,
                    # The receipt total is authoritative: it is the full price of
                    # the order including any wallet-funded portion.
                    amount=order.total_paid,
                    category=_category_for_vertical(order.vertical),
                    merchant=order.merchant,
                    platform="swiggy",
                    source="matched",
                    order=order,
                    txn=txns[match_idx],
                )
            )
        else:
            events.append(
                SpendEvent(
                    when=order_day,
                    amount=order.total_paid,
                    category=_category_for_vertical(order.vertical),
                    merchant=order.merchant,
                    platform="swiggy",
                    source="receipt_only",
                    order=order,
                )
            )

    for i, txn in enumerate(txns):
        if i in used or txn.category == "transfer":
            continue
        events.append(
            SpendEvent(
                when=txn.txn_date,
                amount=txn.amount,
                category=txn.category,
                merchant=txn.display_name,
                platform=txn.platform or "other",
                source="bank_only",
                txn=txn,
            )
        )

    events.sort(key=lambda e: e.when)
    return events


def _find_exact(
    order: Order, order_day: date, candidates: list[tuple[int, BankTxn]], used: set[int]
) -> int | None:
    best: tuple[int, int] | None = None  # (day_delta, index)
    for i, txn in candidates:
        if i in used:
            continue
        delta = abs((txn.txn_date - order_day).days)
        if timedelta(days=delta) > _DATE_WINDOW:
            continue
        if abs(txn.amount - order.total_paid) > _EXACT_TOLERANCE:
            continue
        if best is None or delta < best[0]:
            best = (delta, i)
    return best[1] if best else None


def _category_for_vertical(vertical: str) -> str:
    return {
        "instamart": "quick_commerce",
        "dineout": "dine_out",
    }.get(vertical, "delivery")
