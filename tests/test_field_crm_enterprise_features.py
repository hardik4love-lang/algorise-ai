"""
Comprehensive integration tests for FieldCRM live-readiness & Top-5 benchmark upgrades:
- Multi-user concurrent session logins & scoped token logout (non-colliding)
- Read-only viewer API key RBAC enforcement (403 on mutations)
- Rate-limited workspace PIN login (429 after 10 attempts)
- Change PIN + Admin PIN reset (verify_admin_key) + JSON Workspace Backup
- SLA pause tracking & recalculation on priority upgrade + duplicate guard
- Complaint Archive/Delete, Merge Duplicate, Itemized Parts/GST Quote, Parts Catalog
- Technician Visit Check-In/Complete (GPS Haversine + Signature + Closure OTP)
- Public Customer Self-Service Tracking Portal (quote approve/decline + 1-5 CSAT)
- BooksOS 1-click GST Sales Invoice push + Aria cross-suite complaint metrics
- Full CRUD for Service Products (with Expiring 30d Alerts), Field Reps (PIN/Duty), B2B Leads
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import sqlite3

import pytest
from fastapi.testclient import TestClient

from engine.accounting import AccountingStore
import engine.accounting as accounting_mod
import engine.aria_routes as aria_routes
from engine.config import get_settings
import engine.field_crm_routes as field_routes
from engine.main import app
from engine.security import _local_fallback_limiter


@pytest.fixture()
def isolated_crm(tmp_path, monkeypatch):
    """Isolate FieldCRM SQLite DB, BooksOS AccountingStore, and rate limiter per test."""
    db_file = tmp_path / "field_crm_test.db"
    acct_file = tmp_path / "accounting_test.db"
    monkeypatch.setattr(field_routes, "FIELD_DB_PATH", db_file)
    field_routes._init_field_db()

    test_store = AccountingStore(db_path=str(acct_file))
    monkeypatch.setattr(accounting_mod, "accounting_store", test_store)
    _local_fallback_limiter.records.clear()

    client = TestClient(app)
    return client, db_file, test_store


def _register_live_ws(client: TestClient, ws_id: str = "angel_live_01", pin: str = "4321"):
    resp = client.post(
        "/api/v1/field/workspace/register",
        json={
            "workspace_id": ws_id,
            "company_name": "Angel Live Service Pvt Ltd",
            "operator_name": "Ritesh Desai",
            "pin": pin,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["session_key"]


def test_multi_user_sessions_logout_rbac_and_pin_security(isolated_crm):
    client, _, _ = isolated_crm
    token_owner = _register_live_ws(client, "multi_ws_1", "7890")

    # Second concurrent login on different device (e.g. desk staff)
    login2 = client.post(
        "/api/v1/field/workspace/login",
        json={"workspace_id": "multi_ws_1", "pin": "7890", "operator_name": "Sneha Desk"},
    )
    assert login2.status_code == 200
    token_desk = login2.json()["session_key"]
    assert token_desk and token_desk != token_owner

    # Both concurrent sessions work simultaneously
    r1 = client.get("/api/v1/field/overview?workspace_id=multi_ws_1", headers={"X-Algorise-Key": token_owner})
    r2 = client.get("/api/v1/field/overview?workspace_id=multi_ws_1", headers={"X-Algorise-Key": token_desk})
    assert r1.status_code == 200
    assert r2.status_code == 200

    # Logout session 1 only revokes session 1; session 2 stays active!
    out1 = client.post("/api/v1/field/workspace/logout?workspace_id=multi_ws_1", headers={"X-Algorise-Key": token_owner})
    assert out1.status_code == 200
    assert client.get("/api/v1/field/overview?workspace_id=multi_ws_1", headers={"X-Algorise-Key": token_owner}).status_code == 401
    assert client.get("/api/v1/field/overview?workspace_id=multi_ws_1", headers={"X-Algorise-Key": token_desk}).status_code == 200

    # Read-only viewer API key can read overview but receives 403 on mutations
    r_view = client.get(
        "/api/v1/field/overview?workspace_id=multi_ws_1",
        headers={"X-Algorise-Key": "alg_readonly_key_002"},
    )
    assert r_view.status_code == 200
    w_view = client.post(
        "/api/v1/field/complaints",
        headers={"X-Algorise-Key": "alg_readonly_key_002"},
        json={
            "workspace_id": "multi_ws_1",
            "customer_name": "Test Buyer",
            "product_name": "UPS",
            "issue_summary": "Should be forbidden",
        },
    )
    assert w_view.status_code == 403

    # Change PIN with revoke_other_sessions=False keeps desk token alive; invalid PIN fails 401
    bad_chg = client.post(
        "/api/v1/field/workspace/change-pin",
        headers={"X-Algorise-Key": token_desk},
        json={"workspace_id": "multi_ws_1", "current_pin": "0000", "new_pin": "9999"},
    )
    assert bad_chg.status_code == 401
    good_chg = client.post(
        "/api/v1/field/workspace/change-pin",
        headers={"X-Algorise-Key": token_desk},
        json={"workspace_id": "multi_ws_1", "current_pin": "7890", "new_pin": "9999", "revoke_other_sessions": False},
    )
    assert good_chg.status_code == 200

    # Admin reset PIN requires valid X-Admin-Key
    admin_sec = get_settings().admin_secret
    no_adm = client.post(
        "/api/v1/field/admin/workspace/reset-pin",
        headers={"X-Admin-Key": "wrong_secret"},
        json={"workspace_id": "multi_ws_1", "new_pin": "1111"},
    )
    assert no_adm.status_code == 403
    ok_adm = client.post(
        "/api/v1/field/admin/workspace/reset-pin",
        headers={"X-Admin-Key": admin_sec},
        json={"workspace_id": "multi_ws_1", "new_pin": "1111"},
    )
    assert ok_adm.status_code == 200
    # Old desk token was invalidated by admin reset; new PIN works
    assert client.get("/api/v1/field/overview?workspace_id=multi_ws_1", headers={"X-Algorise-Key": token_desk}).status_code == 401
    relogin = client.post("/api/v1/field/workspace/login", json={"workspace_id": "multi_ws_1", "pin": "1111"})
    assert relogin.status_code == 200


def test_login_rate_limiting_and_technician_pin_login(isolated_crm):
    client, _, _ = isolated_crm
    token_owner = _register_live_ws(client, "rate_ws_1", "2468")

    # Create rep with dedicated technician PIN
    rep_resp = client.post(
        "/api/v1/field/reps",
        headers={"X-Algorise-Key": token_owner},
        json={
            "workspace_id": "rate_ws_1",
            "rep_code": "TECH-01",
            "full_name": "Karan Patel",
            "role_title": "Service Engineer",
            "territory": "Surat East",
            "phone": "+919825011223",
            "pin": "5566",
        },
    )
    assert rep_resp.status_code == 200
    tech_login = client.post(
        "/api/v1/field/workspace/login",
        json={"workspace_id": "rate_ws_1", "rep_code": "TECH-01", "pin": "5566"},
    )
    assert tech_login.status_code == 200
    assert tech_login.json()["role"] == "TECHNICIAN"
    assert tech_login.json()["rep_code"] == "TECH-01"
    assert tech_login.json()["operator_name"] == "Karan Patel"

    # Rate limit after 10 login attempts per minute window
    for _ in range(9):
        client.post("/api/v1/field/workspace/login", json={"workspace_id": "rate_ws_1", "pin": "0000"})
    blocked = client.post("/api/v1/field/workspace/login", json={"workspace_id": "rate_ws_1", "pin": "0000"})
    assert blocked.status_code == 429


def test_items_visit_otp_signature_books_push_and_public_portal(isolated_crm):
    client, _, test_store = isolated_crm
    ws = "demo_field_team"

    # 1. Fetch parts catalog
    cat = client.get(f"/api/v1/field/parts-catalog?workspace_id={ws}")
    assert cat.status_code == 200
    assert len(cat.json()["parts"]) >= 1

    # 2. Create complaint with normalized status alias & duplicate check
    c1 = client.post(
        "/api/v1/field/complaints",
        json={
            "workspace_id": ws,
            "customer_name": "Sunrise Pathology",
            "customer_phone": "09825077889",
            "customer_address": "101 Majura Gate",
            "city": "Surat",
            "product_name": "Biochem Analyzer X1",
            "serial_no": "SN-BIO-7788",
            "issue_summary": "Optical lamp power drop",
            "status": "Quotation Given",
            "priority": "LOW",
            "assigned_rep_code": "REP-01",
        },
    )
    assert c1.status_code == 200, c1.text
    comp = c1.json()["complaint"]
    cid = comp["complaint_id"]
    tok = comp["tracking_token"]
    assert comp["status"] == "QUOTATION_GIVEN"
    assert tok.startswith("trk_")

    # Duplicate check flags strict duplicate with 409
    dup_resp = client.post(
        "/api/v1/field/complaints",
        json={
            "workspace_id": ws,
            "customer_name": "Sunrise Pathology",
            "customer_phone": "+91 98250 77889",
            "product_name": "Biochem Analyzer X1",
            "serial_no": "SN-BIO-7788",
            "issue_summary": "Second call same fault",
            "strict_duplicate_check": True,
        },
    )
    assert dup_resp.status_code == 409

    # 3. Put itemized spare parts + labor & verify decimal GST quote sync
    items_resp = client.put(
        f"/api/v1/field/complaints/{cid}/items",
        json={
            "workspace_id": ws,
            "sync_quotation": True,
            "items": [
                {"item_name": "Halogen Lamp Assembly", "sku": "SP-LAMP", "qty": 1, "unit_rate_inr": 2000, "gst_pct": 18},
                {"item_name": "Calibration Labor", "sku": "SVC-CAL", "qty": 1, "unit_rate_inr": 500, "gst_pct": 18},
            ],
        },
    )
    assert items_resp.status_code == 200
    assert Decimal(items_resp.json()["total_inr"]) == Decimal("2950.00")

    # 4. Public customer portal: read card & approve quote -> status becomes IN_SERVICE
    pub_get = client.get(f"/api/v1/field/public/track/{tok}")
    assert pub_get.status_code == 200
    assert pub_get.json()["ticket_no"] == comp["ticket_no"]
    assert len(pub_get.json()["items"]) == 2

    pub_app = client.post(
        f"/api/v1/field/public/track/{tok}/approve-quote",
        json={"action": "APPROVE", "customer_name": "Dr. Mehta"},
    )
    assert pub_app.status_code == 200
    assert pub_app.json()["status"] == "IN_SERVICE"

    # 5. Priority escalation recalculates SLA window (4h vs 48h)
    old_sla = datetime.fromisoformat(comp["sla_due_at"].replace("Z", "+00:00"))
    prio_upd = client.patch(
        f"/api/v1/field/complaints/{cid}",
        json={"workspace_id": ws, "priority": "CRITICAL"},
    )
    assert prio_upd.status_code == 200
    new_sla = datetime.fromisoformat(prio_upd.json()["complaint"]["sla_due_at"].replace("Z", "+00:00"))
    assert new_sla < old_sla

    # 6. Technician Check-In with GPS -> Generate OTP -> Wrong OTP blocked -> Complete w/ OTP & Signature
    checkin = client.post(
        f"/api/v1/field/complaints/{cid}/visit-event",
        json={
            "workspace_id": ws,
            "event_action": "CHECK_IN",
            "rep_code": "REP-01",
            "lat": 21.1780,
            "lng": 72.8150,
            "accuracy_m": 18.0,
        },
    )
    assert checkin.status_code == 200
    assert checkin.json()["ping"]["event_type"] == "CLIENT_VISIT"

    otp_resp = client.post(f"/api/v1/field/complaints/{cid}/generate-otp?workspace_id={ws}")
    assert otp_resp.status_code == 200
    otp = otp_resp.json()["closure_otp"]

    bad_close = client.post(
        f"/api/v1/field/complaints/{cid}/visit-event",
        json={"workspace_id": ws, "event_action": "COMPLETE", "closure_otp": "0000"},
    )
    assert bad_close.status_code == 400

    good_close = client.post(
        f"/api/v1/field/complaints/{cid}/visit-event",
        json={
            "workspace_id": ws,
            "event_action": "COMPLETE",
            "closure_otp": otp,
            "root_cause": "WEAR_AND_TEAR",
            "signature_data": "data:image/png;base64,iVBORw0KGgo=",
            "resolution_notes": "Replaced lamp & calibrated wavelength",
        },
    )
    assert good_close.status_code == 200
    assert good_close.json()["complaint"]["status"] == "RESOLVED"
    assert good_close.json()["complaint"]["root_cause"] == "WEAR_AND_TEAR"

    # 7. Public customer CSAT 5-star submission
    csat = client.post(f"/api/v1/field/public/track/{tok}/csat", json={"rating": 5, "comment": "Super fast repair"})
    assert csat.status_code == 200
    assert csat.json()["csat_score"] == 5

    # 8. 1-click Push GST Invoice to BooksOS & prevent duplicate push
    push_books = client.post(
        f"/api/v1/field/complaints/{cid}/push-to-books",
        json={"workspace_id": ws, "books_company_id": "demo_company"},
    )
    assert push_books.status_code == 200, push_books.text
    assert push_books.json()["pushed"] is True
    assert Decimal(push_books.json()["gross_total"]) == Decimal("2950.00")
    dup_push = client.post(
        f"/api/v1/field/complaints/{cid}/push-to-books",
        json={"workspace_id": ws, "books_company_id": "demo_company"},
    )
    assert dup_push.status_code == 409

    # 9. Verify Aria cross-suite metrics include open complaints
    m = aria_routes._safe_sqlite_metrics()
    assert m["field_complaints_open"] >= 1


def test_merge_archive_and_full_crud_for_assets_reps_leads_backup(isolated_crm):
    client, _, _ = isolated_crm
    ws = "demo_field_team"

    # Create 2 complaints and merge duplicate
    a = client.post(
        "/api/v1/field/complaints",
        json={"workspace_id": ws, "customer_name": "Beta Hub", "product_name": "UPS 5kVA", "issue_summary": "Main"},
    ).json()["complaint"]
    b = client.post(
        "/api/v1/field/complaints",
        json={"workspace_id": ws, "customer_name": "Beta Hub", "product_name": "UPS 5kVA", "issue_summary": "Dupe"},
    ).json()["complaint"]

    m_res = client.post(
        f"/api/v1/field/complaints/{b['complaint_id']}/merge",
        json={"workspace_id": ws, "target_complaint_id": a["ticket_no"]},
    )
    assert m_res.status_code == 200
    assert m_res.json()["target_ticket_no"] == a["ticket_no"]

    # Archive complaint excludes it from default overview counts
    before_cnt = client.get(f"/api/v1/field/overview?workspace_id={ws}").json()["complaint_counts"]["ALL_COMPLAINS"]
    del_c = client.delete(f"/api/v1/field/complaints/{b['complaint_id']}?workspace_id={ws}")
    assert del_c.status_code == 200
    after_cnt = del_c.json()["complaint_counts"]["ALL_COMPLAINS"]
    assert after_cnt == before_cnt - 1

    # Service Products CRUD + Expiring 30d Alert
    soon = (datetime.now(timezone.utc) + timedelta(days=10)).date().isoformat()
    sp = client.post(
        "/api/v1/field/service-products",
        json={
            "workspace_id": ws,
            "customer_name": "Delta Looms",
            "product_name": "Server UPS",
            "serial_no": "SN-DEL-001",
            "amc_status": "ACTIVE_AMC",
            "expiry_date": soon,
            "amc_value_inr": 12000,
        },
    ).json()["service_product"]
    exp_list = client.get(f"/api/v1/field/service-products/expiring?workspace_id={ws}&days=30").json()["expiring_assets"]
    assert any(x["asset_id"] == sp["asset_id"] for x in exp_list)
    assert client.patch(
        f"/api/v1/field/service-products/{sp['asset_id']}",
        json={"workspace_id": ws, "expiry_date": "2028-06-30"},
    ).json()["service_product"]["expiry_date"] == "2028-06-30"
    assert client.delete(f"/api/v1/field/service-products/{sp['asset_id']}?workspace_id={ws}").status_code == 200

    # Field Reps Edit / Duty Toggle / Delete
    assert client.post(
        "/api/v1/field/reps",
        json={"workspace_id": ws, "rep_code": "REP-99", "full_name": "Temp Tech", "territory": "Vesu"},
    ).status_code == 200
    assert client.patch(
        "/api/v1/field/reps/REP-99",
        json={"workspace_id": ws, "duty_status": "ON_DUTY", "territory": "Adajan"},
    ).json()["rep"]["duty_status"] == "ON_DUTY"
    assert client.delete(f"/api/v1/field/reps/REP-99?workspace_id={ws}").status_code == 200

    # B2B Leads Update -> LOST & Delete
    ld = client.post(
        "/api/v1/field/leads",
        json={"workspace_id": ws, "company_or_name": "Omega Infra", "estimated_value_inr": 75000},
    ).json()["lead"]
    assert client.patch(
        f"/api/v1/field/leads/{ld['lead_id']}",
        json={"workspace_id": ws, "stage": "LOST", "next_action": "Follow up Q3"},
    ).json()["lead"]["stage"] == "LOST"
    assert client.delete(f"/api/v1/field/leads/{ld['lead_id']}?workspace_id={ws}").status_code == 200

    # Complete Workspace Backup Snapshot
    bkp = client.get(f"/api/v1/field/workspace/backup?workspace_id={ws}")
    assert bkp.status_code == 200
    assert bkp.json()["schema_version"] == "field_crm_backup_v2"
    assert len(bkp.json()["complaints"]) >= 1
