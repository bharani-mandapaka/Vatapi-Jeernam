"""Reconciliation tests.

The headline risk is double-counting: a Swiggy order arrives as both a receipt
email and a bank debit. These tests pin that down.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from vatapi.normalize import BankTxn, Order
from vatapi.reconcile import reconcile


def make_order(order_id="1", total="831", when=datetime(2026, 7, 18, 20, 23), vertical="food"):
    return Order(
        order_id=order_id,
        vertical=vertical,
        merchant="Si Nonna's",
        email_id=f"e{order_id}",
        email_date=when,
        placed_at=when,
        total_paid=Decimal(total),
        item_total=Decimal(total),
    )


def make_txn(ref="r1", amount="831", when=date(2026, 7, 18), platform="swiggy", category="delivery"):
    return BankTxn(
        ref=ref,
        amount=Decimal(amount),
        merchant_raw="Swiggy Limited",
        instrument="upi",
        txn_date=when,
        email_id=f"b{ref}",
        email_date=datetime.combine(when, datetime.min.time()),
        vpa="upiswiggy@icici",
        platform=platform,
        category=category,
    )


def total(events):
    return sum(e.amount for e in events)


def test_receipt_and_debit_collapse_to_one_event():
    events = reconcile([make_order()], [make_txn()])
    assert len(events) == 1
    assert events[0].source == "matched"
    assert total(events) == Decimal("831")


def test_no_double_counting_across_a_month():
    """Ten orders, each also debited. Total must be 10x, not 20x."""
    orders, txns = [], []
    for day in range(1, 11):
        when = datetime(2026, 7, day, 20, 0)
        orders.append(make_order(order_id=str(day), total="500", when=when))
        txns.append(make_txn(ref=str(day), amount="500", when=when.date()))

    events = reconcile(orders, txns)
    assert len(events) == 10
    assert total(events) == Decimal("5000")


def test_debit_posted_next_day_still_matches():
    events = reconcile([make_order()], [make_txn(when=date(2026, 7, 19))])
    assert len(events) == 1 and events[0].source == "matched"


def test_nearby_debit_of_a_different_amount_is_never_absorbed():
    """Regression: the exact mispairing seen on real data.

    An 831 receipt from 18 Jul was once matched to an unrelated 276 Swiggy debit
    from 17 Jul, erasing a genuine transaction. Proximity alone cannot imply
    identity for somebody who orders several times a week -- only amount can.
    """
    order = make_order(total="831", when=datetime(2026, 7, 18, 20, 23))
    unrelated = make_txn(ref="u1", amount="276", when=date(2026, 7, 17))

    events = reconcile([order], [unrelated])

    assert len(events) == 2, "the unrelated debit must survive as its own event"
    assert total(events) == Decimal("1107")
    assert {e.source for e in events} == {"receipt_only", "bank_only"}


def test_receipt_without_debit_is_still_counted():
    events = reconcile([make_order()], [])
    assert len(events) == 1
    assert events[0].source == "receipt_only"
    assert total(events) == Decimal("831")


def test_bank_only_spend_is_kept():
    """All Zomato spend looks like this -- a debit with no receipt email."""
    zomato = make_txn(ref="z1", amount="463.83", platform="zomato")
    zomato.merchant_raw = "ZOMATO"
    events = reconcile([], [zomato])
    assert len(events) == 1
    assert events[0].source == "bank_only"
    assert events[0].platform == "zomato"


def test_non_swiggy_debits_never_absorb_a_swiggy_receipt():
    zomato = make_txn(ref="z1", amount="831", platform="zomato")
    events = reconcile([make_order(total="831")], [zomato])
    assert len(events) == 2
    assert {e.source for e in events} == {"receipt_only", "bank_only"}


def test_one_debit_cannot_match_two_orders():
    a = make_order(order_id="a", total="500", when=datetime(2026, 7, 18, 12, 0))
    b = make_order(order_id="b", total="500", when=datetime(2026, 7, 18, 20, 0))
    events = reconcile([a, b], [make_txn(amount="500")])
    assert len(events) == 2
    assert sorted(e.source for e in events) == ["matched", "receipt_only"]
    assert total(events) == Decimal("1000")


def test_transfers_are_excluded_from_spend():
    transfer = make_txn(ref="t1", amount="45000", platform="transfer", category="transfer")
    events = reconcile([], [transfer])
    assert events == []


def test_vertical_maps_to_category():
    events = reconcile([make_order(vertical="instamart")], [])
    assert events[0].category == "quick_commerce"
    events = reconcile([make_order(vertical="dineout")], [])
    assert events[0].category == "dine_out"
