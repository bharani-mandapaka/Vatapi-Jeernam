"""Turn reconciled spend events into the metrics the dashboard renders.

Everything here is derived from `SpendEvent`s, so nothing is double-counted.
Output is plain JSON-serialisable types, ready to embed in the report.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from statistics import median

from .classify import FOOD_CATEGORIES
from .normalize import BankTxn, Order
from .reconcile import SpendEvent

CATEGORY_LABELS = {
    "delivery": "Delivery apps",
    "quick_commerce": "Quick commerce",
    "dine_out": "Dining out",
    "direct_restaurant": "Direct to restaurant",
    "alcohol": "Alcohol",
    "non_food": "Non-food",
    "unclassified": "Unclassified",
}


def _f(value: Decimal | float | int) -> float:
    return round(float(value), 2)


def build(events: list[SpendEvent], orders: list[Order], txns: list[BankTxn]) -> dict:
    food = [e for e in events if e.category in FOOD_CATEGORIES]

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "coverage": _coverage(events, food, orders),
        "headline": _headline(food),
        "monthly": _monthly(food),
        "by_category": _by_category(food),
        "by_platform": _by_platform(food),
        "convenience": _convenience(orders),
        "coupons": _coupons(orders),
        "merchants": _merchants(food),
        "timing": _timing(food, orders),
        "items": _items(orders),
        "wallet_share": _wallet_share(events),
        "review": _review(events),
        "data_quality": _data_quality(events, orders),
    }


def _coverage(events, food, orders) -> dict:
    days = [e.when for e in events]
    return {
        "first_date": min(days).isoformat() if days else None,
        "last_date": max(days).isoformat() if days else None,
        "total_events": len(events),
        "food_events": len(food),
        "itemised_orders": len(orders),
    }


def _headline(food) -> dict:
    total = sum((e.amount for e in food), Decimal("0"))
    amounts = [float(e.amount) for e in food]
    months = {e.when.strftime("%Y-%m") for e in food}
    return {
        "total_spend": _f(total),
        "order_count": len(food),
        "avg_ticket": _f(total / len(food)) if food else 0.0,
        "median_ticket": _f(median(amounts)) if amounts else 0.0,
        "largest_single": _f(max(amounts)) if amounts else 0.0,
        "months_covered": len(months),
        "avg_per_month": _f(total / len(months)) if months else 0.0,
        "orders_per_month": round(len(food) / len(months), 1) if months else 0.0,
    }


def _monthly(food) -> list[dict]:
    buckets: dict[str, dict] = defaultdict(lambda: {"total": Decimal("0"), "count": 0, "by_category": defaultdict(Decimal)})
    for e in food:
        b = buckets[e.when.strftime("%Y-%m")]
        b["total"] += e.amount
        b["count"] += 1
        b["by_category"][e.category] += e.amount

    if not buckets:
        return []

    # Fill gaps with zero months. A month with no orders is information; drawing
    # non-adjacent months side by side would imply a continuity that isn't there.
    keys = sorted(buckets)
    start, end = datetime.strptime(keys[0], "%Y-%m"), datetime.strptime(keys[-1], "%Y-%m")
    months: list[str] = []
    y, mo = start.year, start.month
    while (y, mo) <= (end.year, end.month):
        months.append(f"{y:04d}-{mo:02d}")
        y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)

    out = []
    for month in months:
        b = buckets.get(month)
        dt = datetime.strptime(month, "%Y-%m")
        total = b["total"] if b else Decimal("0")
        count = b["count"] if b else 0
        out.append({
            "month": month,
            "label": dt.strftime("%b %Y"),
            # Short form for axis ticks: "Jun" alone is ambiguous once the data
            # spans more than one year.
            "tick": dt.strftime("%b '%y"),
            "total": _f(total),
            "count": count,
            "avg_ticket": _f(total / count) if count else 0.0,
            "by_category": {k: _f(v) for k, v in (b["by_category"].items() if b else [])},
        })
    return out


def _by_category(food) -> list[dict]:
    totals: dict[str, Decimal] = defaultdict(Decimal)
    counts: Counter = Counter()
    for e in food:
        totals[e.category] += e.amount
        counts[e.category] += 1
    grand = sum(totals.values()) or Decimal("1")
    return sorted(
        (
            {
                "category": c,
                "label": CATEGORY_LABELS.get(c, c),
                "total": _f(v),
                "count": counts[c],
                "share": _f(v / grand * 100),
            }
            for c, v in totals.items()
        ),
        key=lambda r: r["total"],
        reverse=True,
    )


def _by_platform(food) -> list[dict]:
    totals: dict[str, Decimal] = defaultdict(Decimal)
    counts: Counter = Counter()
    for e in food:
        key = e.platform or "other"
        totals[key] += e.amount
        counts[key] += 1
    return sorted(
        ({"platform": p, "total": _f(v), "count": counts[p]} for p, v in totals.items()),
        key=lambda r: r["total"],
        reverse=True,
    )


def _convenience(orders) -> dict:
    """What the delivery apps charge on top of the food itself."""
    if not orders:
        return {}
    item_total = sum((o.item_total for o in orders), Decimal("0"))
    packaging = sum((o.packaging for o in orders), Decimal("0"))
    platform = sum((o.platform_fee for o in orders), Decimal("0"))
    delivery = sum((o.delivery_fee for o in orders), Decimal("0"))
    taxes = sum((o.taxes for o in orders), Decimal("0"))
    fees = packaging + platform + delivery + taxes
    free_deliveries = sum(1 for o in orders if o.delivery_fee == 0)
    return {
        "based_on_orders": len(orders),
        "item_total": _f(item_total),
        "packaging": _f(packaging),
        "platform_fee": _f(platform),
        "delivery_fee": _f(delivery),
        "taxes": _f(taxes),
        "fees_total": _f(fees),
        "fees_pct_of_food": _f(fees / item_total * 100) if item_total else 0.0,
        "fees_per_order": _f(fees / len(orders)),
        "free_delivery_count": free_deliveries,
        "free_delivery_share": _f(free_deliveries / len(orders) * 100),
    }


def _coupons(orders) -> dict:
    discounted = [o for o in orders if o.discount > 0]
    total_saved = sum((o.discount for o in discounted), Decimal("0"))
    gross = sum((o.item_total for o in orders), Decimal("0"))
    by_code: dict[str, dict] = defaultdict(lambda: {"saved": Decimal("0"), "uses": 0})
    for o in discounted:
        code = o.coupon_code or "(no code)"
        by_code[code]["saved"] += o.discount
        by_code[code]["uses"] += 1

    top = sorted(
        (
            {"code": c, "saved": _f(v["saved"]), "uses": v["uses"],
             "avg_saved": _f(v["saved"] / v["uses"])}
            for c, v in by_code.items()
        ),
        key=lambda r: r["saved"],
        reverse=True,
    )[:12]

    return {
        "based_on_orders": len(orders),
        "total_saved": _f(total_saved),
        "orders_with_discount": len(discounted),
        "discount_rate": _f(len(discounted) / len(orders) * 100) if orders else 0.0,
        "avg_saved_per_discounted_order": _f(total_saved / len(discounted)) if discounted else 0.0,
        "saved_pct_of_gross": _f(total_saved / gross * 100) if gross else 0.0,
        "top_codes": top,
    }


def _merchants(food) -> list[dict]:
    totals: dict[str, Decimal] = defaultdict(Decimal)
    counts: Counter = Counter()
    last_seen: dict[str, str] = {}
    for e in food:
        name = (e.merchant or "Unknown").strip()
        totals[name] += e.amount
        counts[name] += 1
        iso = e.when.isoformat()
        if name not in last_seen or iso > last_seen[name]:
            last_seen[name] = iso
    rows = [
        {
            "merchant": m,
            "total": _f(v),
            "count": counts[m],
            "avg_ticket": _f(v / counts[m]),
            "last_order": last_seen[m],
        }
        for m, v in totals.items()
    ]
    return sorted(rows, key=lambda r: r["total"], reverse=True)[:25]


def _timing(food, orders) -> dict:
    by_weekday = [0.0] * 7
    counts_weekday = [0] * 7
    for e in food:
        idx = e.when.weekday()
        by_weekday[idx] += float(e.amount)
        counts_weekday[idx] += 1

    by_hour = [0] * 24
    late_night = 0
    timed = [o for o in orders if o.placed_at]
    for o in timed:
        by_hour[o.placed_at.hour] += 1
        if o.placed_at.hour >= 23 or o.placed_at.hour < 5:
            late_night += 1

    return {
        "weekday_totals": [round(v, 2) for v in by_weekday],
        "weekday_counts": counts_weekday,
        "weekday_labels": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
        "hour_counts": by_hour,
        "late_night_orders": late_night,
        "late_night_share": _f(late_night / len(timed) * 100) if timed else 0.0,
        "timed_orders": len(timed),
    }


def _items(orders) -> dict:
    freq: Counter = Counter()
    spend: dict[str, Decimal] = defaultdict(Decimal)
    for o in orders:
        for item in o.items:
            key = item.name.strip()
            if not key:
                continue
            freq[key] += item.qty
            spend[key] += item.price
    top = [
        {"name": n, "times": freq[n], "spend": _f(spend[n])}
        for n, _ in freq.most_common(20)
    ]
    return {"top_items": top, "distinct_items": len(freq)}


def _wallet_share(events) -> dict:
    """Food spend as a share of everything the bank alerts show leaving the account."""
    food = sum((e.amount for e in events if e.category in FOOD_CATEGORIES), Decimal("0"))
    non_food = sum((e.amount for e in events if e.category == "non_food"), Decimal("0"))
    unclassified = sum((e.amount for e in events if e.category == "unclassified"), Decimal("0"))
    known = food + non_food
    return {
        "food": _f(food),
        "non_food": _f(non_food),
        "unclassified": _f(unclassified),
        "food_share_of_known": _f(food / known * 100) if known else 0.0,
    }


def _review(events) -> list[dict]:
    """Merchants the rules could not classify, biggest first.

    Surfaced rather than dropped so config/merchants.yaml can be extended
    instead of the number quietly being wrong.
    """
    totals: dict[str, Decimal] = defaultdict(Decimal)
    counts: Counter = Counter()
    for e in events:
        if e.category != "unclassified":
            continue
        totals[e.merchant] += e.amount
        counts[e.merchant] += 1
    rows = [
        {"merchant": m, "total": _f(v), "count": counts[m]} for m, v in totals.items()
    ]
    return sorted(rows, key=lambda r: r["total"], reverse=True)[:30]


def _data_quality(events, orders) -> dict:
    sources = Counter(e.source for e in events)
    # Swiggy does send receipts, so a Swiggy debit with none is a gap worth
    # seeing: either the receipt email is missing, or part of the order was
    # paid from wallet balance. Matching never guesses at these.
    swiggy_unreceipted = [
        e for e in events
        if e.source == "bank_only" and (e.platform or "").startswith("swiggy")
    ]
    return {
        "matched": sources.get("matched", 0),
        "receipt_only": sources.get("receipt_only", 0),
        "bank_only": sources.get("bank_only", 0),
        "swiggy_debits_without_receipt": len(swiggy_unreceipted),
        "swiggy_unreceipted_value": _f(sum((e.amount for e in swiggy_unreceipted), Decimal("0"))),
        "legacy_template_orders": sum(1 for o in orders if o.template == "legacy"),
        "modern_template_orders": sum(1 for o in orders if o.template == "modern"),
        "orders_missing_items": sum(1 for o in orders if not o.items),
    }
