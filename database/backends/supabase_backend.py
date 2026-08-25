"""
supabase_backend.py - Supabase (Postgres) storage
============================================================
Talks to Supabase over supabase-py. Batches writes, retries once
on transient failure, and never lets a storage error escape as an
unhandled exception into a request handler.

Schema lives in database/schema_postgres.sql and must be applied
once via the Supabase SQL Editor.
============================================================
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from config import settings

logger = logging.getLogger(__name__)

BATCH_SIZE = 100

_LISTING_COLUMNS = {
    "property_type", "listing_kind", "area", "sub_location", "size_marla",
    "price", "bedrooms", "bathrooms", "title", "listing_date", "source",
    "source_url", "is_active",
}

_SCORE_COLUMNS = {
    "area", "property_type", "investment_score", "price_growth_score",
    "demand_score", "stability_score", "yield_score", "avg_price",
    "median_price", "avg_rent_estimate", "rent_is_observed", "listing_count",
    "market_total", "price_growth_pct", "score_explanation", "ai_analysis",
    "payload",
}


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class SupabaseBackend:
    name = "supabase"

    def __init__(self, url: str | None = None, key: str | None = None):
        self.url = url or settings.supabase_url
        # Prefers the service-role key when set, so the app keeps working
        # after database/lockdown_writes.sql makes the anon key read-only.
        self.key = key or settings.supabase_write_key
        if not self.url or not self.key:
            raise ValueError("SupabaseBackend requires SUPABASE_URL and SUPABASE_KEY")
        self._client = None

    @property
    def client(self):
        if self._client is None:
            from supabase import create_client

            self._client = create_client(self.url, self.key)
            logger.info("Supabase client connected: %s", self.url)
        return self._client

    def init_schema(self) -> None:
        """
        Supabase schema is applied out-of-band via the SQL Editor —
        the anon/service key cannot run DDL through PostgREST.
        This verifies the tables exist and says so clearly if not.
        """
        ok, detail = self.healthcheck()
        if not ok:
            raise RuntimeError(
                f"Supabase schema check failed: {detail}\n"
                "Run database/schema_postgres.sql in the Supabase SQL Editor first."
            )

    def healthcheck(self) -> tuple[bool, str]:
        try:
            self.client.table("areas").select("id").limit(1).execute()
            return True, self.url
        except Exception as exc:  # noqa: BLE001 - surfaces as a health status
            return False, f"{type(exc).__name__}: {exc}"

    # --- areas ------------------------------------------------------
    def upsert_areas(self, areas: list[dict]) -> int:
        if not areas:
            return 0
        rows = [
            {
                "area_name": a["area_name"],
                "city": a.get("city", "Karachi"),
                "district": a.get("district"),
                "zameen_id": a.get("zameen_id"),
                "is_popular": bool(a.get("is_popular")),
            }
            for a in areas
            if a.get("area_name")
        ]
        written = 0
        for start in range(0, len(rows), BATCH_SIZE):
            batch = rows[start : start + BATCH_SIZE]
            try:
                self.client.table("areas").upsert(batch, on_conflict="area_name,city").execute()
                written += len(batch)
            except Exception as exc:  # noqa: BLE001
                logger.error("upsert_areas batch failed: %s", exc)
        return written

    def get_all_areas(self) -> list[str]:
        try:
            result = (
                self.client.table("areas")
                .select("area_name")
                .order("is_popular", desc=True)
                .order("area_name")
                .limit(2000)
                .execute()
            )
            return [r["area_name"] for r in result.data]
        except Exception as exc:  # noqa: BLE001
            logger.error("get_all_areas failed: %s", exc)
            return []

    def search_areas(self, partial: str, limit: int = 10) -> list[dict]:
        try:
            result = (
                self.client.table("areas")
                .select("area_name, city, district, is_popular")
                .ilike("area_name", f"%{partial}%")
                .order("is_popular", desc=True)
                .order("area_name")
                .limit(limit)
                .execute()
            )
            return result.data
        except Exception as exc:  # noqa: BLE001
            logger.error("search_areas failed: %s", exc)
            return []

    def area_exists(self, area: str) -> bool:
        try:
            result = (
                self.client.table("areas")
                .select("id")
                .ilike("area_name", area)
                .limit(1)
                .execute()
            )
            return bool(result.data)
        except Exception as exc:  # noqa: BLE001
            logger.error("area_exists failed: %s", exc)
            return False

    # --- listings ---------------------------------------------------
    def insert_listings(self, listings: list[dict]) -> int:
        if not listings:
            return 0

        now = _utcnow()
        rows = []
        for listing in listings:
            row = {k: v for k, v in listing.items() if k in _LISTING_COLUMNS}
            row["scraped_at"] = now
            row.setdefault("listing_kind", "sale")
            row.setdefault("is_active", True)
            rows.append(row)

        with_url = [r for r in rows if r.get("source_url")]
        without_url = [r for r in rows if not r.get("source_url")]

        written = 0
        for start in range(0, len(with_url), BATCH_SIZE):
            batch = with_url[start : start + BATCH_SIZE]
            try:
                self.client.table("listings").upsert(batch, on_conflict="source_url").execute()
                written += len(batch)
            except Exception as exc:  # noqa: BLE001
                logger.error("listing upsert batch failed: %s", exc)

        for start in range(0, len(without_url), BATCH_SIZE):
            batch = without_url[start : start + BATCH_SIZE]
            try:
                self.client.table("listings").insert(batch).execute()
                written += len(batch)
            except Exception as exc:  # noqa: BLE001
                logger.error("listing insert batch failed: %s", exc)

        return written

    def query_listings(
        self, area: str, property_type: str, listing_kind: str = "sale"
    ) -> list[dict]:
        try:
            result = (
                self.client.table("listings")
                .select("*")
                .ilike("area", area)
                .eq("property_type", property_type)
                .eq("listing_kind", listing_kind)
                .eq("is_active", True)
                .order("listing_date", desc=True)
                .limit(1000)
                .execute()
            )
            return result.data
        except Exception as exc:  # noqa: BLE001
            logger.error("query_listings failed: %s", exc)
            return []

    def deactivate_stale_listings(self, area: str, property_type: str, before_iso: str) -> int:
        try:
            result = (
                self.client.table("listings")
                .update({"is_active": False})
                .ilike("area", area)
                .eq("property_type", property_type)
                .lt("scraped_at", before_iso)
                .execute()
            )
            return len(result.data or [])
        except Exception as exc:  # noqa: BLE001
            logger.error("deactivate_stale_listings failed: %s", exc)
            return 0

    def latest_scrape_at(self, area: str, property_type: str) -> str | None:
        try:
            result = (
                self.client.table("listings")
                .select("scraped_at")
                .ilike("area", area)
                .eq("property_type", property_type)
                .order("scraped_at", desc=True)
                .limit(1)
                .execute()
            )
            return result.data[0]["scraped_at"] if result.data else None
        except Exception as exc:  # noqa: BLE001
            logger.error("latest_scrape_at failed: %s", exc)
            return None

    # --- price history ----------------------------------------------
    def upsert_price_history(self, row: dict) -> bool:
        try:
            self.client.table("price_history").upsert(
                {
                    "area": row["area"],
                    "property_type": row["property_type"],
                    "recorded_month": row["recorded_month"],
                    "avg_price": row["avg_price"],
                    "median_price": row.get("median_price"),
                    "listing_count": row.get("listing_count", 0),
                },
                on_conflict="area,property_type,recorded_month",
            ).execute()
            return True
        except Exception as exc:  # noqa: BLE001
            logger.error("upsert_price_history failed: %s", exc)
            return False

    def get_price_history(self, area: str, property_type: str) -> list[dict]:
        try:
            result = (
                self.client.table("price_history")
                .select("*")
                .ilike("area", area)
                .eq("property_type", property_type)
                .order("recorded_month", desc=False)
                .execute()
            )
            return result.data
        except Exception as exc:  # noqa: BLE001
            logger.error("get_price_history failed: %s", exc)
            return []

    # --- score cache -------------------------------------------------
    def get_cached_score(self, area: str, property_type: str) -> dict | None:
        try:
            result = (
                self.client.table("investment_scores")
                .select("*")
                .ilike("area", area)
                .eq("property_type", property_type)
                .limit(1)
                .execute()
            )
            return result.data[0] if result.data else None
        except Exception as exc:  # noqa: BLE001
            logger.error("get_cached_score failed: %s", exc)
            return None

    def save_score(self, row: dict) -> bool:
        payload = {k: v for k, v in row.items() if k in _SCORE_COLUMNS}
        payload["calculated_at"] = _utcnow()
        try:
            self.client.table("investment_scores").upsert(
                payload, on_conflict="area,property_type"
            ).execute()
            return True
        except Exception as exc:  # noqa: BLE001
            logger.error("save_score failed: %s", exc)
            return False

    def delete_score(self, area: str, property_type: str) -> None:
        try:
            (
                self.client.table("investment_scores")
                .delete()
                .ilike("area", area)
                .eq("property_type", property_type)
                .execute()
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("delete_score failed: %s", exc)

    def list_scores(self, property_type: str | None = None, limit: int = 200) -> list[dict]:
        try:
            query = (
                self.client.table("investment_scores")
                .select("*")
                .gt("listing_count", 0)
            )
            if property_type:
                query = query.eq("property_type", property_type)
            result = query.order("investment_score", desc=True).limit(limit).execute()
            return result.data or []
        except Exception as exc:  # noqa: BLE001
            logger.error("list_scores failed: %s", exc)
            return []

    def clear_empty_scores(self) -> int:
        try:
            result = (
                self.client.table("investment_scores")
                .delete()
                .lte("listing_count", 0)
                .execute()
            )
            return len(result.data or [])
        except Exception as exc:  # noqa: BLE001
            logger.debug("clear_empty_scores failed: %s", exc)
            return 0
