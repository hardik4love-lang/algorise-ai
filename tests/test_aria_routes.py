"""Tests for Algorise Aria AI Assistant & Autonomous Influencer Studio (/api/v1/aria/*)."""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture
def aria_client(tmp_path, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("MIGRATE_ON_START", "false")
    monkeypatch.setenv("REDIS_REQUIRED", "false")
    monkeypatch.setenv("ENABLE_EMBEDDED_SCHEDULER", "false")

    import engine.aria_routes as ar

    monkeypatch.setattr(ar, "ARIA_DB_PATH", tmp_path / "aria_test.db")
    ar._init_aria_db()

    from engine.main import app

    with TestClient(app) as client:
        yield client


def test_aria_overview_chat_task_and_briefing(aria_client):
    ov = aria_client.get("/api/v1/aria/overview?workspace_id=demo_aria_brand").json()
    assert ov["profile"]["persona_name"] == "Aria Executive AI"
    assert len(ov["tasks"]) >= 3
    assert len(ov["calendar"]) >= 2

    # 1. Cross-suite brief query returns grounded metrics response
    chat_brief = aria_client.post(
        "/api/v1/aria/assistant/chat",
        json={"workspace_id": "demo_aria_brand", "message": "Give me my morning business brief"},
    )
    assert chat_brief.status_code == 200
    assert chat_brief.json()["intent"] == "executive_brief"
    assert "PeopleOS" in chat_brief.json()["reply"]

    # 2. Natural task creation persists task directly
    chat_task = aria_client.post(
        "/api/v1/aria/assistant/chat",
        json={"workspace_id": "demo_aria_brand", "message": "Add task: Approve Surat wholesale shipment"},
    )
    assert chat_task.status_code == 200
    assert chat_task.json()["intent"] == "task_created"
    tid = chat_task.json()["meta"]["task_id"]

    # 3. Task status update to DONE
    done = aria_client.patch(
        f"/api/v1/aria/tasks/{tid}",
        json={"workspace_id": "demo_aria_brand", "status": "DONE"},
    )
    assert done.status_code == 200
    assert done.json()["task"]["status"] == "DONE"

    # 4. Generate persisted executive briefing
    brf = aria_client.post(
        "/api/v1/aria/briefings/generate",
        json={"workspace_id": "demo_aria_brand", "push_telegram": False},
    )
    assert brf.status_code == 200
    assert brf.json()["briefing"]["headline"].startswith("Aria Executive Brief")


def test_aria_influencer_generation_safety_and_calendar(aria_client):
    # Safe commercial topic produces full storyboard & queues to calendar
    gen = aria_client.post(
        "/api/v1/aria/influencer/generate",
        json={
            "workspace_id": "demo_aria_brand",
            "brand_name": "Shruhi Collections",
            "topic": "Banarasi Festive Drop S to 6XL",
            "platform": "INSTAGRAM_REELS",
            "language": "Hinglish",
        },
    )
    assert gen.status_code == 200
    assert gen.json()["viral_hook_score"] >= 80
    content = gen.json()["content"]
    assert content["safety_cleared"] == 1
    assert content["status"] == "SAFETY_APPROVED"
    cid = content["content_id"]

    # Inventory & cross-suite intelligence query
    inv = aria_client.post(
        "/api/v1/aria/assistant/chat",
        json={"workspace_id": "demo_aria_brand", "message": "Check low stock SKU inventory status"},
    )
    assert inv.status_code == 200
    assert inv.json()["intent"] == "inventory_audit"
    assert "PeopleOS" in inv.json()["reply"]

    # Promote calendar item to PUBLISHED
    pub = aria_client.patch(
        f"/api/v1/aria/calendar/{cid}",
        json={"workspace_id": "demo_aria_brand", "status": "PUBLISHED"},
    )
    assert pub.status_code == 200
    assert pub.json()["content"]["status"] == "PUBLISHED"

    # Controversy/blacklisted terms must be blocked by safety gate (422)
    blocked = aria_client.post(
        "/api/v1/aria/influencer/generate",
        json={
            "workspace_id": "demo_aria_brand",
            "brand_name": "Test Brand",
            "topic": "Exposed fake cheat lawsuit fraud",
            "platform": "YOUTUBE_SHORTS",
        },
    )
    assert blocked.status_code == 422

    # Production workspace without X-Algorise-Key returns 401
    unauth = aria_client.get("/api/v1/aria/overview?workspace_id=prod_client_99")
    assert unauth.status_code == 401
