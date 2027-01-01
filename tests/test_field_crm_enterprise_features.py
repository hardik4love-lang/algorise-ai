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

    # Blank phone_last4 must be rejected (403) when customer has phone number; valid last-4 succeeds
    pub_bad = client.post(
        f"/api/v1/field/public/track/{tok}/approve-quote",
        json={"action": "APPROVE", "customer_name": "Dr. Mehta", "phone_last4": ""},
    )
    assert pub_bad.status_code == 403

    pub_app = client.post(
        f"/api/v1/field/public/track/{tok}/approve-quote",
        json={"action": "APPROVE", "customer_name": "Dr. Mehta", "phone_last4": "7889"},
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
    assert bkp.json()["schema_version"] == "field_crm_backup_v3"
    assert "complaint_attachments" in bkp.json()
    assert len(bkp.json()["complaints"]) >= 1


def test_rbac_photos_payments_godown_stock_deduction_customers_and_branding(isolated_crm, tmp_path, monkeypatch):
    import engine.hrms_routes as hrms_routes

    client, _, test_store = isolated_crm
    hrms_db = tmp_path / "hrms_test.db"
    monkeypatch.setattr(hrms_routes, "HRMS_DB_PATH", hrms_db)
    hrms_routes._init_hrms_db()

    # Seed PeopleOS stock item for real godown outward deduction verification
    ws = "prod_rbac_ws"
    token_owner = _register_live_ws(client, ws, "4321")
    from engine.config import get_settings as _gs
    plat_key = [k for k, v in _gs().api_keys.items() if not isinstance(v, dict) or v.get("role") != "viewer"][0]
    hrms_resp = client.post(
        "/api/v1/hrms/stock/items",
        headers={"X-Algorise-Key": plat_key},
        json={
            "workspace_id": ws,
            "sku": "SP-FUSER-100",
            "item_name": "HP Fuser Kit",
            "category": "Spares",
            "unit": "Nos",
            "opening_qty": 10.0,
            "reorder_level": 2.0,
            "unit_cost_inr": 2500.0,
        },
    )
    assert hrms_resp.status_code == 200, hrms_resp.text

    # Owner configures branding & creates 2 reps (TECH-A with PIN, TECH-B without)
    assert client.patch(
        "/api/v1/field/workspace/settings",
        headers={"X-Algorise-Key": token_owner},
        json={
            "workspace_id": ws,
            "company_name": "Angel Service Pro",
            "company_gstin": "24AABCA1234F1Z5",
            "company_address": "Surat Textile Market",
            "company_phone": "+919825011220",
            "company_upi_vpa": "angel@icici",
        },
    ).status_code == 200

    assert client.post(
        "/api/v1/field/reps",
        headers={"X-Algorise-Key": token_owner},
        json={"workspace_id": ws, "rep_code": "TECH-A", "full_name": "Arjun Tech", "territory": "Ring Road", "pin": "1122"},
    ).status_code == 200
    assert client.post(
        "/api/v1/field/reps",
        headers={"X-Algorise-Key": token_owner},
        json={"workspace_id": ws, "rep_code": "TECH-B", "full_name": "Bhavin Tech", "territory": "BKC"},
    ).status_code == 200

    tech_tok = client.post(
        "/api/v1/field/workspace/login",
        json={"workspace_id": ws, "rep_code": "TECH-A", "pin": "1122"},
    ).json()["session_key"]

    # Create Ticket 1 assigned to TECH-A and Ticket 2 assigned to TECH-B
    t1 = client.post(
        "/api/v1/field/complaints",
        headers={"X-Algorise-Key": token_owner},
        json={
            "workspace_id": ws,
            "customer_name": "Mahavir Dyeing",
            "customer_phone": "+919876543210",
            "customer_gstin": "27AABCM9999K1Z1",
            "customer_state_code": "27",
            "product_name": "LaserJet M428",
            "issue_summary": "Fuser error",
            "assigned_rep_code": "TECH-A",
            "status": "QUOTATION_GIVEN",
        },
    ).json()["complaint"]
    t2 = client.post(
        "/api/v1/field/complaints",
        headers={"X-Algorise-Key": token_owner},
        json={"workspace_id": ws, "customer_name": "Kaveri Mills", "product_name": "UPS", "issue_summary": "Fault", "assigned_rep_code": "TECH-B"},
    ).json()["complaint"]

    # RBAC: Technician blocked from admin actions AND from modifying TECH-B's ticket
    assert client.get(f"/api/v1/field/workspace/backup?workspace_id={ws}", headers={"X-Algorise-Key": tech_tok}).status_code == 403
    assert client.delete(f"/api/v1/field/complaints/{t1['complaint_id']}?workspace_id={ws}", headers={"X-Algorise-Key": tech_tok}).status_code == 403
    assert client.delete(f"/api/v1/field/reps/TECH-B?workspace_id={ws}", headers={"X-Algorise-Key": tech_tok}).status_code == 403
    assert client.post(f"/api/v1/field/complaints/{t1['complaint_id']}/push-to-books", headers={"X-Algorise-Key": tech_tok}, json={"workspace_id": ws}).status_code == 403
    assert client.patch(f"/api/v1/field/complaints/{t2['complaint_id']}", headers={"X-Algorise-Key": tech_tok}, json={"workspace_id": ws, "status": "VISIT"}).status_code == 403

    # RBAC: Technician CAN toggle own duty & attach site photo to OWN ticket
    assert client.patch(f"/api/v1/field/reps/TECH-A", headers={"X-Algorise-Key": tech_tok}, json={"workspace_id": ws, "duty_status": "ON_DUTY"}).status_code == 200
    att = client.post(
        f"/api/v1/field/complaints/{t1['complaint_id']}/attachments",
        headers={"X-Algorise-Key": tech_tok},
        json={"workspace_id": ws, "tag": "AFTER", "filename": "fuser.jpg", "data_url": "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQ=="},
    )
    assert att.status_code == 200, att.text

    # Add SKU-linked part item & test Public Portal phone_last4 challenge
    client.put(
        f"/api/v1/field/complaints/{t1['complaint_id']}/items",
        headers={"X-Algorise-Key": token_owner},
        json={"workspace_id": ws, "items": [{"item_name": "HP Fuser Kit", "sku": "SP-FUSER-100", "qty": 2, "unit_rate_inr": 2500, "gst_pct": 18}]},
    )
    pub_info = client.get(f"/api/v1/field/public/track/{t1['tracking_token']}").json()
    assert pub_info["requires_phone_verification"] is True
    assert pub_info["customer_phone_masked"] == "******3210"
    assert len(pub_info["proof_photos"]) == 1
    assert client.post(f"/api/v1/field/public/track/{t1['tracking_token']}/approve-quote", json={"action": "APPROVE", "phone_last4": "0000"}).status_code == 403
    assert client.post(f"/api/v1/field/public/track/{t1['tracking_token']}/approve-quote", json={"action": "APPROVE", "phone_last4": "3210"}).status_code == 200

    # Complete visit with on-site UPI payment & deduct_stock=True -> verifies PeopleOS stock went 10 -> 8!
    fin = client.post(
        f"/api/v1/field/complaints/{t1['complaint_id']}/visit-event",
        headers={"X-Algorise-Key": tech_tok},
        json={
            "workspace_id": ws,
            "event_action": "COMPLETE",
            "payment_status": "PAID",
            "payment_mode": "UPI",
            "paid_amount_inr": 5900.0,
            "payment_ref": "UTR449911",
            "deduct_stock": True,
        },
    )
    assert fin.status_code == 200, fin.text
    assert fin.json()["stock_sync"]["deducted"][0]["balance_after"] == "8.00"
    assert fin.json()["complaint"]["payment_status"] == "PAID"

    # Owner pushes BooksOS GST Sales Invoice + Auto RECEIPT voucher using customer state 27 (IGST)
    inv = client.post(
        f"/api/v1/field/complaints/{t1['complaint_id']}/push-to-books",
        headers={"X-Algorise-Key": token_owner},
        json={"workspace_id": ws, "books_company_id": "demo_company"},
    )
    assert inv.status_code == 200, inv.text
    assert Decimal(inv.json()["gross_total"]) == Decimal("5900.00")
    assert inv.json()["receipt_id"].startswith("VCH-")
    assert inv.json()["receipt_no"] == f"RCP-{t1['ticket_no']}"
    vchs = test_store.get_vouchers("demo_company")
    assert any(v["voucher_type"] == "RECEIPT" and v["voucher_no"] == f"RCP-{t1['ticket_no']}" for v in vchs)

    # Unified Customer 360 directory & Per-Rep TA/DA Summary + Link Rotation
    custs = client.get(f"/api/v1/field/customers?workspace_id={ws}", headers={"X-Algorise-Key": token_owner}).json()["customers"]
    m_cust = next(x for x in custs if x["customer_name"] == "Mahavir Dyeing")
    assert Decimal(m_cust["paid_inr"]) == Decimal("5900.00")
    assert Decimal(m_cust["unpaid_inr"]) == Decimal("0.00")
    assert client.get(f"/api/v1/field/reps/ta-da-summary?workspace_id={ws}", headers={"X-Algorise-Key": token_owner}).status_code == 200

    old_tok = t1["tracking_token"]
    rot = client.post(f"/api/v1/field/complaints/{t1['complaint_id']}/rotate-tracking-token?workspace_id={ws}", headers={"X-Algorise-Key": token_owner})
    assert rot.status_code == 200
    assert rot.json()["tracking_token"] != old_tok
    assert client.get(f"/api/v1/field/public/track/{old_tok}").status_code == 404
    assert client.get(f"/api/v1/field/public/track/{rot.json()['tracking_token']}").status_code == 200


def test_top3_business_sla_dispatch_warranty_pm_pricebook_customer360_bulk_and_notify(isolated_crm):
    client, _, _ = isolated_crm
    ws = "flagship_ops_ws"
    tok = _register_live_ws(client, ws, "9090")
    hdr = {"X-Algorise-Key": tok}

    # 1. Business-hours SLA helper skips off-hours (18:30 IST + 4h CRITICAL -> next business day 12:30 IST, NOT 22:30 IST!)
    ist_tz = timezone(timedelta(minutes=330))
    fri_evening_utc = datetime(2026, 12, 18, 18, 30, tzinfo=ist_tz).astimezone(timezone.utc)
    due_iso = field_routes._compute_sla_due_at("CRITICAL", fri_evening_utc, work_start_hour=9, work_end_hour=19, work_days="0,1,2,3,4,5", tz_offset_min=330)
    due_ist = datetime.fromisoformat(due_iso).astimezone(ist_tz)
    assert due_ist.date().isoformat() == "2026-12-19"
    assert due_ist.hour == 12 and due_ist.minute == 30

    # Configure workspace business hours & invoice terms
    ws_upd = client.patch(
        "/api/v1/field/workspace/settings",
        headers=hdr,
        json={"workspace_id": ws, "company_name": "Apex HVAC & IT", "work_start_hour": 9, "work_end_hour": 19, "invoice_prefix": "APX"},
    )
    assert ws_upd.status_code == 200
    assert ws_upd.json()["workspace"]["invoice_prefix"] == "APX"

    # 2. Pricebook CRUD & integration with parts-catalog
    pb = client.post(
        "/api/v1/field/pricebook",
        headers=hdr,
        json={"workspace_id": ws, "sku": "SVC-DIAG-99", "item_name": "Express Board Diagnostics", "item_type": "SERVICE", "unit_rate_inr": 650, "gst_pct": 18, "hsn_sac": "998713"},
    )
    assert pb.status_code == 200, pb.text
    pb_id = pb.json()["item"]["pricebook_id"]
    cat_skus = [p["sku"] for p in client.get(f"/api/v1/field/parts-catalog?workspace_id={ws}", headers=hdr).json()["parts"]]
    assert "SVC-DIAG-99" in cat_skus

    # 3. Active AMC Asset with due PM today -> Check coverage -> Auto PM Generation
    today_ist = (datetime.now(timezone.utc) + timedelta(minutes=330)).date().isoformat()
    sp = client.post(
        "/api/v1/field/service-products",
        headers=hdr,
        json={
            "workspace_id": ws,
            "customer_name": "Star Pharma Labs",
            "customer_phone": "+919825099111",
            "product_name": "Daikin Precision Chiller 10T",
            "serial_no": "SN-DK-1001",
            "amc_status": "ACTIVE_AMC",
            "expiry_date": "2027-12-31",
            "pm_frequency": "QUARTERLY",
            "next_pm_date": today_ist,
            "amc_value_inr": 24000,
        },
    )
    assert sp.status_code == 200, sp.text
    cov = client.get(f"/api/v1/field/complaints/check-coverage?workspace_id={ws}&serial_no=SN-DK-1001", headers=hdr)
    assert cov.status_code == 200
    assert cov.json()["matched"] is True
    assert cov.json()["billing_type"] == "ACTIVE_AMC"

    assert client.post(
        "/api/v1/field/reps",
        headers=hdr,
        json={"workspace_id": ws, "rep_code": "ENG-01", "full_name": "Rohan Patel", "territory": "GIDC", "duty_status": "ON_DUTY"},
    ).status_code == 200

    pm_gen = client.post(
        "/api/v1/field/service-products/generate-due-pm",
        headers=hdr,
        json={"workspace_id": ws, "assigned_rep_code": "ENG-01"},
    )
    assert pm_gen.status_code == 200, pm_gen.text
    assert pm_gen.json()["generated_count"] == 1
    # Running again skips because open PM ticket already exists
    pm_gen2 = client.post("/api/v1/field/service-products/generate-due-pm", headers=hdr, json={"workspace_id": ws})
    assert pm_gen2.json()["generated_count"] == 0

    # 4. Auto-coverage complaint + Dispatch Board conflict check + Bulk Action
    c_new = client.post(
        "/api/v1/field/complaints",
        headers=hdr,
        json={
            "workspace_id": ws,
            "customer_name": "Star Pharma Labs",
            "customer_phone": "+919825099111",
            "product_name": "Daikin Precision Chiller 10T",
            "serial_no": "SN-DK-1001",
            "issue_summary": "Compressor pressure check",
            "assigned_rep_code": "ENG-01",
            "scheduled_start_at": f"{today_ist}T10:30",
            "scheduled_duration_min": 60,
        },
    )
    assert c_new.status_code == 200, c_new.text
    comp_d = c_new.json()["complaint"]
    assert comp_d["billing_type"] == "ACTIVE_AMC"
    assert len(c_new.json()["schedule_conflicts"]) == 1  # overlaps 10:00 PM visit

    board = client.get(f"/api/v1/field/dispatch-board?workspace_id={ws}&date_str={today_ist}", headers=hdr).json()
    assert board["conflicts_count"] >= 1
    assert board["engineers"][0]["rep_code"] == "ENG-01"

    bulk = client.post(
        "/api/v1/field/complaints/bulk-action",
        headers=hdr,
        json={"workspace_id": ws, "complaint_ids": [comp_d["complaint_id"]], "status": "VISIT", "priority": "HIGH"},
    )
    assert bulk.status_code == 200 and bulk.json()["updated_count"] == 1

    # 5. Customer 360 Master Upsert + Detail + Notification Log
    cust_up = client.post(
        "/api/v1/field/customers",
        headers=hdr,
        json={
            "workspace_id": ws,
            "customer_name": "Star Pharma Labs",
            "customer_phone": "+919825099111",
            "customer_gstin": "24AABCS1234D1Z2",
            "city": "Vadodara",
            "notes": "Key VIP hospital contract",
        },
    )
    assert cust_up.status_code == 200
    ckey = cust_up.json()["customer"]["customer_key"]
    c360 = client.get(f"/api/v1/field/customers/{ckey}?workspace_id={ws}", headers=hdr).json()
    assert c360["customer"]["customer_gstin"] == "24AABCS1234D1Z2"
    assert len(c360["assets"]) == 1 and len(c360["complaints"]) == 2

    ntf = client.post(
        f"/api/v1/field/complaints/{comp_d['complaint_id']}/notify",
        headers=hdr,
        json={"workspace_id": ws, "template_key": "TECH_ASSIGNED"},
    )
    assert ntf.status_code == 200 and "track=" in ntf.json()["message_text"]
    assert len(client.get(f"/api/v1/field/notifications?workspace_id={ws}&complaint_id={comp_d['complaint_id']}", headers=hdr).json()["notifications"]) == 1

    # Delete pricebook item cleanly
    assert client.delete(f"/api/v1/field/pricebook/{pb_id}?workspace_id={ws}", headers=hdr).status_code == 200
    # Verify backup includes new collections while preserving v3 contract
    bkp_json = client.get(f"/api/v1/field/workspace/backup?workspace_id={ws}", headers=hdr).json()
    assert bkp_json["schema_version"] == "field_crm_backup_v3"
    assert len(bkp_json["customers"]) == 1 and len(bkp_json["notification_logs"]) == 1


def test_team_roster_and_three_tier_admin_office_engineer_rbac(isolated_crm):
    client, _, _ = isolated_crm

    # 1. Demo workspace exposes the 4 named team members safely without PIN hashes
    demo_team = client.get("/api/v1/field/team?workspace_id=demo_field_team")
    assert demo_team.status_code == 200
    demo_members = {m["user_code"]: m for m in demo_team.json()["team_members"]}
    assert demo_members["ADM-01"]["full_name"] == "Ritesh Desai" and demo_members["ADM-01"]["role"] == "ADMIN"
    assert demo_members["OFF-01"]["full_name"] == "Yash Sharma" and demo_members["OFF-01"]["role"] == "OFFICE"
    assert demo_members["ENG-01"]["full_name"] == "Shivam" and demo_members["ENG-01"]["role"] == "ENGINEER"
    assert demo_members["ENG-02"]["full_name"] == "Hardik" and demo_members["ENG-02"]["role"] == "ENGINEER"
    for member in demo_members.values():
        assert "pin_hash" not in member and "pin_salt" not in member and "has_pin" in member

    # 2. Register live workspace onboarding all 4 named roles in one atomic payload
    ws = "live_desai_team"
    reg = client.post(
        "/api/v1/field/workspace/register",
        json={
            "workspace_id": ws,
            "company_name": "Desai Field Services",
            "operator_name": "Ritesh Desai",
            "pin": "1111",
            "team_members": [
                {"workspace_id": ws, "user_code": "ADM-01", "full_name": "Ritesh Desai", "role": "ADMIN", "role_title": "Owner & Admin", "territory": "HQ", "pin": "1111"},
                {"workspace_id": ws, "user_code": "OFF-01", "full_name": "Yash Sharma", "role": "OFFICE", "role_title": "Office Desk", "territory": "HO Desk", "pin": "2222"},
                {"workspace_id": ws, "user_code": "ENG-01", "full_name": "Shivam", "role": "ENGINEER", "role_title": "Field Engineer", "territory": "Zone A", "pin": "3333"},
                {"workspace_id": ws, "user_code": "ENG-02", "full_name": "Hardik", "role": "ENGINEER", "role_title": "Field Engineer", "territory": "Zone B", "pin": "4444"},
            ],
        },
    )
    assert reg.status_code == 200, reg.text
    owner_hdr = {"X-Algorise-Key": reg.json()["session_key"]}

    # Verify Engineers synced automatically into field_reps & dispatch-board
    ov = client.get(f"/api/v1/field/overview?workspace_id={ws}", headers=owner_hdr).json()
    rep_names = {r["rep_code"]: r["full_name"] for r in ov["reps"]}
    assert rep_names["ENG-01"] == "Shivam" and rep_names["ENG-02"] == "Hardik"
    disp = client.get(f"/api/v1/field/dispatch-board?workspace_id={ws}", headers=owner_hdr).json()
    assert {e["rep_code"] for e in disp["engineers"]} >= {"ENG-01", "ENG-02"}

    # 3. Role-specific PIN logins
    assert client.post("/api/v1/field/workspace/login", json={"workspace_id": ws, "staff_code": "OFF-01", "pin": "9999"}).status_code == 401
    off_login = client.post("/api/v1/field/workspace/login", json={"workspace_id": ws, "staff_code": "OFF-01", "pin": "2222"})
    assert off_login.status_code == 200 and off_login.json()["role"] == "OFFICE" and off_login.json()["operator_name"] == "Yash Sharma"
    off_hdr = {"X-Algorise-Key": off_login.json()["session_key"]}

    eng1_login = client.post("/api/v1/field/workspace/login", json={"workspace_id": ws, "staff_code": "ENG-01", "pin": "3333"})
    assert eng1_login.status_code == 200 and eng1_login.json()["role"] == "TECHNICIAN" and eng1_login.json()["rep_code"] == "ENG-01" and eng1_login.json()["operator_name"] == "Shivam"
    eng1_hdr = {"X-Algorise-Key": eng1_login.json()["session_key"]}

    eng2_login = client.post("/api/v1/field/workspace/login", json={"workspace_id": ws, "staff_code": "ENG-02", "pin": "4444"})
    assert eng2_login.status_code == 200 and eng2_login.json()["role"] == "TECHNICIAN" and eng2_login.json()["rep_code"] == "ENG-02" and eng2_login.json()["operator_name"] == "Hardik"

    adm_login = client.post("/api/v1/field/workspace/login", json={"workspace_id": ws, "staff_code": "ADM-01", "pin": "1111"})
    assert adm_login.status_code == 200 and adm_login.json()["role"] == "ADMIN" and adm_login.json()["operator_name"] == "Ritesh Desai"
    adm_hdr = {"X-Algorise-Key": adm_login.json()["session_key"]}

    # 4. OFFICE (Yash Sharma) Allowed Ops (A2): tickets, dispatch, quotes, pricebook, Customer 360, GST invoice, archive
    assert client.get(f"/api/v1/field/team?workspace_id={ws}", headers=off_hdr).status_code == 200
    assert client.get(f"/api/v1/field/dispatch-board?workspace_id={ws}", headers=off_hdr).status_code == 200
    c1 = client.post("/api/v1/field/complaints", headers=off_hdr, json={"workspace_id": ws, "customer_name": "Alpha Mill", "product_name": "Online UPS", "issue_summary": "Battery bank fault", "assigned_rep_code": "ENG-01"}).json()["complaint"]["complaint_id"]
    c2 = client.post("/api/v1/field/complaints", headers=off_hdr, json={"workspace_id": ws, "customer_name": "Beta Spinners", "product_name": "Barcode Printer", "issue_summary": "Printhead alignment", "assigned_rep_code": "ENG-02"}).json()["complaint"]["complaint_id"]
    c_arch = client.post("/api/v1/field/complaints", headers=off_hdr, json={"workspace_id": ws, "customer_name": "Gamma Traders", "product_name": "CCTV NVR", "issue_summary": "Archive check"}).json()["complaint"]["complaint_id"]

    assert client.post("/api/v1/field/pricebook", headers=off_hdr, json={"workspace_id": ws, "sku": "OFF-SVC-01", "item_name": "Visit & Inspection", "item_type": "SERVICE", "unit_rate_inr": 500, "gst_pct": 18}).status_code == 200
    assert client.post("/api/v1/field/customers", headers=off_hdr, json={"workspace_id": ws, "customer_name": "Alpha Mill", "customer_phone": "+919825011223", "city": "Surat"}).status_code == 200
    assert client.put(f"/api/v1/field/complaints/{c1}/items", headers=off_hdr, json={"workspace_id": ws, "items": [{"item_name": "Visit & Inspection", "qty": 1, "unit_rate_inr": 500, "gst_pct": 18}]}).status_code == 200
    assert client.post(f"/api/v1/field/complaints/{c1}/push-to-books", headers=off_hdr, json={"workspace_id": ws, "gst_rate": 18.0}).status_code == 200
    assert client.delete(f"/api/v1/field/complaints/{c_arch}?workspace_id={ws}&hard_delete=false", headers=off_hdr).status_code == 200

    # 5. OFFICE (Yash Sharma) Blocked Ops (403): PIN reset, company settings, backup, permanent delete, team/rep admin
    assert client.post("/api/v1/field/workspace/change-pin", headers=off_hdr, json={"workspace_id": ws, "current_pin": "1111", "new_pin": "5555"}).status_code == 403
    assert client.patch("/api/v1/field/workspace/settings", headers=off_hdr, json={"workspace_id": ws, "company_name": "Unauthorized Rename"}).status_code == 403
    assert client.get(f"/api/v1/field/workspace/backup?workspace_id={ws}", headers=off_hdr).status_code == 403
    assert client.delete(f"/api/v1/field/complaints/{c_arch}?workspace_id={ws}&hard_delete=true", headers=off_hdr).status_code == 403
    assert client.post("/api/v1/field/team", headers=off_hdr, json={"workspace_id": ws, "user_code": "ENG-03", "full_name": "Unauthorized", "role": "ENGINEER"}).status_code == 403
    assert client.patch("/api/v1/field/team/ENG-01", headers=off_hdr, json={"workspace_id": ws, "role": "ADMIN"}).status_code == 403
    assert client.delete(f"/api/v1/field/team/ENG-02?workspace_id={ws}", headers=off_hdr).status_code == 403
    assert client.post("/api/v1/field/reps", headers=off_hdr, json={"workspace_id": ws, "rep_code": "REP-99", "full_name": "Rogue Rep", "territory": "Surat"}).status_code == 403
    assert client.delete(f"/api/v1/field/reps/ENG-01?workspace_id={ws}", headers=off_hdr).status_code == 403

    # 6. ENGINEER (Shivam ENG-01) Own-Job Allowed vs Other-Job/Office/Admin Blocked (403)
    assert client.patch(f"/api/v1/field/complaints/{c1}", headers=eng1_hdr, json={"workspace_id": ws, "status": "VISIT", "engineer_remark": "Checked UPS battery bank"}).status_code == 200
    assert client.patch(f"/api/v1/field/complaints/{c2}", headers=eng1_hdr, json={"workspace_id": ws, "status": "VISIT"}).status_code == 403
    assert client.get(f"/api/v1/field/team?workspace_id={ws}", headers=eng1_hdr).status_code == 403
    assert client.post("/api/v1/field/pricebook", headers=eng1_hdr, json={"workspace_id": ws, "sku": "ENG-X", "item_name": "Blocked", "unit_rate_inr": 100}).status_code == 403
    assert client.post(f"/api/v1/field/complaints/{c2}/push-to-books", headers=eng1_hdr, json={"workspace_id": ws, "gst_rate": 18.0}).status_code == 403
    assert client.delete(f"/api/v1/field/complaints/{c1}?workspace_id={ws}&hard_delete=false", headers=eng1_hdr).status_code == 403

    # 7. ADMIN (Ritesh Desai ADM-01) Full Access: edit team, settings, sanitized backup, hard delete
    assert client.patch("/api/v1/field/team/OFF-01", headers=adm_hdr, json={"workspace_id": ws, "territory": "Central Office", "role_title": "Lead Office Coordinator"}).status_code == 200
    assert client.patch("/api/v1/field/workspace/settings", headers=adm_hdr, json={"workspace_id": ws, "company_name": "Desai Field Services Pvt Ltd"}).status_code == 200
    bkp = client.get(f"/api/v1/field/workspace/backup?workspace_id={ws}", headers=adm_hdr)
    assert bkp.status_code == 200
    bkp_team = bkp.json()["team_members"]
    assert len(bkp_team) == 4 and all("pin_hash" not in tm and "pin_salt" not in tm for tm in bkp_team)
    assert client.delete(f"/api/v1/field/complaints/{c_arch}?workspace_id={ws}&hard_delete=true", headers=adm_hdr).status_code == 200


def test_mobile_hardening_otp_mask_rbac_idempotency_restore(isolated_crm):
    client, _, _ = isolated_crm

    # 1. Demo Sandbox must seed ENG-01 Shivam (TKT-1016) & ENG-02 Hardik (TKT-1017)
    demo_ov = client.get("/api/v1/field/overview?workspace_id=demo_field_team").json()
    demo_tickets = {c["ticket_no"]: c for c in demo_ov["complaints"]}
    assert demo_tickets["TKT-1016"]["assigned_rep_code"] == "ENG-01"
    assert demo_tickets["TKT-1017"]["assigned_rep_code"] == "ENG-02"

    # 2. Register live workspace + atomic enroll-preset
    ws = "live_hardening_ws"
    adm_tok = _register_live_ws(client, ws, "9090")
    adm_hdr = {"X-Algorise-Key": adm_tok}
    preset = client.post(
        "/api/v1/field/team/enroll-preset",
        headers=adm_hdr,
        json={
            "workspace_id": ws,
            "members": [
                {"workspace_id": ws, "user_code": "ADM-01", "full_name": "Ritesh Desai", "role": "ADMIN", "pin": "1111"},
                {"workspace_id": ws, "user_code": "OFF-01", "full_name": "Yash Sharma", "role": "OFFICE", "pin": "2222"},
                {"workspace_id": ws, "user_code": "ENG-01", "full_name": "Shivam", "role": "ENGINEER", "pin": "3333"},
                {"workspace_id": ws, "user_code": "ENG-02", "full_name": "Hardik", "role": "ENGINEER", "pin": "4444"},
            ],
        },
    )
    assert preset.status_code == 200
    assert preset.json()["enrolled_count"] == 4

    eng1_tok = client.post("/api/v1/field/workspace/login", json={"workspace_id": ws, "pin": "3333", "rep_code": "ENG-01"}).json()["session_key"]
    off_tok = client.post("/api/v1/field/workspace/login", json={"workspace_id": ws, "pin": "2222", "rep_code": "OFF-01"}).json()["session_key"]
    eng1_hdr = {"X-Algorise-Key": eng1_tok}
    off_hdr = {"X-Algorise-Key": off_tok}

    # 3. Split-brain PIN sync & active session revocation on PIN change or disable
    pin_sync = client.patch("/api/v1/field/reps/ENG-01", headers=adm_hdr, json={"workspace_id": ws, "pin": "7777"})
    assert pin_sync.status_code == 200
    assert client.get(f"/api/v1/field/overview?workspace_id={ws}", headers=eng1_hdr).status_code == 401
    assert client.post("/api/v1/field/workspace/login", json={"workspace_id": ws, "pin": "3333", "rep_code": "ENG-01"}).status_code == 401
    eng1_new_tok = client.post("/api/v1/field/workspace/login", json={"workspace_id": ws, "pin": "7777", "rep_code": "ENG-01"}).json()["session_key"]
    eng1_hdr = {"X-Algorise-Key": eng1_new_tok}

    # Disabling OFF-01 revokes session immediately, re-enable restores login ability
    assert client.patch("/api/v1/field/team/OFF-01", headers=adm_hdr, json={"workspace_id": ws, "is_active": False}).status_code == 200
    assert client.get(f"/api/v1/field/overview?workspace_id={ws}", headers=off_hdr).status_code == 401
    assert client.patch("/api/v1/field/team/OFF-01", headers=adm_hdr, json={"workspace_id": ws, "is_active": True}).status_code == 200
    off_hdr = {"X-Algorise-Key": client.post("/api/v1/field/workspace/login", json={"workspace_id": ws, "pin": "2222", "rep_code": "OFF-01"}).json()["session_key"]}

    # 4. Idempotency-Key deduplicates complaint POST & creates 2 assigned jobs
    idem_hdr = {**off_hdr, "X-Idempotency-Key": "idem-cmp-001"}
    r_dup1 = client.post("/api/v1/field/complaints", headers=idem_hdr, json={"workspace_id": ws, "customer_name": "Kiran Tex", "customer_phone": "9825012345", "product_name": "UPS 5kVA", "issue_summary": "Trip", "priority": "HIGH", "assigned_rep_code": "ENG-01", "customer_lat": 21.1702, "customer_lng": 72.8311, "quotation_amount_inr": 1180.0})
    r_dup2 = client.post("/api/v1/field/complaints", headers=idem_hdr, json={"workspace_id": ws, "customer_name": "Kiran Tex", "customer_phone": "9825012345", "product_name": "UPS 5kVA", "issue_summary": "Trip", "priority": "HIGH", "assigned_rep_code": "ENG-01", "customer_lat": 21.1702, "customer_lng": 72.8311, "quotation_amount_inr": 1180.0})
    assert r_dup1.status_code == 200 and r_dup2.status_code == 200
    assert r_dup1.json()["complaint"]["complaint_id"] == r_dup2.json()["complaint"]["complaint_id"]
    c1 = r_dup1.json()["complaint"]["complaint_id"]
    tok1 = r_dup1.json()["complaint"]["tracking_token"]
    c2 = client.post("/api/v1/field/complaints", headers=off_hdr, json={"workspace_id": ws, "customer_name": "Peer Job", "product_name": "Printer", "issue_summary": "Other", "assigned_rep_code": "ENG-02"}).json()["complaint"]["complaint_id"]

    # 5. Engineer RBAC boundaries, overview scoping & PATCH field allowlist
    ov_eng = client.get(f"/api/v1/field/overview?workspace_id={ws}", headers=eng1_hdr).json()
    assert [c["complaint_id"] for c in ov_eng["complaints"]] == [c1]
    assert ov_eng["leads"] == [] and ov_eng["team_members"] == []
    assert ov_eng["kpis"]["receivables_due_inr"] == "0.00" and ov_eng["kpis"]["billed_total_inr"] == "0.00"
    assert ov_eng["complaints"][0]["closure_otp"] == ""
    assert client.get(f"/api/v1/field/customers?workspace_id={ws}", headers=eng1_hdr).status_code == 403
    assert client.post("/api/v1/field/service-products", headers=eng1_hdr, json={"workspace_id": ws, "customer_name": "Test Customer", "product_name": "Test Product", "serial_no": "SN-BLOCK-01"}).status_code == 403
    assert client.post("/api/v1/field/complaints/bulk-import", headers=eng1_hdr, json={"workspace_id": ws, "items": [{"customer_name": "Test Cust", "product_name": "Test Prod", "issue_summary": "Blocked check"}]}).status_code == 403
    assert client.post("/api/v1/field/attendance/ping", headers=eng1_hdr, json={"workspace_id": ws, "rep_code": "ENG-02", "event_type": "GPS_PING", "lat": 21.17, "lng": 72.83}).status_code == 403
    # Attempt by engineer to alter restricted Admin/Office fields (priority, assigned_rep_code) fails 403; allowed fields succeed 200
    assert client.patch(f"/api/v1/field/complaints/{c1}", headers=eng1_hdr, json={"workspace_id": ws, "priority": "LOW", "assigned_rep_code": "ENG-02", "status": "VISIT"}).status_code == 403
    patch_ok = client.patch(f"/api/v1/field/complaints/{c1}", headers=eng1_hdr, json={"workspace_id": ws, "status": "VISIT", "resolution_notes": "Checked site"})
    assert patch_ok.status_code == 200
    assert patch_ok.json()["complaint"]["priority"] == "HIGH" and patch_ok.json()["complaint"]["assigned_rep_code"] == "ENG-01"

    # 6. OTP masking for engineer + customer reveal-otp + EN_ROUTE -> CHECK_IN (geofence) -> CHECK_OUT -> COMPLETE
    gen_eng = client.post(f"/api/v1/field/complaints/{c1}/generate-otp?workspace_id={ws}", headers=eng1_hdr).json()
    assert gen_eng["generated"] is True and gen_eng["otp_active"] is True and gen_eng["closure_otp"] == ""
    assert client.post(f"/api/v1/field/public/track/{tok1}/reveal-otp", json={"phone_last4": "9999"}).status_code == 403
    rev = client.post(f"/api/v1/field/public/track/{tok1}/reveal-otp", json={"phone_last4": "2345"})
    assert rev.status_code == 200
    real_otp = rev.json()["closure_otp"]
    assert len(real_otp) == 4

    assert client.post(f"/api/v1/field/complaints/{c1}/visit-event", headers=eng1_hdr, json={"workspace_id": ws, "event_action": "EN_ROUTE"}).status_code == 200
    ci = client.post(f"/api/v1/field/complaints/{c1}/visit-event", headers=eng1_hdr, json={"workspace_id": ws, "event_action": "CHECK_IN", "lat": 21.1705, "lng": 72.8312}).json()
    assert ci["gps_captured"] is True and ci["geofence_status"] == "ON_SITE_VERIFIED"
    assert client.post(f"/api/v1/field/complaints/{c1}/visit-event", headers=eng1_hdr, json={"workspace_id": ws, "event_action": "CHECK_OUT", "lat": 21.1706, "lng": 72.8313}).status_code == 200

    # 7. SVG attachment rejected (XSS guard), PAYMENT_PROOF PNG allowed
    assert client.post(f"/api/v1/field/complaints/{c1}/attachments", headers=eng1_hdr, json={"workspace_id": ws, "tag": "BEFORE", "filename": "x.svg", "data_url": "data:image/svg+xml;base64,PHN2Zz4="}).status_code == 400
    assert client.post(f"/api/v1/field/complaints/{c1}/attachments", headers=eng1_hdr, json={"workspace_id": ws, "tag": "PAYMENT_PROOF", "filename": "upi.png", "data_url": "data:image/png;base64,iVBORw0KGgo="}).status_code == 200

    # 8. WA +91 link normalization & positive payment receipt validation
    assert client.post(f"/api/v1/field/complaints/{c1}/notify", headers=off_hdr, json={"workspace_id": ws, "template_key": "PAYMENT_RECEIPT", "channel": "WHATSAPP_LINK"}).status_code == 400
    done = client.post(
        f"/api/v1/field/complaints/{c1}/visit-event",
        headers=eng1_hdr,
        json={
            "workspace_id": ws,
            "event_action": "COMPLETE",
            "closure_otp": real_otp,
            "checklist_json": '{"load_tested": true}',
            "signed_by_name": "Kiran Patel",
            "signature_data": "data:image/png;base64,iVBORw0KGgo=",
            "payment_status": "PAID",
            "payment_mode": "UPI",
            "paid_amount_inr": 1180.0,
        },
    ).json()
    assert done["complaint"]["status"] == "RESOLVED" and done["complaint"]["closure_otp"] == ""
    wa_rcp = client.post(f"/api/v1/field/complaints/{c1}/notify", headers=off_hdr, json={"workspace_id": ws, "template_key": "PAYMENT_RECEIPT", "channel": "WHATSAPP_LINK"}).json()
    assert "wa.me/919825012345" in wa_rcp["whatsapp_ready_url"]

    # 9. BooksOS GST-inclusive fallback when quotation=1180 has no line items (must equal 1180.00, NOT 1392.40)
    books_res = client.post(f"/api/v1/field/complaints/{c1}/push-to-books", headers=off_hdr, json={"workspace_id": ws, "books_company_id": "demo_company", "gst_rate": 18.0})
    assert books_res.status_code == 200, books_res.text
    assert Decimal(books_res.json()["gross_total"]) == Decimal("1180.00")

    # 10. Workspace Backup -> Restore round-trip (Admin only; Office blocked 403)
    bkp_json = client.get(f"/api/v1/field/workspace/backup?workspace_id={ws}", headers=adm_hdr).json()
    ws_b = "live_restore_target"
    adm_b_hdr = {"X-Algorise-Key": _register_live_ws(client, ws_b, "8080")}
    assert client.post("/api/v1/field/workspace/restore", headers=off_hdr, json={"workspace_id": ws, "backup": bkp_json}).status_code == 403
    rst = client.post("/api/v1/field/workspace/restore", headers=adm_b_hdr, json={"workspace_id": ws_b, "backup": bkp_json})
    assert rst.status_code == 200
    assert rst.json()["counts"]["complaints"] == 2
    ov_b = client.get(f"/api/v1/field/overview?workspace_id={ws_b}", headers=adm_b_hdr).json()
    assert ov_b["complaint_counts"]["ALL_COMPLAINS"] == 2


def test_epson_manual_entry_custom_options_live_presence_security_and_challan(isolated_crm):
    """Covers manual Epson workflows, + Custom types, live presence & TA/DA guard, mobile auth security, 409 conflict & challan receipt."""
    client, _, _ = isolated_crm
    ws = "live_epson_ops"
    reg = client.post(
        "/api/v1/field/workspace/register",
        json={
            "workspace_id": ws,
            "company_name": "Epson Service Partners",
            "operator_name": "Ritesh Desai",
            "pin": "1111",
            "team_members": [
                {"workspace_id": ws, "user_code": "ADM-01", "full_name": "Ritesh Desai", "role": "ADMIN", "role_title": "Admin Head", "pin": "1111"},
                {"workspace_id": ws, "user_code": "OFF-01", "full_name": "Yash Sharma", "role": "OFFICE", "role_title": "Office Desk", "pin": "2222"},
                {"workspace_id": ws, "user_code": "ENG-01", "full_name": "Shivam", "role": "ENGINEER", "role_title": "Lead Engineer", "pin": "3333"},
                {"workspace_id": ws, "user_code": "ENG-02", "full_name": "Hardik", "role": "ENGINEER", "role_title": "Field Engineer"},
            ],
        },
    )
    assert reg.status_code == 200, reg.text
    adm_hdr = {"X-Algorise-Key": reg.json()["session_key"]}

    # Matrix D: Directory non-PII, no master-PIN fallback on staff without PIN, DB name anti-spoof, lockout & switch-user
    dir_res = client.get(f"/api/v1/field/workspace/directory?workspace_id={ws}")
    assert dir_res.status_code == 200
    dir_data = dir_res.json()
    staff_by_code = {s["staff_code"]: s for s in dir_data["staff"]}
    assert staff_by_code["ADM-01"]["has_pin"] is True and staff_by_code["ENG-02"]["has_pin"] is False
    for s in dir_data["staff"]:
        assert "phone" not in s and "pin_hash" not in s

    # ENG-02 has NO personal PIN configured -> must NOT fall back to owner master PIN "1111"
    no_fallback = client.post("/api/v1/field/workspace/login", json={"workspace_id": ws, "staff_code": "ENG-02", "pin": "1111"})
    assert no_fallback.status_code == 403

    # Assign Hardik's personal PIN & test operator_name spoofing prevention + switch-user
    assert client.patch(f"/api/v1/field/team/ENG-02", headers=adm_hdr, json={"workspace_id": ws, "pin": "4444"}).status_code == 200
    spoof_try = client.post(
        "/api/v1/field/workspace/login",
        json={"workspace_id": ws, "staff_code": "ENG-01", "pin": "3333", "operator_name": "FakeSpoofer"},
    )
    assert spoof_try.status_code == 200
    assert spoof_try.json()["operator_name"] == "Shivam"
    eng1_key = spoof_try.json()["session_key"]

    sw = client.post(
        "/api/v1/field/workspace/switch-user",
        headers={"X-Algorise-Key": eng1_key},
        json={"workspace_id": ws, "staff_code": "ENG-02", "pin": "4444"},
    )
    assert sw.status_code == 200
    assert sw.json()["operator_name"] == "Hardik"
    eng2_key = sw.json()["session_key"]
    eng2_hdr = {"X-Algorise-Key": eng2_key}
    # Old ENG-01 session was revoked cleanly by switch-user
    assert client.get(f"/api/v1/field/overview?workspace_id={ws}", headers={"X-Algorise-Key": eng1_key}).status_code == 401

    # Progressive lockout on 5 wrong attempts for OFF-01
    for attempt in range(4):
        assert client.post("/api/v1/field/workspace/login", json={"workspace_id": ws, "staff_code": "OFF-01", "pin": "9999"}).status_code == 401
    assert client.post("/api/v1/field/workspace/login", json={"workspace_id": ws, "staff_code": "OFF-01", "pin": "9999"}).status_code == 429

    # Logout must succeed even with expired/revoked token
    assert client.post(f"/api/v1/field/workspace/logout?workspace_id={ws}", headers={"X-Algorise-Key": eng1_key}).status_code == 200

    # Matrix A: Manual Epson printer complaint + optional-serial service product & matching by brand_model
    blank_cmp = client.post(
        "/api/v1/field/complaints",
        headers=adm_hdr,
        json={"workspace_id": ws, "customer_name": "   ", "product_name": "Epson", "issue_summary": "Paper jam"},
    )
    assert blank_cmp.status_code == 400

    epson_asset = client.post(
        "/api/v1/field/service-products",
        headers=adm_hdr,
        json={
            "workspace_id": ws,
            "customer_name": "Sunrise Digital Print",
            "customer_phone": "9825011122",
            "product_name": "Printer",
            "device_category": "Epson Printer",
            "brand_model": "Epson EcoTank L3250",
            "serial_no": "",
            "amc_status": "ACTIVE_AMC",
            "expiry_date": "2027-12-31",
            "amc_value_inr": 1500.50,
        },
    )
    assert epson_asset.status_code == 200, epson_asset.text
    asset_obj = epson_asset.json()["service_product"]
    assert asset_obj["serial_no"].startswith("SN-")
    assert asset_obj["device_category"] == "Epson Printer"

    # Matrix B: Create custom status, device category, root cause, payment mode -> use in complaint
    for grp, lbl in (
        ("COMPLAINT_STATUS", "Epson Head Cleaning"),
        ("DEVICE_CATEGORY", "Epson Plotter"),
        ("ROOT_CAUSE", "Ink Pad Full"),
        ("PAYMENT_MODE", "GPay Business"),
    ):
        co = client.post(
            "/api/v1/field/custom-options",
            headers=adm_hdr,
            json={"workspace_id": ws, "option_group": grp, "label": lbl, "color_tone": "indigo"},
        )
        assert co.status_code == 200, co.text

    epson_cmp = client.post(
        "/api/v1/field/complaints",
        headers=adm_hdr,
        json={
            "workspace_id": ws,
            "customer_name": "Sunrise Digital Print",
            "customer_phone": "9825011122",
            "product_name": "Epson EcoTank L3250",
            "device_category": "Epson Plotter",
            "service_category": "Head Maintenance",
            "issue_summary": "Ink waste pad counter reset needed",
            "status": "EPSON_HEAD_CLEANING",
            "root_cause": "INK_PAD_FULL",
            "payment_mode": "GPAY_BUSINESS",
            "assigned_rep_code": "ENG-02",
        },
    )
    assert epson_cmp.status_code == 200, epson_cmp.text
    comp_d = epson_cmp.json()["complaint"]
    assert comp_d["status"] == "EPSON_HEAD_CLEANING"
    assert comp_d["billing_type"] == "ACTIVE_AMC"
    assert epson_cmp.json()["complaint_counts"]["EPSON_HEAD_CLEANING"] == 1
    assert comp_d["version"] == 1

    # Matrix C: Live presence heartbeat & TA/DA GPS jitter guard + /delta RBAC filter
    hb1 = client.post(
        "/api/v1/field/presence/heartbeat",
        headers=eng2_hdr,
        json={"workspace_id": ws, "presence_state": "ON_DUTY", "gps_sharing_enabled": True, "lat": 21.1702, "lng": 72.8311, "accuracy_m": 15.0, "current_complaint_id": comp_d["complaint_id"]},
    )
    assert hb1.status_code == 200 and hb1.json()["ta_da_ping_logged"] is True
    # Tiny ~25m jitter drift must update live coordinates WITHOUT logging TA/DA billable ping
    hb_jitter = client.post(
        "/api/v1/field/presence/heartbeat",
        headers=eng2_hdr,
        json={"workspace_id": ws, "presence_state": "ON_DUTY", "gps_sharing_enabled": True, "lat": 21.1704, "lng": 72.8312, "accuracy_m": 12.0},
    )
    assert hb_jitter.status_code == 200 and hb_jitter.json()["ta_da_ping_logged"] is False
    # Real ~500m movement logs billable ping
    hb_move = client.post(
        "/api/v1/field/presence/heartbeat",
        headers=eng2_hdr,
        json={"workspace_id": ws, "presence_state": "EN_ROUTE", "gps_sharing_enabled": True, "lat": 21.1755, "lng": 72.8311, "accuracy_m": 12.0},
    )
    assert hb_move.status_code == 200 and hb_move.json()["ta_da_ping_logged"] is True

    delta_adm = client.get(f"/api/v1/field/delta?workspace_id={ws}&since_seq=0", headers=adm_hdr).json()
    assert len(delta_adm["team_presence"]) >= 4
    assert any(e["entity_id"] == comp_d["complaint_id"] for e in delta_adm["events"])

    # Matrix E: Concurrency 409 conflict & enforced sign-off & public portal Challan receipt
    p_ok = client.patch(
        f"/api/v1/field/complaints/{comp_d['complaint_id']}",
        headers=adm_hdr,
        json={"workspace_id": ws, "quotation_amount_inr": 650.0, "expected_version": 1},
    )
    assert p_ok.status_code == 200 and p_ok.json()["complaint"]["version"] == 2

    # Stale expected_version=1 must fail with 409 VERSION_CONFLICT
    p_stale = client.patch(
        f"/api/v1/field/complaints/{comp_d['complaint_id']}",
        headers=eng2_hdr,
        json={"workspace_id": ws, "resolution_notes": "Stale overwrite attempt", "expected_version": 1},
    )
    assert p_stale.status_code == 409 and p_stale.json()["detail"]["code"] == "VERSION_CONFLICT"

    # Enforced sign-off without signature rejected 400
    bad_comp = client.post(
        f"/api/v1/field/complaints/{comp_d['complaint_id']}/visit-event",
        headers=eng2_hdr,
        json={"workspace_id": ws, "event_action": "COMPLETE", "enforce_signoff": True, "signed_by_name": "Ramesh", "completion_remarks": "Cleaned head"},
    )
    assert bad_comp.status_code == 400

    good_comp = client.post(
        f"/api/v1/field/complaints/{comp_d['complaint_id']}/visit-event",
        headers=eng2_hdr,
        json={
            "workspace_id": ws,
            "event_action": "COMPLETE",
            "enforce_signoff": True,
            "expected_version": 2,
            "signature_data": "data:image/png;base64,iVBORw0KGgo=",
            "signed_by_name": "Ramesh Patel",
            "completion_remarks": "Replaced waste ink pad and tested Epson L3250",
            "customer_closure_notes": "Customer verified print nozzle check",
            "payment_status": "PAID",
            "payment_mode": "GPAY_BUSINESS",
            "paid_amount_inr": 650.0,
        },
    )
    assert good_comp.status_code == 200, good_comp.text
    done_c = good_comp.json()["complaint"]
    assert done_c["status"] == "RESOLVED" and done_c["signed_by_name"] == "Ramesh Patel"

    trk = client.get(f"/api/v1/field/public/track/{done_c['tracking_token']}").json()
    assert trk["completion_remarks"] == "Replaced waste ink pad and tested Epson L3250"
    assert trk["customer_closure_notes"] == "Customer verified print nozzle check"
    assert trk["signed_by_name"] == "Ramesh Patel"
    assert trk["signature_data"].startswith("data:image/png;base64,")
    assert trk["assigned_rep_name"] == "Hardik"

    bkp_out = client.get(f"/api/v1/field/workspace/backup?workspace_id={ws}", headers=adm_hdr).json()
    assert len(bkp_out["custom_options"]) >= 4



