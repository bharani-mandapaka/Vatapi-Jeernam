"""Parse Swiggy order-confirmation emails into `Order` objects.

Swiggy has used two materially different email templates:

* **legacy** (through roughly mid-2025) -- a bordered items table with an
  "Item Name / Quantity / Price" header, charge rows as 2-cell rows, and both a
  "Paid Via ..." row and an "Order Total:" grand-total row.
* **modern** (2026) -- a "BILL DETAILS" card, 3-cell rows throughout, quantity
  folded into the item name as an "x2" suffix, and timestamps with no year.

Both are handled by the same row-walking strategy: collect every table row as a
list of cell strings, split at the "Item Total" row, treat what precedes it as
items/add-ons and what follows as charges. That is far more durable than
regexing the raw HTML, which differs wildly between the two.
"""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal

from bs4 import BeautifulSoup

from ..normalize import (
    ZERO,
    Addon,
    LineItem,
    Order,
    parse_full_datetime,
    parse_money,
    parse_year_less_datetime,
)

_ORDER_ID_RE = re.compile(r"Order\s*(?:ID|No)\.?\s*:?\s*(\d{6,})", re.IGNORECASE)
_QTY_SUFFIX_RE = re.compile(r"\s*[xX]\s*(\d+)\s*$")
_MODERN_ADDON_RE = re.compile(r"^(.*?)\s*\(\s*₹\s*([\d,]+(?:\.\d+)?)\s*\)$")
_DISTANCE_RE = re.compile(r"([\d.]+)\s*kms?\b", re.IGNORECASE)
_COUPON_RE = re.compile(r"\(([^)]+)\)")
_PLACED_RE = re.compile(r"Order placed at:\s*([^\n]+?)(?:Order|$)", re.IGNORECASE)
_DELIVERED_RE = re.compile(r"Order delivered at:\s*([^\n]+?)(?:Order|$)", re.IGNORECASE)

# Charge labels, checked in order. Every entry is matched as a substring of the
# normalised (lowercased, colon-stripped) label.
_CHARGE_LABELS: list[tuple[str, tuple[str, ...]]] = [
    ("item_total", ("item total",)),
    ("packaging", ("restaurant packaging", "packing charges", "packaging charge")),
    ("platform_fee", ("platform fee",)),
    ("delivery_fee", ("delivery fee", "delivery charge")),
    ("discount", ("discount applied", "discount", "coupon")),
    ("taxes", ("taxes", "tax", "gst")),
]
_TOTAL_LABELS = ("paid via", "order total", "grand total", "total paid", "bill total")
# Present in the 2026 template as a spacer; carries a ₹ sign but no number.
_JUNK_LABELS = ("line separator",)


def _norm(label: str) -> str:
    return " ".join(label.split()).strip().rstrip(":").strip().lower()


def _classify_charge(label: str) -> str | None:
    norm = _norm(label)
    if not norm or any(j in norm for j in _JUNK_LABELS):
        return None
    for key, needles in _CHARGE_LABELS:
        if any(n in norm for n in needles):
            return key
    if any(t in norm for t in _TOTAL_LABELS):
        return "total"
    return None


def _rows(soup: BeautifulSoup) -> list[list[str]]:
    """Every *leaf* table row as a list of cell strings.

    Swiggy's markup nests `<tr>` inside `<span>`, which is invalid HTML; using
    `find_all("tr")` rather than walking `<table>` structure sidesteps however
    the parser chooses to repair that.

    Rows containing a nested `<tr>` are layout wrappers, not data. They must be
    dropped: these emails wrap the whole receipt in tables, so a wrapper row's
    text is the entire document concatenated -- which both matches every charge
    label at once and swamps item extraction.
    """
    out = []
    for tr in soup.find_all("tr"):
        if tr.find("tr") is not None:
            continue
        cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"], recursive=True)]
        if any(cells):
            out.append(cells)
    return out


def _looks_like_order(text: str) -> bool:
    if not _ORDER_ID_RE.search(text):
        return False
    lowered = text.lower()
    return "item total" in lowered or "bill details" in lowered


def is_order_email(html: str, subject: str = "") -> bool:
    """True when this looks like a real receipt rather than marketing.

    Swiggy sends promos from the same address ("Glow with the flow ✨"), so the
    subject line alone is not a reliable filter. Requiring both an order-id
    marker and a bill section is.

    Checks run against extracted text, never raw HTML: Swiggy splits the order
    number across tags ("Order ID: <span>2433...</span>"), so a regex over the
    markup would never match.
    """
    if not html:
        return False
    text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    return _looks_like_order(text)


def detect_vertical(html: str, subject: str = "") -> str:
    blob = f"{subject} {html}".lower()
    if "instamart" in blob:
        return "instamart"
    if "dineout" in blob or "booking id" in blob:
        return "dineout"
    if "gourmet" in blob:
        return "gourmet"
    return "food"


def _detect_template(soup: BeautifulSoup, html: str) -> str:
    return "modern" if "bill details" in html.lower() else "legacy"


def _extract_merchant_modern(soup: BeautifulSoup) -> tuple[str | None, str | None, list[str]]:
    """Pull restaurant name/address and the two ORDER JOURNEY timestamps.

    The journey block lists restaurant (name, address, time) then customer
    (name, address, time) using identical markup, so they are read positionally.
    """
    marker = soup.find(string=re.compile(r"ORDER\s+JOURNEY", re.IGNORECASE))
    if not marker:
        return None, None, []
    container = marker.find_parent("table") or marker.parent
    for _ in range(4):
        paras = [p.get_text(" ", strip=True) for p in container.find_all("p")]
        paras = [p for p in paras if p and not re.match(r"ORDER\s+JOURNEY", p, re.I)]
        if len(paras) >= 3:
            break
        if container.parent is None:
            break
        container = container.parent
    else:
        return None, None, []

    if len(paras) < 3:
        return None, None, []
    name, address = paras[0], paras[1]
    times = [p for p in paras[2:] if re.search(r"\d{1,2}:\d{2}\s*[AaPp][Mm]", p)]
    return name, address, times


def _extract_merchant_legacy(soup: BeautifulSoup, text: str) -> tuple[str | None, str | None]:
    marker = soup.find(string=re.compile(r"Ordered from", re.IGNORECASE))
    if marker:
        cell = marker.find_parent(["td", "div"])
        if cell:
            strong = cell.find(["strong", "h5"])
            if strong:
                name = strong.get_text(" ", strip=True)
                addr_el = strong.find_parent(["h5", "p"])
                addr = None
                if addr_el:
                    nxt = addr_el.find_next_sibling("p")
                    if nxt:
                        addr = nxt.get_text(" ", strip=True)
                return name, addr
    marker = soup.find(string=re.compile(r"^\s*Restaurant\s*$", re.IGNORECASE))
    if marker:
        cell = marker.find_parent("td")
        if cell:
            h5 = cell.find("h5")
            if h5:
                return h5.get_text(" ", strip=True), None
    return None, None


def parse(html: str, email_id: str, email_date: datetime, subject: str = "") -> Order | None:
    """Parse one Swiggy receipt email. Returns None if it is not an order email."""
    if not html:
        return None

    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)
    if not _looks_like_order(text):
        return None

    template = _detect_template(soup, html)

    m = _ORDER_ID_RE.search(text)
    if not m:
        return None
    order_id = m.group(1)

    order = Order(
        order_id=order_id,
        vertical=detect_vertical(html, subject),
        merchant="Unknown",
        email_id=email_id,
        email_date=email_date,
        template=template,
    )

    # --- merchant + timestamps -------------------------------------------------
    if template == "modern":
        name, addr, times = _extract_merchant_modern(soup)
        if name:
            order.merchant, order.merchant_address = name, addr
        if len(times) >= 1:
            order.placed_at = parse_year_less_datetime(times[0], email_date)
        if len(times) >= 2:
            order.delivered_at = parse_year_less_datetime(times[1], email_date)
    else:
        name, addr = _extract_merchant_legacy(soup, text)
        if name:
            order.merchant, order.merchant_address = name, addr
        if pm := _PLACED_RE.search(text):
            order.placed_at = parse_full_datetime(pm.group(1))
        if dm := _DELIVERED_RE.search(text):
            order.delivered_at = parse_full_datetime(dm.group(1))

    # --- items and charges -----------------------------------------------------
    rows = _rows(soup)
    split = next(
        (i for i, r in enumerate(rows) if r and _classify_charge(r[0]) == "item_total"),
        None,
    )
    item_rows = rows[:split] if split is not None else []
    charge_rows = rows[split:] if split is not None else rows

    _parse_items(order, item_rows, template)
    _parse_charges(order, charge_rows)

    # A receipt with no usable total is not worth storing.
    if order.total_paid == ZERO and order.item_total == ZERO:
        return None
    if order.total_paid == ZERO:
        order.total_paid = order.item_total + order.fees - order.discount
    return order


def _parse_items(order: Order, rows: list[list[str]], template: str) -> None:
    for cells in rows:
        label = cells[0].strip()
        if not label or _classify_charge(label) is not None:
            continue

        # Add-on / customisation lines attach to the preceding item.
        if template == "modern":
            addon = _MODERN_ADDON_RE.match(label)
            if addon and order.items:
                order.items[-1].addons.append(
                    Addon(addon.group(1).strip(), parse_money(f"₹{addon.group(2)}") or ZERO)
                )
                continue
        elif label.startswith("-") and order.items:
            price = parse_money(cells[-1]) if len(cells) > 1 else ZERO
            order.items[-1].addons.append(Addon(label.lstrip("- ").strip(), price or ZERO))
            continue

        # A real item always has a separate price cell. Single-cell rows are
        # banners such as "₹260 saved on this order", which would otherwise be
        # read as an item costing ₹260.
        if len(cells) < 2:
            continue

        price = parse_money(cells[-1])
        if price is None:
            continue

        qty = 1
        name = label
        if template == "modern":
            if qm := _QTY_SUFFIX_RE.search(name):
                qty = int(qm.group(1))
                name = _QTY_SUFFIX_RE.sub("", name).strip()
        elif len(cells) >= 3 and cells[1].strip().isdigit():
            qty = int(cells[1].strip())

        if name:
            order.items.append(LineItem(name=name, qty=qty, price=price))


def _parse_charges(order: Order, rows: list[list[str]]) -> None:
    saw_explicit_total = False
    for cells in rows:
        label = cells[0].strip()
        kind = _classify_charge(label)
        if kind is None:
            continue
        raw_value = cells[-1] if len(cells) > 1 else ""
        value = parse_money(raw_value)

        if kind == "delivery_fee":
            if dm := _DISTANCE_RE.search(label):
                try:
                    order.distance_km = float(dm.group(1))
                except ValueError:
                    pass
            order.delivery_fee = value if value is not None else ZERO
            continue

        if value is None:
            continue

        if kind == "item_total":
            order.item_total = value
        elif kind == "packaging":
            order.packaging = value
        elif kind == "platform_fee":
            order.platform_fee = value
        elif kind == "taxes":
            order.taxes = value
        elif kind == "discount":
            order.discount = abs(value)
            if cm := _COUPON_RE.search(label):
                code = cm.group(1).strip()
                if code and not re.fullmatch(r"[\d.\s₹Rs]+", code, re.IGNORECASE):
                    order.coupon_code = code
        elif kind == "total":
            norm = _norm(label)
            # "Paid Via <instrument>" is preferred over a bare "Order Total"
            # because it also names the payment method.
            if norm.startswith("paid via"):
                order.total_paid = value
                order.payment_method = norm.replace("paid via", "").strip() or None
                saw_explicit_total = True
            elif not saw_explicit_total:
                order.total_paid = value


def parse_amount(text: str) -> Decimal | None:  # re-exported for convenience
    return parse_money(text)
