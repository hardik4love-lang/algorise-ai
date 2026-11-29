"""Tests for Algorise FieldCRM GPS Attendance & Pipeline (/api/v1/field/*)."""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture
def field_client(tmp_path, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("MIGRATE_ON_START", "false")
    monkeypatch.setenv("REDIS_REQUIRED", "false")
    monkeypatch.setenv("ENABLE_EMBEDDED_SCHEDULER", "false")

    import engine.field_crm_routes as fr

    monkeypatch.setattr(fr, "FIELD_DB_PATH", tmp_path / "field_test.db")
    fr._init_field_db()

    from engine.main import app

    with TestClient(app) as client:
        yield client


def test_field_overview_gps_ping_and_lead_pipeline(field_client):
    ov = field_client.get("/api/v1/field/overview?workspace_id=demo_field_team").json()
    assert ov["kpis"]["total_reps"] == 4
    assert ov["kpis"]["on_duty_reps"] == 3
    assert len(ov["leads"]) >= 4

    # Log live browser GPS ping from Surat Textile Market to Piplod (distance > 0 km)
    ping = field_client.post(
        "/api/v1/field/attendance/ping",
        json={
            "workspace_id": "demo_field_team",
            "rep_code": "REP-01",
            "event_type": "CLIENT_VISIT",
            "lat": 21.1580,
            "lng": 72.7755,
            "accuracy_m": 8.5,
            "location_label": "Piplod Client Office, Surat",
            "notes": "Demoed BooksOS + HRMS",
        },
    )
    assert ping.status_code == 200
    pdata = ping.json()
    assert pdata["duty_status"] == "ON_DUTY"
    assert pdata["ping"]["distance_from_prev_km"] > 5.0

    # Add a lead and promote stage to WON
    lead = field_client.post(
        "/api/v1/field/leads",
        json={
            "workspace_id": "demo_field_team",
            "company_or_name": "Kaveri Silks LLP",
            "sector": "Textile Wholesale",
            "city": "Surat",
            "estimated_value_inr": 180000,
            "assigned_rep_code": "REP-01",
            "next_action": "Finalize GST workspace",
        },
    )
    assert lead.status_code == 200
    lead_id = lead.json()["lead"]["lead_id"]

    upd = field_client.patch(
        f"/api/v1/field/leads/{lead_id}",
        json={"workspace_id": "demo_field_team", "stage": "WON", "next_action": "Handover to onboarding"},
    )
    assert upd.status_code == 200
    assert upd.json()["lead"]["stage"] == "WON"

    # Production workspace without API key must fail 401
    unauth = field_client.get("/api/v1/field/overview?workspace_id=prod_field_99")
    assert unauth.status_code == 401

    # Impossible speed jump within seconds must flag IMPOSSIBLE_SPEED_SPOOF and exclude from TA/DA verified km
    spoof = field_client.post(
        "/api/v1/field/attendance/ping",
        json={
            "workspace_id": "demo_field_team",
            "rep_code": "REP-01",
            "event_type": "GPS_PING",
            "lat": 28.6139,
            "lng": 77.2090,
            "accuracy_m": 15.0,
            "location_label": "Impossible instant Delhi jump",
        },
    )
    assert spoof.status_code == 200
    assert spoof.json()["ping"]["verification_status"] == "IMPOSSIBLE_SPEED_SPOOF"
    ov2 = field_client.get("/api/v1/field/overview?workspace_id=demo_field_team").json()
    assert ov2["kpis"]["flagged_spoof_count"] >= 1
    assert float(ov2["kpis"]["weighted_forecast_inr"]) <= float(ov2["kpis"]["pipeline_value_inr"])
