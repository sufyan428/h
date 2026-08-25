"""
sqlite_backend.py - Local SQLite storage
============================================================
Zero-config backend used for local development, the test suite,
and as a fallback when Supabase credentials are absent. Applies
its own schema on first use.
============================================================
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from config import BASE_DIR, settings

logger = logging.getLogger(__name__)

SCHEMA_PATH = BASE_DIR / "database" / "schema_sqlite.sql"

_LISTING_COLUMNS = (
    "property_type", "listing_kind", "area", "sub_location", "size_marla",
    "price", "bedrooms", "bathrooms", "title", "listing_date", "source",
    "source_url", "is_active",
)

_SCORE_COLUMNS = (
    "area", "property_type", "investment_score", "price_growth_score",
    "demand_score", "stability_score", "yield_score", "avg_price",
    "median_price", "avg_rent_estimate", "rent_is_observed", "listing_count",
    "market_total", "price_growth_pct", "score_explanation", "ai_analysis",
    "payload",
)


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class SQLiteBackend:
    name = "sqlite"

    def __init__(self, path: str | None = None):
        self.path = Path(path or settings.sqlite_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._schema_lock = threading.Lock()
        self._schema_ready = False

    # --- connection -------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.path), timeout=15, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=8000")
            self._local.conn = conn
        return conn

    def init_schema(self) -> None:
        with self._schema_lock:
            if self._schema_ready:
                return
            sql = SCHEMA_PATH.read_text(encoding="utf-8")
            conn = self._connect()
            conn.executescript(sql)
            conn.commit()
            self._schema_ready = True
            logger.info("SQLite schema ready at %s", self.path)

    def healthcheck(self) -> tuple[bool, str]:
        try:
            self.init_schema()
            self._connect().execute("SELECT 1").fetchone()
            return True, f"sqlite:{self.path.name}"
        except sqlite3.Error as exc:
            return False, str(exc)

    # --- areas ------------------------------------------------------
    def upsert_areas(self, areas: list[dict]) -> int:
        if not areas:
            return 0
        self.init_schema()
        conn = self._connect()
        rows = [
            (
                a.get("area_name"),
                a.get("city", "Karachi"),
                a.get("district"),
                a.get("zameen_id"),
                1 if a.get("is_popular") else 0,
            )
            for a in areas
            if a.get("area_name")
        ]
        conn.executemany(
            """
            INSERT INTO areas (area_name, city, district, zameen_id, is_popular)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (area_name, city) DO UPDATE SET
                district = COALESCE(excluded.district, areas.district),
                zameen_id = COALESCE(excluded.zameen_id, areas.zameen_id),
                is_popular = excluded.is_popular
            """,
            rows,
        )
        conn.commit()
        return len(rows)

    def get_all_areas(self) -> list[str]:
        self.init_schema()
        cur = self._connect().execute(
            "SELECT area_name FROM areas ORDER BY is_popular DESC, area_name"
        )
        return [r["area_name"] for r in cur.fetchall()]

    def search_areas(self, partial: str, limit: int = 10) -> list[dict]:
        self.init_schema()
        cur = self._connect().execute(
            """
            SELECT area_name, city, district, is_popular
            FROM areas
            WHERE area_name LIKE ? COLLATE NOCASE
            ORDER BY is_popular DESC, LENGTH(area_name), area_name
            LIMIT ?
            """,
            (f"%{partial}%", limit),
        )
        return [dict(r) for r in cur.fetchall()]

    def area_exists(self, area: str) -> bool:
        self.init_schema()
        cur = self._connect().execute(
            "SELECT 1 FROM areas WHERE area_name = ? COLLATE NOCASE LIMIT 1", (area,)
        )
        return cur.fetchone() is not None

    # --- listings ---------------------------------------------------
    def insert_listings(self, listings: list[dict]) -> int:
        if not listings:
            return 0
        self.init_schema()
        conn = self._connect()
        now = _utcnow()
        inserted = 0

        for listing in listings:
            values = [listing.get(col) for col in _LISTING_COLUMNS]
            # is_active -> int
            values[-1] = 1 if listing.get("is_active", True) else 0
            try:
                conn.execute(
                    f"""
                    INSERT INTO listings ({','.join(_LISTING_COLUMNS)}, scraped_at)
                    VALUES ({','.join('?' * len(_LISTING_COLUMNS))}, ?)
                    ON CONFLICT (source_url) DO UPDATE SET
                        price = excluded.price,
                        size_marla = COALESCE(excluded.size_marla, listings.size_marla),
                        is_active = 1,
                        scraped_at = excluded.scraped_at
                    """,
                    (*values, now),
                )
                inserted += 1
            except sqlite3.Error as exc:
                logger.debug("Insert skipped: %s", exc)

        conn.commit()
        return inserted

    def query_listings(
        self, area: str, property_type: str, listing_kind: str = "sale"
    ) -> list[dict]:
        self.init_schema()
        cur = self._connect().execute(
            """
            SELECT * FROM listings
            WHERE area = ? COLLATE NOCASE
              AND property_type = ?
              AND listing_kind = ?
              AND is_active = 1
            ORDER BY listing_date DESC
            """,
            (area, property_type, listing_kind),
        )
        return [dict(r) for r in cur.fetchall()]

    def deactivate_stale_listings(self, area: str, property_type: str, before_iso: str) -> int:
        self.init_schema()
        conn = self._connect()
        cur = conn.execute(
            """
            UPDATE listings SET is_active = 0
            WHERE area = ? COLLATE NOCASE AND property_type = ? AND scraped_at < ?
            """,
            (area, property_type, before_iso),
        )
        conn.commit()
        return cur.rowcount

    def latest_scrape_at(self, area: str, property_type: str) -> str | None:
        self.init_schema()
        cur = self._connect().execute(
            """
            SELECT MAX(scraped_at) AS latest FROM listings
            WHERE area = ? COLLATE NOCASE AND property_type = ?
            """,
            (area, property_type),
        )
        row = cur.fetchone()
        return row["latest"] if row else None

    # --- price history ----------------------------------------------
    def upsert_price_history(self, row: dict) -> bool:
        self.init_schema()
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO price_history
                    (area, property_type, recorded_month, avg_price, median_price, listing_count)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (area, property_type, recorded_month) DO UPDATE SET
                    avg_price = excluded.avg_price,
                    median_price = excluded.median_price,
                    listing_count = excluded.listing_count
                """,
                (
                    row["area"], row["property_type"], row["recorded_month"],
                    row["avg_price"], row.get("median_price"), row.get("listing_count", 0),
                ),
            )
            conn.commit()
            return True
        except sqlite3.Error as exc:
            logger.error("upsert_price_history failed: %s", exc)
            return False

    def get_price_history(self, area: str, property_type: str) -> list[dict]:
        self.init_schema()
        cur = self._connect().execute(
            """
            SELECT * FROM price_history
            WHERE area = ? COLLATE NOCASE AND property_type = ?
            ORDER BY recorded_month ASC
            """,
            (area, property_type),
        )
        return [dict(r) for r in cur.fetchall()]

    # --- score cache -------------------------------------------------
    def get_cached_score(self, area: str, property_type: str) -> dict | None:
        self.init_schema()
        cur = self._connect().execute(
            """
            SELECT * FROM investment_scores
            WHERE area = ? COLLATE NOCASE AND property_type = ?
            LIMIT 1
            """,
            (area, property_type),
        )
        row = cur.fetchone()
        if not row:
            return None
        record = dict(row)
        if record.get("payload"):
            try:
                record["payload"] = json.loads(record["payload"])
            except json.JSONDecodeError:
                record["payload"] = None
        return record

    def save_score(self, row: dict) -> bool:
        self.init_schema()
        conn = self._connect()
        payload = row.get("payload")
        values = []
        for col in _SCORE_COLUMNS:
            value = row.get(col)
            if col == "payload":
                value = json.dumps(payload) if payload is not None else None
            elif col == "rent_is_observed":
                value = 1 if value else 0
            values.append(value)

        assignments = ", ".join(
            f"{col} = excluded.{col}" for col in _SCORE_COLUMNS if col not in ("area", "property_type")
        )
        try:
            conn.execute(
                f"""
                INSERT INTO investment_scores ({','.join(_SCORE_COLUMNS)}, calculated_at)
                VALUES ({','.join('?' * len(_SCORE_COLUMNS))}, ?)
                ON CONFLICT (area, property_type) DO UPDATE SET
                    {assignments}, calculated_at = excluded.calculated_at
                """,
                (*values, _utcnow()),
            )
            conn.commit()
            return True
        except sqlite3.Error as exc:
            logger.error("save_score failed: %s", exc)
            return False

    def delete_score(self, area: str, property_type: str) -> None:
        self.init_schema()
        conn = self._connect()
        conn.execute(
            "DELETE FROM investment_scores WHERE area = ? COLLATE NOCASE AND property_type = ?",
            (area, property_type),
        )
        conn.commit()

    def list_scores(self, property_type: str | None = None, limit: int = 200) -> list[dict]:
        self.init_schema()
        sql = ("SELECT * FROM investment_scores WHERE listing_count > 0")
        params: list = []
        if property_type:
            sql += " AND property_type = ?"
            params.append(property_type)
        sql += " ORDER BY investment_score DESC LIMIT ?"
        params.append(limit)
        cur = self._connect().execute(sql, params)
        return [dict(r) for r in cur.fetchall()]

    def clear_empty_scores(self) -> int:
        self.init_schema()
        conn = self._connect()
        cur = conn.execute(
            "DELETE FROM investment_scores WHERE listing_count IS NULL OR listing_count <= 0"
        )
        conn.commit()
        return cur.rowcount
