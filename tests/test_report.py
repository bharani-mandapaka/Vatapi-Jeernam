"""Smoke tests for the rendered dashboard.

The page computes its own aggregates in the browser, so these check the
contract between Python and that JavaScript: the payload shape, and the
invariants the artifact CSP and the theming rules depend on.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from decimal import Decimal

import pytest

from vatapi import report
from vatapi.normalize import LineItem, Order
from vatapi.reconcile import SpendEvent


def make_event(when=date(2026, 7, 18), amount="831", category="delivery",
               platform="swiggy", source="matched", with_order=False):
    order = None
    if with_order:
        order = Order(
            order_id="243355986036637",
            vertical="gourmet",
            merchant="Si Nonna's",
            email_id="e1",
            email_date=datetime(2026, 7, 18, 15, 42),
            placed_at=datetime(2026, 7, 18, 20, 23),
            items=[LineItem("Truffle Mushroom Pizza", 1, Decimal("929"))],
            item_total=Decimal("929"),
            packaging=Decimal("43.95"),
            platform_fee=Decimal("17.58"),
            discount=Decimal("200"),
            coupon_code="CELEBRATIONS",
            taxes=Decimal("40.65"),
            total_paid=Decimal("831"),
        )
    return SpendEvent(
        when=when, amount=Decimal(amount), category=category,
        merchant="Si Nonna's", platform=platform, source=source, order=order,
    )


@pytest.fixture
def rendered(tmp_path):
    events = [
        make_event(with_order=True),
        make_event(date(2026, 6, 22), "463.83", "delivery", "zomato", "bank_only"),
        make_event(date(2026, 5, 3), "769", "quick_commerce", "swiggy_instamart", "bank_only"),
        make_event(date(2026, 4, 2), "9999", "non_food", "other", "bank_only"),
    ]
    path = report.render(events, tmp_path / "report.html")
    return path.read_text(encoding="utf-8")


def _payload(html: str) -> dict:
    m = re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)
    assert m, "data payload missing"
    return json.loads(m.group(1))


def test_non_food_is_excluded_from_the_payload(rendered):
    data = _payload(rendered)
    assert len(data["events"]) == 3
    assert all(e["c"] != "non_food" for e in data["events"])


def test_events_carry_the_fields_the_page_filters_on(rendered):
    e = _payload(rendered)["events"][0]
    assert set(e) == {"d", "a", "c", "p", "m", "s", "o"}
    assert isinstance(e["d"], int) and 20000000 < e["d"] < 21000000


def test_events_are_sorted_by_date(rendered):
    days = [e["d"] for e in _payload(rendered)["events"]]
    assert days == sorted(days)


def test_platform_labels_are_humanised(rendered):
    apps = {e["p"] for e in _payload(rendered)["events"]}
    assert "Swiggy" in apps and "Zomato" in apps and "Swiggy Instamart" in apps
    assert "swiggy_instamart" not in apps


def test_itemised_order_is_linked_once_and_carries_its_breakdown(rendered):
    data = _payload(rendered)
    assert len(data["orders"]) == 1
    o = data["orders"][0]
    assert o["tot"] == 831 and o["it"] == 929 and o["disc"] == 200
    assert o["cp"] == "CELEBRATIONS" and o["h"] == 20
    assert o["items"][0]["n"] == "Truffle Mushroom Pizza"
    linked = [e for e in data["events"] if e["o"] >= 0]
    assert len(linked) == 1


def test_page_is_self_contained(rendered):
    """The artifact CSP blocks every external host."""
    assert not re.findall(r'(?:src|href)\s*=\s*["\']https?://', rendered)


def test_both_themes_are_defined_in_both_scopes(rendered):
    assert "prefers-color-scheme: dark" in rendered
    assert ':root[data-theme="dark"]' in rendered
    assert ':root:not([data-theme="light"])' in rendered


def test_filter_controls_are_present(rendered):
    for hook in ("rangeBtn", "rangePanel", "appChips", "resetBtn", "fromDate", "toDate"):
        assert f'id="{hook}"' in rendered


def test_render_survives_an_empty_dataset(tmp_path):
    html = report.render([], tmp_path / "empty.html").read_text(encoding="utf-8")
    assert _payload(html)["events"] == []
