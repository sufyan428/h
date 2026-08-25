"""
Shared pytest fixtures.

Every test runs against an isolated temporary SQLite database and with
the AI layer switched off, so the suite is fully offline and
deterministic — no network, no Supabase, no OpenRouter quota.
"""

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Must be set before config is imported anywhere.
os.environ.setdefault("DB_BACKEND", "sqlite")
os.environ.setdefault("AI_ENABLED", "False")
os.environ.setdefault("FLASK_DEBUG", "True")
os.environ.setdefault("RATE_LIMIT_ENABLED", "False")
os.environ.setdefault("SCRAPE_ON_MISS", "False")


@pytest.fixture()
def store(tmp_path):
    """A fresh SQLite backend wired into database.db for one test."""
    from database import db
    from database.backends.sqlite_backend import SQLiteBackend

    backend = SQLiteBackend(str(tmp_path / "test.db"))
    backend.init_schema()
    db.reset_backend(backend)
    yield backend
    db.reset_backend(None)


@pytest.fixture()
def client(store):
    """Flask test client backed by the isolated store."""
    from app import create_app

    application = create_app({"TESTING": True})
    with application.test_client() as test_client:
        yield test_client


@pytest.fixture()
def sample_listings():
    """A realistic DHA-sized sale market."""
    base = 180_000_000
    return [
        {
            "property_type": "House",
            "listing_kind": "sale",
            "area": "DHA Phase 6",
            "price": base + i * 7_000_000,
            "size_marla": 20.0,
            "bedrooms": 5,
            "title": f"Test bungalow {i}",
            "source": "zameen",
            "source_url": f"https://example.test/sale/{i}",
            "listing_date": "2026-08-20",
            "is_active": True,
        }
        for i in range(20)
    ]


@pytest.fixture()
def sample_rentals():
    return [
        {
            "property_type": "House",
            "listing_kind": "rent",
            "area": "DHA Phase 6",
            "price": 600_000 + i * 25_000,
            "size_marla": 20.0,
            "title": f"Test rental {i}",
            "source": "zameen",
            "source_url": f"https://example.test/rent/{i}",
            "listing_date": "2026-08-20",
            "is_active": True,
        }
        for i in range(8)
    ]
