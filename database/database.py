"""SQLite storage for tracked products and their stock history."""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from database.migrate import apply_migrations
from database.models import (
    Product,
    StockHistory,
    StockStatus,
    StockUpdate,
    has_status_changed,
)

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    brand           TEXT NOT NULL,
    name            TEXT NOT NULL,
    url             TEXT NOT NULL UNIQUE,
    category        TEXT,
    current_status  TEXT NOT NULL DEFAULT 'UNKNOWN',
    previous_status TEXT,
    price           REAL,
    last_checked    TEXT,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stock_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id  INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    status      TEXT NOT NULL,
    price       REAL,
    checked_at  TEXT NOT NULL
);

-- Small key/value store for bookkeeping (e.g. which brands were imported).
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_stock_history_product
    ON stock_history (product_id, checked_at);
CREATE INDEX IF NOT EXISTS idx_stock_history_checked_at ON stock_history (checked_at);
CREATE INDEX IF NOT EXISTS idx_products_brand ON products (brand);
CREATE INDEX IF NOT EXISTS idx_products_status ON products (current_status);
"""

MAX_PAGE_SIZE = 500


@dataclass(frozen=True, slots=True)
class BrandSummary:
    brand: str
    product_count: int
    in_stock_count: int


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._conn: sqlite3.Connection | None = None

    # ------------------------------------------------------------------ setup

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not initialised; call initialize_database() first")
        return self._conn

    def initialize_database(self) -> None:
        """Open the connection and create tables if they don't exist."""
        if self._conn is not None:
            return
        try:
            if str(self.path) != ":memory:":
                self.path.parent.mkdir(parents=True, exist_ok=True)
            # check_same_thread=False: the API opens one connection per request,
            # and FastAPI may run a request's dependency and handler on
            # different worker threads. The connection is never shared between requests.
            conn = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            if str(self.path) != ":memory:":
                # WAL lets the API read while a monitoring run is writing.
                conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
            conn.commit()
            apply_migrations(conn)
        except sqlite3.Error:
            logger.exception("Failed to initialise database at %s", self.path)
            raise
        self._conn = conn
        logger.info("Database ready at %s", self.path)

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> Database:
        self.initialize_database()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # --------------------------------------------------------------- products

    def add_product(
        self,
        brand: str,
        name: str,
        url: str,
        category: str | None = None,
        status: StockStatus = StockStatus.UNKNOWN,
        price: float | None = None,
    ) -> Product:
        """Insert a product and record its initial state in stock_history.

        If a product with the same URL already exists, it is returned unchanged.
        """
        existing = self.get_product_by_url(url)
        if existing is not None:
            logger.debug("Product already tracked: %s", url)
            return existing

        now = _now()
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO products (brand, name, url, category, current_status,
                                      price, last_checked, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (brand, name, url, category, StockStatus(status), price, now, now),
            )
            product_id = cur.lastrowid
            self._insert_history(product_id, status, price, now)

        logger.info("Added product #%d: %s %s", product_id, brand, name)
        return self._get_product_by_id(product_id)

    def get_products(
        self,
        status: StockStatus | None = None,
        brand: str | None = None,
        search: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[Product]:
        """Products ordered by id, optionally filtered and paginated.

        brand matches case-insensitively; search looks in brand and name.
        """
        where, params = self._product_filters(status, brand, search)
        rows = self.conn.execute(
            f"SELECT * FROM products {where} ORDER BY id LIMIT ? OFFSET ?",
            (*params, self._limit(limit), max(offset, 0)),
        ).fetchall()
        return [Product.from_row(r) for r in rows]

    def count_products(
        self,
        status: StockStatus | None = None,
        brand: str | None = None,
        search: str | None = None,
    ) -> int:
        where, params = self._product_filters(status, brand, search)
        return self.conn.execute(f"SELECT COUNT(*) FROM products {where}", params).fetchone()[0]

    def get_product(self, product_id: int) -> Product | None:
        row = self.conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        return Product.from_row(row) if row else None

    def get_brands(self) -> list[BrandSummary]:
        rows = self.conn.execute(
            """
            SELECT brand, COUNT(*) AS product_count,
                   SUM(current_status = 'IN_STOCK') AS in_stock_count
            FROM products GROUP BY brand ORDER BY brand COLLATE NOCASE
            """
        ).fetchall()
        return [BrandSummary(r["brand"], r["product_count"], r["in_stock_count"] or 0) for r in rows]

    def rename_product(self, product_id: int, name: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE products SET name = ? WHERE id = ?", (name, product_id))

    def touch_product(self, product_id: int) -> None:
        """Record that a product was checked without changing its status or price."""
        with self.conn:
            self.conn.execute(
                "UPDATE products SET last_checked = ? WHERE id = ?", (_now(), product_id)
            )

    @staticmethod
    def _product_filters(
        status: StockStatus | None, brand: str | None, search: str | None
    ) -> tuple[str, tuple]:
        clauses, params = [], []
        if status is not None:
            clauses.append("current_status = ?")
            params.append(StockStatus(status))
        if brand:
            clauses.append("brand = ? COLLATE NOCASE")
            params.append(brand.strip())
        if search and search.strip():
            clauses.append("(name LIKE ? ESCAPE '\\' OR brand LIKE ? ESCAPE '\\')")
            params.extend([_like(search.strip())] * 2)
        return ("WHERE " + " AND ".join(clauses)) if clauses else "", tuple(params)

    @staticmethod
    def _limit(limit: int | None) -> int:
        return -1 if limit is None else max(0, min(limit, MAX_PAGE_SIZE))

    def get_product_by_url(self, url: str) -> Product | None:
        row = self.conn.execute("SELECT * FROM products WHERE url = ?", (url,)).fetchone()
        return Product.from_row(row) if row else None

    def update_product(
        self,
        product_id: int,
        status: StockStatus,
        price: float | None = None,
    ) -> StockUpdate:
        """Record a stock check for a product.

        Moves current_status to previous_status, stores the new status and
        last_checked time, and writes a stock_history row when the status or
        price changed. A price of None keeps the stored price.
        """
        status = StockStatus(status)
        product = self._get_product_by_id(product_id)

        status_changed = has_status_changed(product.current_status, status)
        new_price = product.price if price is None else price
        price_changed = new_price != product.price
        now = _now()

        with self.conn:
            self.conn.execute(
                """
                UPDATE products
                SET previous_status = current_status,
                    current_status  = ?,
                    price           = ?,
                    last_checked    = ?
                WHERE id = ?
                """,
                (status, new_price, now, product_id),
            )
            if status_changed or price_changed:
                self._insert_history(product_id, status, new_price, now)

        if status_changed:
            logger.info(
                "Product #%d status changed: %s -> %s",
                product_id, product.current_status, status,
            )
        return StockUpdate(
            product=self._get_product_by_id(product_id),
            status_changed=status_changed,
            price_changed=price_changed,
        )

    def _get_product_by_id(self, product_id: int) -> Product:
        product = self.get_product(product_id)
        if product is None:
            raise KeyError(f"No product with id {product_id}")
        return product

    # ------------------------------------------------------------------- meta

    def get_meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    # ---------------------------------------------------------------- history

    def save_stock_history(
        self,
        product_id: int,
        status: StockStatus,
        price: float | None = None,
    ) -> StockHistory:
        """Append a stock_history row for a product."""
        with self.conn:
            history_id = self._insert_history(product_id, status, price, _now())
        row = self.conn.execute(
            "SELECT * FROM stock_history WHERE id = ?", (history_id,)
        ).fetchone()
        return StockHistory.from_row(row)

    def get_stock_history(self, product_id: int, limit: int | None = None) -> list[StockHistory]:
        """Return a product's history, oldest first (the most recent `limit` rows if given)."""
        rows = self.conn.execute(
            """
            SELECT * FROM (
                SELECT * FROM stock_history WHERE product_id = ?
                ORDER BY checked_at DESC, id DESC
                LIMIT ?
            ) ORDER BY checked_at, id
            """,
            (product_id, -1 if limit is None else limit),
        ).fetchall()
        return [StockHistory.from_row(r) for r in rows]

    def get_history(
        self,
        product_id: int | None = None,
        brand: str | None = None,
        since: str | None = None,
        limit: int | None = 100,
        offset: int = 0,
    ) -> list[StockHistory]:
        """History across products, newest first. `since` is an ISO-8601 UTC timestamp."""
        where, params = self._history_filters(product_id, brand, since)
        rows = self.conn.execute(
            f"""
            SELECT h.* FROM stock_history h JOIN products p ON p.id = h.product_id
            {where} ORDER BY h.checked_at DESC, h.id DESC LIMIT ? OFFSET ?
            """,
            (*params, self._limit(limit), max(offset, 0)),
        ).fetchall()
        return [StockHistory.from_row(r) for r in rows]

    def count_history(
        self, product_id: int | None = None, brand: str | None = None, since: str | None = None
    ) -> int:
        where, params = self._history_filters(product_id, brand, since)
        return self.conn.execute(
            f"SELECT COUNT(*) FROM stock_history h JOIN products p ON p.id = h.product_id {where}",
            params,
        ).fetchone()[0]

    @staticmethod
    def _history_filters(
        product_id: int | None, brand: str | None, since: str | None
    ) -> tuple[str, tuple]:
        clauses, params = [], []
        if product_id is not None:
            clauses.append("h.product_id = ?")
            params.append(product_id)
        if brand:
            clauses.append("p.brand = ? COLLATE NOCASE")
            params.append(brand.strip())
        if since:
            clauses.append("h.checked_at >= ?")
            params.append(since)
        return ("WHERE " + " AND ".join(clauses)) if clauses else "", tuple(params)

    def _insert_history(
        self, product_id: int, status: StockStatus, price: float | None, checked_at: str
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO stock_history (product_id, status, price, checked_at) VALUES (?, ?, ?, ?)",
            (product_id, StockStatus(status), price, checked_at),
        )
        return cur.lastrowid
