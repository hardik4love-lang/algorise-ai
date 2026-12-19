"""Tests for Algorise FieldCRM GPS Attendance, 15-Tile Service Desk & B2B Pipeline (/api/v1/field/*)."""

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
    assert ov["kpis"]["total_reps"] == 6  # REP-01..REP-04 demo reps + ENG-01 Shivam & ENG-02 Hardik
    assert ov["kpis"]["on_duty_reps"] == 5
    assert {"ENG-01", "ENG-02"}.issubset({r["rep_code"] for r in ov["reps"]})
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


def test_complaints_14_statuses_history_and_service_products(field_client):
    import engine.field_crm_routes as fr

    ov = field_client.get("/api/v1/field/overview?workspace_id=demo_field_team").json()
    counts = ov["complaint_counts"]
    assert counts["ALL_COMPLAINS"] >= 15
    sub_sum = sum(counts[st] for st in fr.VALID_COMPLAINT_STATUSES)
    assert sub_sum == counts["ALL_COMPLAINS"]
    assert len(ov["service_products"]) >= 3

    # Create a new complaint under VISIT
    created = field_client.post(
        "/api/v1/field/complaints",
        json={
            "workspace_id": "demo_field_team",
            "customer_name": "Sunrise Textile House",
            "customer_phone": "+919825099881",
            "customer_address": "101 Ring Road",
            "city": "Surat",
            "product_name": "Zebra ZT411",
            "serial_no": "SN-ZB-9001",
            "issue_summary": "Label sensor calibration failure",
            "status": "VISIT",
            "priority": "CRITICAL",
            "assigned_rep_code": "REP-01",
            "quotation_amount_inr": 2400,
            "actor_name": "Ritesh Desai",
        },
    )
    assert created.status_code == 200
    cmp_row = created.json()["complaint"]
    cid = cmp_row["complaint_id"]
    assert cmp_row["status"] == "VISIT"
    assert cmp_row["assigned_rep_name"] == "Aarav Shah"

    # Filter complaints by status and search text
    filt = field_client.get("/api/v1/field/complaints?workspace_id=demo_field_team&status=VISIT&q=Sunrise").json()
    assert len(filt["complaints"]) == 1
    assert filt["complaints"][0]["complaint_id"] == cid

    # Transition VISIT -> OUTSIDE_REPAIR -> RESOLVED -> PENDING (reopen clears resolved_at)
    for st in ("OUTSIDE_REPAIR", "RESOLVED"):
        res = field_client.patch(
            f"/api/v1/field/complaints/{cid}",
            json={
                "workspace_id": "demo_field_team",
                "status": st,
                "vendor_or_courier": "OEM Service Hub",
                "actor_name": "Ritesh Desai",
            },
        )
        assert res.status_code == 200
        assert res.json()["complaint"]["status"] == st
    assert res.json()["complaint"]["resolved_at"] != ""

    reopen = field_client.patch(
        f"/api/v1/field/complaints/{cid}",
        json={"workspace_id": "demo_field_team", "status": "PENDING", "actor_name": "Ritesh Desai"},
    )
    assert reopen.status_code == 200
    assert reopen.json()["complaint"]["resolved_at"] == ""

    # Audit history must contain all 4 events
    hist = field_client.get(f"/api/v1/field/complaints/{cid}/history?workspace_id=demo_field_team").json()
    assert len(hist["history"]) == 4

    # Bulk CSV import with display status labels
    bulk = field_client.post(
        "/api/v1/field/complaints/bulk-import",
        json={
            "workspace_id": "demo_field_team",
            "actor_name": "Ritesh Desai",
            "items": [
                {"customer_name": "Beta Labs", "product_name": "UPS 3kVA", "issue_summary": "Battery check", "status": "Outside Repair"},
                {"customer_name": "Gamma Mills", "product_name": "LaserJet", "issue_summary": "Quote sent", "status": "Quotation Given", "quotation_amount_inr": 4500},
                {"customer_name": "Delta Corp", "product_name": "Kiosk", "issue_summary": "Gate setup", "status": "NEW INSTALLATION"},
            ],
        },
    )
    assert bulk.status_code == 200
    assert bulk.json()["imported_count"] == 3

    # Service product creation
    sp = field_client.post(
        "/api/v1/field/service-products",
        json={
            "workspace_id": "demo_field_team",
            "customer_name": "Sunrise Textile House",
            "customer_phone": "+919825099881",
            "product_name": "Zebra ZT411",
            "brand_model": "ZT411-300DPI",
            "serial_no": "SN-ZB-9001",
            "amc_status": "ACTIVE_AMC",
            "expiry_date": "2027-12-31",
        },
    )
    assert sp.status_code == 200
    assert sp.json()["service_product"]["amc_status"] == "ACTIVE_AMC"


def test_production_workspace_auth_isolation_and_full_ping_km_sum(field_client):
    # Registering demo_* as production workspace is blocked
    bad_reg = field_client.post(
        "/api/v1/field/workspace/register",
        json={"workspace_id": "demo_hijack", "company_name": "Test", "operator_name": "Op", "pin": "1234"},
    )
    assert bad_reg.status_code == 400

    # Register Workspace A and Workspace B
    reg_a = field_client.post(
        "/api/v1/field/workspace/register",
        json={"workspace_id": "live_team_alpha", "company_name": "Alpha Services", "operator_name": "Ritesh Desai", "pin": "4321"},
    )
    assert reg_a.status_code == 200
    key_a = reg_a.json()["session_key"]

    reg_b = field_client.post(
        "/api/v1/field/workspace/register",
        json={"workspace_id": "live_team_beta", "company_name": "Beta Services", "operator_name": "Kiran Patel", "pin": "9876"},
    )
    assert reg_b.status_code == 200
    key_b = reg_b.json()["session_key"]

    # Wrong PIN fails 401
    bad_login = field_client.post(
        "/api/v1/field/workspace/login",
        json={"workspace_id": "live_team_alpha", "pin": "0000"},
    )
    assert bad_login.status_code == 401

    # Cross-tenant session key is rejected with 401
    cross = field_client.get(
        "/api/v1/field/overview?workspace_id=live_team_alpha",
        headers={"X-Algorise-Key": key_b},
    )
    assert cross.status_code == 401

    # Production workspace starts clean (0 dummy complaints)
    ov_a = field_client.get(
        "/api/v1/field/overview?workspace_id=live_team_alpha",
        headers={"X-Algorise-Key": key_a},
    ).json()
    assert ov_a["workspace"]["is_demo"] is False
    assert ov_a["complaint_counts"]["ALL_COMPLAINS"] == 0

    # Create rep and > 50 pings to verify full SQL distance sum (not capped at LIMIT 50)
    rep_res = field_client.post(
        "/api/v1/field/reps",
        headers={"X-Algorise-Key": key_a},
        json={"workspace_id": "live_team_alpha", "rep_code": "ENG-1", "full_name": "Amit Shah", "territory": "Surat"},
    )
    assert rep_res.status_code == 200

    for i in range(55):
        lat = 21.1700 + (0.01 if i % 2 == 1 else 0.0)
        r = field_client.post(
            "/api/v1/field/attendance/ping",
            headers={"X-Algorise-Key": key_a},
            json={"workspace_id": "live_team_alpha", "rep_code": "ENG-1", "event_type": "GPS_PING", "lat": lat, "lng": 72.8311},
        )
        assert r.status_code == 200

    ov_pings = field_client.get(
        "/api/v1/field/overview?workspace_id=live_team_alpha",
        headers={"X-Algorise-Key": key_a},
    ).json()
    assert ov_pings["kpis"]["gps_pings_logged"] == 55
    assert len(ov_pings["recent_pings"]) == 50
    # 54 transitions * ~1.112 km > 58 km (would be smaller if truncated to last 50 pings!)
    assert ov_pings["kpis"]["total_tracked_km"] > 58.0

    # Logout invalidates session token
    lo = field_client.post(
        "/api/v1/field/workspace/logout?workspace_id=live_team_alpha",
        headers={"X-Algorise-Key": key_a},
    )
    assert lo.status_code == 200
    after_lo = field_client.get(
        "/api/v1/field/overview?workspace_id=live_team_alpha",
        headers={"X-Algorise-Key": key_a},
    )
    assert after_lo.status_code == 401
