"""Test that the Meta access token can be removed.

A Page Access Token is a long-lived credential. It has to be removable
when it expires, when the page access is revoked, or before it is
replaced with a new one. There was no route to clear it, so a stale
token stayed in the database.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="module")
def production_client(tmp_path_factory):
    import asyncio
    import os
    from engine.client_auth import hash_pin
    from engine.config import get_settings
    from engine.database import db_manager
    from engine.models_sqlalchemy import Client

    db_file = tmp_path_factory.mktemp("disconnect_db") / "disconnect_test.db"
    previous = dict(os.environ)
    os.environ.update({
        "ENVIRONMENT": "production",
        "MIGRATE_ON_START": "false",
        "REDIS_REQUIRED": "false",
        "ENABLE_EMBEDDED_SCHEDULER": "false",
        "DATABASE_URL": f"sqlite+aiosqlite:///{db_file.as_posix()}",
        "SECRET_KEY": "test-not-a-real-secret",
        "ADMIN_SECRET": "test-not-a-real-secret",
        "FB_APP_SECRET": "test-not-a-real-secret",
    })
    get_settings.cache_clear()
    db_manager.initialize()

    async def seed_test_client():
        await db_manager.create_tables()
        async with db_manager.session() as session:
            session.add(
                Client(
                    id="client_demo_merchant",
                    name="Demo Textile Atelier (Surat)",
                    tier="Surat Business Pro",
                    api_key_hash="test_disconnect_client_key_hash",
                    pin_hash=hash_pin("2026"),
                    phone="+91 98765 43210",
                    email="demo@example.com",
                    city="Surat",
                    fb_page_id="100000000000001",
                    fb_page_name="Demo Textile Atelier",
                    is_active=True,
                    settings={},
                )
            )

    asyncio.run(seed_test_client())

    from fastapi.testclient import TestClient
    from engine.main import app

    with TestClient(app) as client:
        yield client

    asyncio.run(db_manager.close())
    os.environ.clear()
    os.environ.update(previous)
    get_settings.cache_clear()
    db_manager.initialize()


def test_the_disconnect_route_exists():
    source = (ROOT / "engine" / "subscription_routes.py").read_text(
        encoding="utf-8"
    )
    assert "/auth/facebook/disconnect" in source


def test_a_token_can_be_removed(production_client):
    # Store a token.
    response = production_client.post(
        "/api/v1/auth/facebook/manual-token",
        json={
            "client_id": "client_demo_merchant",
            "pin": "2026",
            "page_id": "100000000000001",
            "page_name": "Disconnect Test",
            "access_token": "EAA_DISCONNECT_TEST_1234567890",
        },
    )
    assert response.status_code == 200, response.text

    # Remove it.
    response = production_client.post(
        "/api/v1/auth/facebook/disconnect",
        json={"client_id": "client_demo_merchant", "pin": "2026"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["fb_connected"] is False

    # Confirm it is gone.
    import asyncio

    from engine.database import db_manager
    from engine.models_sqlalchemy import Client
    from sqlalchemy import select

    async def read_token():
        async with db_manager.session() as session:
            result = await session.execute(
                select(Client).where(Client.id == "client_demo_merchant")
            )
            row = result.scalars().first()
            return row.fb_access_token if row else None

    assert asyncio.run(read_token()) is None


def test_an_empty_token_is_rejected(production_client):
    """An empty token must not overwrite a stored one."""
    response = production_client.post(
        "/api/v1/auth/facebook/manual-token",
        json={
            "client_id": "client_demo_merchant",
            "pin": "2026",
            "page_id": "100000000000001",
            "page_name": "Empty",
            "access_token": "",
        },
    )
    assert response.status_code == 400
