"""SQLite persistence.

Money is stored as TEXT and round-tripped through Decimal. SQLite's REAL type
is a float, and floats silently corrupt currency arithmetic.

All writes are idempotent, so re-running a sync over already-seen emails is
safe and cheap.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

from .normalize import Addon, BankTxn, LineItem, Order

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    order_id         TEXT PRIMARY KEY,
    vertical         TEXT NOT NULL,
    merchant         TEXT NOT NULL,
    merchant_address TEXT,
    placed_at        TEXT,
    delivered_at     TEXT,
    item_total       TEXT NOT NULL,
    packaging        TEXT NOT NULL,
    platform_fee     TEXT NOT NULL,
    discount         TEXT NOT NULL,
    coupon_code      TEXT,
    delivery_fee     TEXT NOT NULL,
    taxes            TEXT NOT NULL,
    total_paid       TEXT NOT NULL,
    payment_method   TEXT,
    distance_km      REAL,
    template         TEXT,
    email_id         TEXT,
    email_date       TEXT
);

CREATE TABLE IF NOT EXISTS order_items (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    name     TEXT NOT NULL,
    qty      INTEGER NOT NULL DEFAULT 1,
    price    TEXT NOT NULL,
    addons   TEXT
);

CREATE TABLE IF NOT EXISTS bank_txns (
    ref          TEXT PRIMARY KEY,
    amount       TEXT NOT NULL,
    merchant_raw TEXT NOT NULL,
    vpa          TEXT,
    account      TEXT,
    instrument   TEXT NOT NULL,
    txn_date     TEXT NOT NULL,
    txn_time     TEXT,
    platform     TEXT,
    category     TEXT NOT NULL,
    merchant_display TEXT,
    email_id     TEXT,
    email_date   TEXT
);

CREATE TABLE IF NOT EXISTS seen_emails (
    email_id     TEXT PRIMARY KEY,
    kind         TEXT NOT NULL,
    processed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_state (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE INDEX IF NOT EXISTS idx_txn_date ON bank_txns(txn_date);
CREATE INDEX IF NOT EXISTS idx_txn_category ON bank_txns(category);
CREATE INDEX IF NOT EXISTS idx_order_placed ON orders(placed_at);
"""


def connect(db_path: Path | str) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def _dt(value: datetime | date | time | None) -> str | None:
    return value.isoformat() if value is not None else None


def upsert_order(conn: sqlite3.Connection, order: Order) -> None:
    conn.execute(
        """
        INSERT INTO orders (order_id, vertical, merchant, merchant_address, placed_at,
                            delivered_at, item_total, packaging, platform_fee, discount,
                            coupon_code, delivery_fee, taxes, total_paid, payment_method,
                            distance_km, template, email_id, email_date)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(order_id) DO UPDATE SET
            vertical=excluded.vertical, merchant=excluded.merchant,
            merchant_address=excluded.merchant_address, placed_at=excluded.placed_at,
            delivered_at=excluded.delivered_at, item_total=excluded.item_total,
            packaging=excluded.packaging, platform_fee=excluded.platform_fee,
            discount=excluded.discount, coupon_code=excluded.coupon_code,
            delivery_fee=excluded.delivery_fee, taxes=excluded.taxes,
            total_paid=excluded.total_paid, payment_method=excluded.payment_method,
            distance_km=excluded.distance_km, template=excluded.template
        """,
        (
            order.order_id, order.vertical, order.merchant, order.merchant_address,
            _dt(order.placed_at), _dt(order.delivered_at), str(order.item_total),
            str(order.packaging), str(order.platform_fee), str(order.discount),
            order.coupon_code, str(order.delivery_fee), str(order.taxes),
            str(order.total_paid), order.payment_method, order.distance_km,
            order.template, order.email_id, _dt(order.email_date),
        ),
    )
    # Items are replaced wholesale: simpler and safer than trying to diff them.
    conn.execute("DELETE FROM order_items WHERE order_id = ?", (order.order_id,))
    for item in order.items:
        addons = "; ".join(f"{a.name}|{a.price}" for a in item.addons) or None
        conn.execute(
            "INSERT INTO order_items (order_id, name, qty, price, addons) VALUES (?,?,?,?,?)",
            (order.order_id, item.name, item.qty, str(item.price), addons),
        )


def upsert_txn(conn: sqlite3.Connection, txn: BankTxn) -> None:
    conn.execute(
        """
        INSERT INTO bank_txns (ref, amount, merchant_raw, vpa, account, instrument,
                               txn_date, txn_time, platform, category, merchant_display,
                               email_id, email_date)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(ref) DO UPDATE SET
            amount=excluded.amount, merchant_raw=excluded.merchant_raw,
            vpa=excluded.vpa, platform=excluded.platform, category=excluded.category,
            merchant_display=excluded.merchant_display
        """,
        (
            txn.ref, str(txn.amount), txn.merchant_raw, txn.vpa, txn.account,
            txn.instrument, txn.txn_date.isoformat(), _dt(txn.txn_time),
            txn.platform, txn.category, txn.merchant_display,
            txn.email_id, _dt(txn.email_date),
        ),
    )


def mark_seen(conn: sqlite3.Connection, email_id: str, kind: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO seen_emails (email_id, kind, processed_at) VALUES (?,?,?)",
        (email_id, kind, datetime.now().isoformat()),
    )


def seen_ids(conn: sqlite3.Connection) -> set[str]:
    return {r["email_id"] for r in conn.execute("SELECT email_id FROM seen_emails")}


def get_state(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM sync_state WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_state(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO sync_state (key, value) VALUES (?,?)", (key, value)
    )


def load_orders(conn: sqlite3.Connection) -> list[Order]:
    orders: list[Order] = []
    items_by_order: dict[str, list[LineItem]] = {}
    for r in conn.execute("SELECT * FROM order_items"):
        addons = []
        if r["addons"]:
            for chunk in r["addons"].split("; "):
                name, _, price = chunk.rpartition("|")
                if name:
                    addons.append(Addon(name, Decimal(price or "0")))
        items_by_order.setdefault(r["order_id"], []).append(
            LineItem(r["name"], r["qty"], Decimal(r["price"]), addons)
        )

    for r in conn.execute("SELECT * FROM orders"):
        orders.append(
            Order(
                order_id=r["order_id"],
                vertical=r["vertical"],
                merchant=r["merchant"],
                merchant_address=r["merchant_address"],
                email_id=r["email_id"],
                email_date=datetime.fromisoformat(r["email_date"]) if r["email_date"] else datetime.min,
                placed_at=datetime.fromisoformat(r["placed_at"]) if r["placed_at"] else None,
                delivered_at=datetime.fromisoformat(r["delivered_at"]) if r["delivered_at"] else None,
                items=items_by_order.get(r["order_id"], []),
                item_total=Decimal(r["item_total"]),
                packaging=Decimal(r["packaging"]),
                platform_fee=Decimal(r["platform_fee"]),
                discount=Decimal(r["discount"]),
                coupon_code=r["coupon_code"],
                delivery_fee=Decimal(r["delivery_fee"]),
                taxes=Decimal(r["taxes"]),
                total_paid=Decimal(r["total_paid"]),
                payment_method=r["payment_method"],
                distance_km=r["distance_km"],
                template=r["template"] or "modern",
            )
        )
    return orders


def load_txns(conn: sqlite3.Connection) -> list[BankTxn]:
    out = []
    for r in conn.execute("SELECT * FROM bank_txns"):
        out.append(
            BankTxn(
                ref=r["ref"],
                amount=Decimal(r["amount"]),
                merchant_raw=r["merchant_raw"],
                instrument=r["instrument"],
                txn_date=date.fromisoformat(r["txn_date"]),
                email_id=r["email_id"],
                email_date=datetime.fromisoformat(r["email_date"]) if r["email_date"] else datetime.min,
                vpa=r["vpa"],
                account=r["account"],
                txn_time=time.fromisoformat(r["txn_time"]) if r["txn_time"] else None,
                platform=r["platform"],
                category=r["category"],
                merchant_display=r["merchant_display"],
            )
        )
    return out
