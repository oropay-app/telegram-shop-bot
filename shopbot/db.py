"""Everything the shop knows lives in one SQLite file.

Money is stored in cents. Every change of an order goes through one of the
methods below, so an order cannot be delivered twice or lose its stock.
"""

import secrets
import sqlite3
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, lang TEXT NOT NULL, name TEXT NOT NULL, username TEXT,
  is_admin INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS categories (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL UNIQUE);

-- kind:     digital (paid with Telegram Stars) | goods | service (paid with crypto)
-- delivery: keys (one line per buyer) | text | file | manual (the seller sends it)
-- stock:    how many are left, NULL = not limited; for keys the keys themselves are counted
CREATE TABLE IF NOT EXISTS products (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '', price INTEGER NOT NULL, category_id INTEGER, photo TEXT,
  delivery TEXT NOT NULL, content TEXT, file_id TEXT, file_type TEXT, stock INTEGER,
  active INTEGER NOT NULL DEFAULT 1, deleted INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS keys (
  id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER NOT NULL, value TEXT NOT NULL,
  order_id INTEGER, UNIQUE (product_id, value));

-- status: new -> pending -> paid -> done;  review = paid, but the seller has to decide;
--         expired, cancelled and refunded orders give their stock back
CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ref TEXT NOT NULL UNIQUE, user_id INTEGER NOT NULL,
  product_id INTEGER NOT NULL, title TEXT NOT NULL, kind TEXT NOT NULL, qty INTEGER NOT NULL,
  amount INTEGER NOT NULL, currency TEXT NOT NULL, address TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'new', reason TEXT, test INTEGER NOT NULL,
  invoice TEXT UNIQUE, checkout_url TEXT, pay_url TEXT, charged INTEGER, stars INTEGER, stars_url TEXT,
  message_id INTEGER, paid_with TEXT, risk TEXT, delivered TEXT, note TEXT,
  reserved INTEGER NOT NULL DEFAULT 0,
  buyer_told INTEGER NOT NULL DEFAULT 0, seller_told INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL, expires_at INTEGER, paid_at INTEGER, done_at INTEGER,
  next_check INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS orders_status ON orders (status, next_check);
CREATE INDEX IF NOT EXISTS orders_user ON orders (user_id, id);
"""

Row = dict[str, Any]
PRODUCT_FIELDS = {
    "title", "description", "price", "category_id", "photo", "content", "file_id", "file_type",
    "stock", "active", "deleted",
}
# A transfer that was sent in time may arrive up to two hours after the invoice expires.
LATE_PAYMENT = 2 * 3600 + 900


class Store:
    def __init__(self, path: str) -> None:
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def tx(self) -> Iterator[None]:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    def one(self, sql: str, *args: Any) -> Row | None:
        row = self.db.execute(sql, args).fetchone()
        return dict(row) if row else None

    def all(self, sql: str, *args: Any) -> list[Row]:
        return [dict(r) for r in self.db.execute(sql, args)]

    def value(self, sql: str, *args: Any) -> Any:
        row = self.db.execute(sql, args).fetchone()
        return row[0] if row else None

    # ── settings and people ──

    def get(self, key: str, default: str = "") -> str:
        return self.value("SELECT value FROM settings WHERE key = ?", key) or default

    def set(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, value))

    @property
    def live(self) -> bool:
        return self.get("live") == "1"

    def save_user(self, user_id: int, lang: str, name: str, username: str | None) -> None:
        self.db.execute(
            "INSERT INTO users (id, lang, name, username, created_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (id) DO UPDATE SET lang = excluded.lang, name = excluded.name, username = excluded.username",
            (user_id, lang, name, username, int(time.time())),
        )

    def user(self, user_id: int) -> Row | None:
        return self.one("SELECT * FROM users WHERE id = ?", user_id)

    def make_admin(self, user_id: int) -> None:
        self.db.execute("UPDATE users SET is_admin = 1 WHERE id = ?", (user_id,))

    def admins(self) -> list[int]:
        return [r["id"] for r in self.all("SELECT id FROM users WHERE is_admin = 1")]

    # ── catalog ──

    def category(self, title: str) -> int:
        self.db.execute("INSERT OR IGNORE INTO categories (title) VALUES (?)", (title,))
        return self.value("SELECT id FROM categories WHERE title = ?", title)

    def categories(self, only_active: bool = True) -> list[Row]:
        """Categories that have something in them."""
        return self.all(
            "SELECT DISTINCT c.* FROM categories c JOIN products p ON p.category_id = c.id "
            "WHERE NOT p.deleted AND (p.active OR ?) ORDER BY c.id",
            not only_active,
        )

    def add_product(self, **fields: Any) -> int:
        fields["created_at"] = int(time.time())
        names = ", ".join(fields)
        marks = ", ".join("?" * len(fields))
        return self.db.execute(
            "INSERT INTO products (%s) VALUES (%s)" % (names, marks), tuple(fields.values())
        ).lastrowid

    def edit_product(self, product_id: int, **fields: Any) -> None:
        if not fields.keys() <= PRODUCT_FIELDS:
            raise ValueError("unknown product field")
        pairs = ", ".join("%s = ?" % f for f in fields)
        self.db.execute("UPDATE products SET %s WHERE id = ?" % pairs, (*fields.values(), product_id))

    _PRODUCT = (
        "SELECT p.*, c.title AS category, CASE WHEN p.delivery = 'keys' THEN "
        "(SELECT count(*) FROM keys k WHERE k.product_id = p.id AND k.order_id IS NULL) "
        "ELSE p.stock END AS left FROM products p LEFT JOIN categories c ON c.id = p.category_id "
    )

    def product(self, product_id: int) -> Row | None:
        """left = how many can be sold right now, None = not limited."""
        return self.one(self._PRODUCT + "WHERE p.id = ? AND NOT p.deleted", product_id)

    def products(self, category_id: int | None = None, only_active: bool = True) -> list[Row]:
        """category_id 0 = products without a category, None = all."""
        return self.all(
            self._PRODUCT + "WHERE NOT p.deleted AND (p.active OR ?) "
            "AND (? IS NULL OR ifnull(p.category_id, 0) = ?) ORDER BY p.id DESC",
            not only_active, category_id, category_id,
        )

    def add_keys(self, product_id: int, values: Iterable[str]) -> int:
        """Returns how many were new: the same key is never sold twice."""
        with self.tx():
            return sum(
                self.db.execute(
                    "INSERT OR IGNORE INTO keys (product_id, value) VALUES (?, ?)", (product_id, v)
                ).rowcount
                for v in values
            )

    # ── orders ──

    def order(self, order_id: int) -> Row | None:
        return self.one("SELECT * FROM orders WHERE id = ?", order_id)

    def order_by_invoice(self, code: str) -> Row | None:
        return self.one("SELECT * FROM orders WHERE invoice = ?", code)

    def unpaid_count(self, user_id: int) -> int:
        return self.value("SELECT count(*) FROM orders WHERE user_id = ? AND status IN ('new', 'pending')", user_id)

    def _reserve(self, order: Row) -> bool:
        product = self.one(self._PRODUCT + "WHERE p.id = ?", order["product_id"])
        if product["left"] is not None and product["left"] < order["qty"]:
            return False
        if product["delivery"] == "keys":
            self.db.execute(
                "UPDATE keys SET order_id = ? WHERE id IN "
                "(SELECT id FROM keys WHERE product_id = ? AND order_id IS NULL ORDER BY id LIMIT ?)",
                (order["id"], product["id"], order["qty"]),
            )
        self.db.execute(
            "UPDATE products SET stock = stock - ? WHERE id = ? AND stock IS NOT NULL", (order["qty"], product["id"])
        )
        self.db.execute("UPDATE orders SET reserved = 1 WHERE id = ?", (order["id"],))
        return True

    def _release(self, order: Row) -> None:
        if not order["reserved"]:
            return
        self.db.execute("UPDATE orders SET reserved = 0 WHERE id = ?", (order["id"],))
        self.db.execute("UPDATE keys SET order_id = NULL WHERE order_id = ?", (order["id"],))
        self.db.execute(
            "UPDATE products SET stock = stock + ? WHERE id = ? AND stock IS NOT NULL",
            (order["qty"], order["product_id"]),
        )

    def create_order(self, user_id: int, product_id: int, qty: int, currency: str, address: str, test: bool) -> Row | None:
        """Takes the items off the shelf. None if they are gone."""
        with self.tx():
            product = self.product(product_id)
            if not product or not product["active"] or qty < 1:
                return None
            order_id = self.db.execute(
                "INSERT INTO orders (ref, user_id, product_id, title, kind, qty, amount, currency, address, test, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                # Random: a number would clash with old invoices if the database is ever started from scratch.
                ("shopbot-" + secrets.token_hex(8), user_id, product_id, product["title"], product["kind"], qty,
                 product["price"] * qty, currency, address, int(test), int(time.time())),
            ).lastrowid
            if not self._reserve(self.order(order_id)):
                self.db.execute("DELETE FROM orders WHERE id = ?", (order_id,))
                return None
        return self.order(order_id)

    def set_invoice(self, order_id: int, invoice: Row, charged: int, expires_at: int, stars: Row | None) -> None:
        self.update_order(
            order_id, status="pending", invoice=invoice["code"], checkout_url=invoice["checkoutUrl"],
            pay_url=invoice["payUrl"], charged=charged, expires_at=expires_at,
            stars=stars and stars["amount"], stars_url=stars and stars["url"],
        )

    def update_order(self, order_id: int, **fields: Any) -> None:
        pairs = ", ".join("%s = ?" % f for f in fields)
        self.db.execute("UPDATE orders SET %s WHERE id = ?" % pairs, (*fields.values(), order_id))

    def close_unpaid(self, order_id: int, status: str) -> bool:
        """expired or cancelled: the items go back on the shelf."""
        with self.tx():
            changed = self.db.execute(
                "UPDATE orders SET status = ? WHERE id = ? AND status IN ('new', 'pending')", (status, order_id)
            ).rowcount
            if changed:
                self._release(self.order(order_id))
        return bool(changed)

    def mark_paid(self, order_id: int, paid_with: str | None, problem: str | None = None) -> bool:
        """True only for the first call: webhooks repeat and the bot also asks by itself."""
        with self.tx():
            order = self.order(order_id)
            if not order or order["status"] not in ("pending", "expired", "cancelled"):
                return False
            # The money may come after the items have gone back on the shelf.
            if not order["reserved"] and not problem and not self._reserve(order):
                problem = "stock"
            self.db.execute(
                "UPDATE orders SET status = ?, reason = ?, paid_with = ?, paid_at = ?, next_check = 0 WHERE id = ?",
                ("review" if problem else "paid", problem, paid_with, int(time.time()), order_id),
            )
        return True

    def take_again(self, order_id: int) -> bool:
        """The seller decided to send an order that was out of stock."""
        with self.tx():
            order = self.order(order_id)
            return bool(order["reserved"]) or self._reserve(order)

    def mark_refunded(self, order_id: int) -> bool:
        with self.tx():
            order = self.order(order_id)
            if order["status"] not in ("paid", "review", "done"):
                return False
            if order["status"] != "done":  # what the buyer already has does not go back on the shelf
                self._release(order)
            self.update_order(order_id, status="refunded", done_at=int(time.time()))
        return True

    def mark_done(self, order_id: int, note: str | None = None, delivered: str | None = None) -> bool:
        with self.tx():
            changed = self.db.execute(
                "UPDATE orders SET status = 'done', done_at = ?, note = ifnull(?, note), delivered = ifnull(?, delivered) "
                "WHERE id = ? AND status IN ('paid', 'review')",
                (int(time.time()), note, delivered, order_id),
            ).rowcount
            order = self.order(order_id)
            if changed and order["test"]:
                self._release(order)  # a test purchase does not use up the stock
        return bool(changed)

    def keys_of(self, order_id: int) -> list[str]:
        return [r["value"] for r in self.all("SELECT value FROM keys WHERE order_id = ? ORDER BY id", order_id)]

    def drop_unfinished(self, now: int) -> None:
        """The bot was stopped before the buyer got a payment link: give the items back."""
        for row in self.all("SELECT id FROM orders WHERE status = 'new' AND created_at < ?", now - 600):
            self.close_unpaid(row["id"], "cancelled")

    def to_check(self, now: int) -> list[Row]:
        return self.all(
            "SELECT * FROM orders WHERE next_check <= ? AND (status = 'pending' "
            "OR (status = 'expired' AND expires_at > ?)) ORDER BY next_check LIMIT 20",
            now, now - LATE_PAYMENT,
        )

    def to_settle(self, now: int) -> list[Row]:
        """Paid orders that somebody has not been told about yet."""
        return self.all(
            "SELECT * FROM orders WHERE status IN ('paid', 'review', 'done') "
            "AND (buyer_told = 0 OR seller_told = 0) AND next_check <= ? LIMIT 20", now,
        )

    def orders_of(self, user_id: int, limit: int = 10) -> list[Row]:
        return self.all(
            "SELECT * FROM orders WHERE user_id = ? AND status NOT IN ('new', 'cancelled') ORDER BY id DESC LIMIT ?",
            user_id, limit,
        )

    def orders_for_seller(self, limit: int = 20) -> list[Row]:
        """What waits for the seller goes first."""
        return self.all(
            "SELECT * FROM orders WHERE status IN ('paid', 'review', 'done') "
            "ORDER BY status = 'done', id DESC LIMIT ?", limit,
        )

    def waiting_count(self) -> int:
        return self.value("SELECT count(*) FROM orders WHERE status IN ('paid', 'review')")

    def sales(self, since: int) -> Row:
        return self.one(
            "SELECT count(*) AS n, ifnull(sum(amount), 0) AS total FROM orders "
            "WHERE status IN ('paid', 'done') AND NOT test AND paid_at >= ?", since,
        )
