"""Swiggy parser tests, anchored on two real receipts (one per template era)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest

from vatapi.parsers import swiggy

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def modern():
    return swiggy.parse(
        _load("swiggy_modern_delivered.html"),
        email_id="19f75e4bd5dc5129",
        email_date=datetime(2026, 7, 18, 15, 42, 32),
        subject="Your Swiggy Gourmet order was delivered on time",
    )


@pytest.fixture
def legacy():
    return swiggy.parse(
        _load("swiggy_legacy_delivered.html"),
        email_id="1975ab936173fdfe",
        email_date=datetime(2025, 6, 10, 16, 42, 56),
        subject="Your Swiggy order was delivered on time",
    )


# --- ground truth: the Jul 18 2026 Si Nonna's order -------------------------


def test_modern_totals_match_receipt(modern):
    assert modern.order_id == "243355986036637"
    assert modern.item_total == Decimal("929")
    assert modern.packaging == Decimal("43.95")
    assert modern.platform_fee == Decimal("17.58")
    assert modern.discount == Decimal("200")
    assert modern.coupon_code == "CELEBRATIONS"
    assert modern.delivery_fee == Decimal("0")
    assert modern.taxes == Decimal("40.65")
    assert modern.total_paid == Decimal("831")
    assert modern.payment_method == "bank"


def test_modern_metadata(modern):
    assert modern.template == "modern"
    assert modern.vertical == "gourmet"
    assert modern.merchant.startswith("Si Nonna")
    assert "Koramangala" in modern.merchant_address
    assert modern.distance_km == pytest.approx(1.2)


def test_modern_timestamps_infer_year_from_email(modern):
    assert modern.placed_at == datetime(2026, 7, 18, 20, 23)
    assert modern.delivered_at == datetime(2026, 7, 18, 21, 8)


def test_modern_items_and_addons(modern):
    assert len(modern.items) == 1
    item = modern.items[0]
    assert item.name == "Pizza 5 - Truffle Mushroom (12 Inch) (Del)"
    assert item.qty == 1
    assert item.price == Decimal("929")
    assert len(item.addons) == 1
    assert item.addons[0].name == "With Fresh Arugula"
    assert item.addons[0].price == Decimal("50")


def test_modern_ignores_line_separator_junk_row(modern):
    """The 2026 template has a spacer row carrying ₹ with no number."""
    assert all("separator" not in i.name.lower() for i in modern.items)


def test_modern_arithmetic_is_internally_consistent(modern):
    computed = modern.item_total + modern.fees - modern.discount
    assert abs(computed - modern.total_paid) <= Decimal("1.00")


# --- legacy template --------------------------------------------------------


def test_legacy_totals(legacy):
    assert legacy.order_id == "208540455615419"
    assert legacy.template == "legacy"
    assert legacy.item_total == Decimal("538.00")
    assert legacy.packaging == Decimal("20.00")
    assert legacy.platform_fee == Decimal("11.80")
    assert legacy.taxes == Decimal("27.90")
    assert legacy.delivery_fee == Decimal("0")
    assert legacy.total_paid == Decimal("598.00")
    assert legacy.discount == Decimal("0")


def test_legacy_metadata_and_timestamps(legacy):
    assert legacy.merchant == "Signature Combos"
    assert legacy.vertical == "food"
    assert legacy.placed_at == datetime(2025, 6, 10, 21, 24)
    assert legacy.delivered_at == datetime(2025, 6, 10, 22, 12)


def test_legacy_items_with_quantity_column(legacy):
    assert len(legacy.items) == 2
    assert legacy.items[0].name == "Rasam Rice+potato Fry"
    assert legacy.items[0].qty == 1
    assert legacy.items[0].price == Decimal("269")
    assert legacy.items[1].addons[0].name == "Aloo Fry"


def test_legacy_prefers_paid_via_over_order_total(legacy):
    """Both rows exist; the one naming the instrument wins."""
    assert legacy.payment_method == "bank"


# --- marketing rejection ----------------------------------------------------


def test_marketing_email_is_rejected():
    promo = """
    <html><body>
      <h1>Glow with the flow.</h1>
      <p>Switch between 3 light modes, starting at &#8377;99. Tap to know.</p>
      <a href="https://swiggy.com/app">Order now</a>
    </body></html>
    """
    assert swiggy.is_order_email(promo) is False
    assert swiggy.parse(promo, "x", datetime(2026, 7, 17)) is None


def test_order_id_alone_is_not_enough():
    """A promo quoting an order number but with no bill must not parse."""
    near_miss = "<html><body><p>Order No: 208540455615419 — rate your last order!</p></body></html>"
    assert swiggy.is_order_email(near_miss) is False


@pytest.mark.parametrize(
    "subject,body,expected",
    [
        ("Your Swiggy Instamart order was delivered", "Instamart", "instamart"),
        ("Your Swiggy Gourmet order was delivered", "Gourmet", "gourmet"),
        ("Your prebook offer booking", "Booking ID: 242060918585866", "dineout"),
        ("Your Swiggy order was delivered", "", "food"),
    ],
)
def test_vertical_detection(subject, body, expected):
    assert swiggy.detect_vertical(body, subject) == expected
