"""Tests for Guardian Angel Cloud Sentinel routes (/api/v1/guardian/*)."""

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture
def guardian_client(tmp_path, monkeypatch):
    """TestClient with isolated SQLite DB and cleared caches/env."""
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("MIGRATE_ON_START", "false")
    monkeypatch.setenv("REDIS_REQUIRED", "false")
    monkeypatch.setenv("ENABLE_EMBEDDED_SCHEDULER", "false")
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    monkeypatch.delenv("FOUNDER_UPI_VPA", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)

    import engine.guardian_routes as gr

    test_db = tmp_path / "guardian_test.db"
    monkeypatch.setattr(gr, "TELEMETRY_DB_PATH", test_db)
    gr.TRIAGE_CACHE.clear()
    gr._init_guardian_db()

    from engine.main import app

    with TestClient(app) as client:
        yield client


def test_guardian_health_endpoint(guardian_client):
    resp = guardian_client.get("/api/v1/guardian/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "HEALTHY"
    assert data["version"] == "3.2.0"
    assert data["stripe_configured"] is False
    assert data["upi_configured"] is False


def test_triage_blocks_bare_spoofed_and_disposable_links(guardian_client):
    r1 = guardian_client.post(
        "/api/v1/guardian/triage",
        json={
            "channel": "URL",
            "content": "https://irs.gov.verify-tax.top/claim",
            "region": "US",
        },
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["threat_score"] >= 70
    assert d1["category"] == "CRITICAL_FRAUD"
    assert d1["senior_safe"] is False
    assert d1["extracted_urls"][0]["verdict"] == "MALICIOUS"

    r2 = guardian_client.post(
        "/api/v1/guardian/triage",
        json={
            "channel": "TEXT",
            "content": "USPS missed your parcel at track-usps-alert.top",
            "region": "US",
        },
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["threat_score"] >= 70
    assert d2["senior_safe"] is False


def test_triage_verifies_official_domains_and_healthcare_lifelines(guardian_client):
    official = guardian_client.post(
        "/api/v1/guardian/triage",
        json={
            "channel": "URL",
            "content": "Official check: https://www.irs.gov/refunds",
            "region": "US",
        },
    )
    assert official.status_code == 200
    do = official.json()
    assert do["threat_score"] < 35
    assert do["senior_safe"] is True
    assert do["extracted_urls"][0]["verdict"] == "SAFE_OFFICIAL"

    clinic = guardian_client.post(
        "/api/v1/guardian/triage",
        json={
            "channel": "TEXT",
            "content": "NHS clinic appointment scheduled with Dr. Brown at St Mary's Hospital.",
            "region": "UK",
        },
    )
    assert clinic.status_code == 200
    dc = clinic.json()
    assert dc["threat_score"] == 0
    assert dc["category"] == "SAFE_HEALTHCARE"
    assert dc["senior_safe"] is True


def test_orders_pricing_and_gated_extension_download(guardian_client, monkeypatch):
    # 1. All 3 paid self-serve tiers
    indiv = guardian_client.post(
        "/api/v1/guardian/orders",
        json={
            "plan_tier": "individual",
            "region": "US",
            "customer_name": "Solo User",
            "customer_email": "solo@example.com",
        },
    ).json()
    assert indiv["amount"] == 9.99
    assert indiv["currency"] == "USD"
    assert indiv["interval"] == "month"
    assert indiv["license_status"] == "pending_payment"
    assert indiv["license_key"].startswith("GA-")

    fam_resp = guardian_client.post(
        "/api/v1/guardian/orders",
        json={
            "plan_tier": "family",
            "region": "US",
            "customer_name": "Alice Smith",
            "customer_email": "alice@example.com",
            "senior_name": "Margaret",
            "payment_method": "auto",
        },
    )
    assert fam_resp.status_code == 200
    fam_data = fam_resp.json()
    assert fam_data["payment_mode"] == "concierge_invoice"
    assert fam_data["checkout_url"] is None
    assert fam_data["amount"] == 19.99
    assert fam_data["currency"] == "USD"
    assert "t.me/Aassqqee_bot" in fam_data["telegram_activation_url"]

    annual = guardian_client.post(
        "/api/v1/guardian/orders",
        json={
            "plan_tier": "family_annual",
            "region": "US",
            "customer_name": "Annual Family",
            "customer_email": "annual@example.com",
        },
    ).json()
    assert annual["amount"] == 149.00
    assert annual["interval"] == "year"

    monkeypatch.setenv("FOUNDER_UPI_VPA", "algorise@okicici")
    in_resp = guardian_client.post(
        "/api/v1/guardian/orders",
        json={
            "plan_tier": "family",
            "region": "IN",
            "customer_name": "Rohan Patel",
            "customer_email": "rohan@example.com",
            "payment_method": "upi",
        },
    )
    assert in_resp.status_code == 200
    in_data = in_resp.json()
    assert in_data["payment_mode"] == "upi_direct"
    assert in_data["upi_uri"].startswith("upi://pay?")
    assert "algorise%40okicici" in in_data["upi_uri"]
    assert in_data["currency"] == "INR"

    # 2. Extension download and license verify MUST reject unactivated / pending keys
    ver_pending = guardian_client.get(f"/api/v1/guardian/license/verify?license_key={indiv['license_key']}").json()
    assert ver_pending["valid"] is True
    assert ver_pending["active"] is False

    dl_blocked = guardian_client.get(f"/api/v1/guardian/package/extension?license_key={indiv['license_key']}")
    assert dl_blocked.status_code == 403

    # 3. Admin activation unlocks both verify and extension download
    monkeypatch.setenv("ADMIN_SECRET", "test-admin-secret")
    act = guardian_client.post(
        "/api/v1/guardian/license/activate",
        headers={"X-Admin-Secret": "test-admin-secret"},
        json={"license_key": indiv["license_key"]},
    )
    assert act.status_code == 200 and act.json()["activated"] is True

    ver_active = guardian_client.get(f"/api/v1/guardian/license/verify?license_key={indiv['license_key']}").json()
    assert ver_active["active"] is True

    dl_ok = guardian_client.get(f"/api/v1/guardian/package/extension?license_key={indiv['license_key']}")
    assert dl_ok.status_code == 200
    assert dl_ok.headers["content-type"] == "application/zip"
    assert len(dl_ok.content) > 1000

    bad_resp = guardian_client.post(
        "/api/v1/guardian/orders",
        json={
            "plan_tier": "nonexistent_plan",
            "customer_name": "Test",
            "customer_email": "test@example.com",
        },
    )
    assert bad_resp.status_code == 400


def test_clips_alert_family_and_telemetry_stats(guardian_client):
    clips = guardian_client.get("/api/v1/guardian/clips").json()
    assert clips["total_clips"] == 3
    assert all(c["video_url"].startswith("/assets/reels/") for c in clips["clips"])

    alert = guardian_client.post(
        "/api/v1/guardian/alert-family",
        json={
            "protected_name": "Margaret <script>",
            "channel": "CALL",
            "scam_type": "IRS Gift Card Demand",
            "threat_score": 95,
            "threat_snippet": "Buy Target cards now",
            "region": "US",
        },
    )
    assert alert.status_code == 200
    assert alert.json()["protected_name"] == "Margaret <script>"

    # Trigger 1 scam scan + 1 telemetry event + 1 order and verify live counts
    guardian_client.post(
        "/api/v1/guardian/triage",
        json={"channel": "CALL", "content": "IRS arrest warrant buy $2500 Target gift card", "region": "US"},
    )
    guardian_client.post(
        "/api/v1/guardian/telemetry",
        json={"event_name": "download_extension", "surface": "index", "meta": {"v": "3.2.0"}},
    )
    guardian_client.post(
        "/api/v1/guardian/orders",
        json={"plan_tier": "individual", "customer_name": "Bob", "customer_email": "bob@example.com"},
    )

    stats = guardian_client.get("/api/v1/guardian/stats").json()
    assert stats["scans_processed"] == 1
    assert stats["scams_blocked"] == 1
    assert stats["orders_created"] == 1
    assert stats["events_recorded"] == 1


def test_guardian_stripe_webhook_and_meta_sandbox(guardian_client, monkeypatch):
    import hashlib
    import hmac
    import json
    import time

    # 1. Create pending Stripe order (mock webhook confirmation)
    order = guardian_client.post(
        "/api/v1/guardian/orders",
        json={
            "plan_tier": "individual",
            "region": "US",
            "customer_name": "Stripe Buyer",
            "customer_email": "stripe@example.com",
        },
    ).json()
    order_id = order["order_id"]
    lic_key = order["license_key"]

    secret = "demo_stripe_hmac_guardian_123"
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", secret)
    ts = str(int(time.time()))
    event_body = json.dumps(
        {
            "id": "evt_test_01",
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_123",
                    "client_reference_id": order_id,
                    "payment_status": "paid",
                    "metadata": {"order_id": order_id, "license_key": lic_key},
                }
            },
        }
    ).encode("utf-8")
    sig_hex = hmac.new(secret.encode("utf-8"), f"{ts}.".encode("utf-8") + event_body, hashlib.sha256).hexdigest()

    # Invalid signature must be rejected
    bad_wh = guardian_client.post(
        "/api/v1/guardian/stripe/webhook",
        content=event_body,
        headers={"Stripe-Signature": f"t={ts},v1=0000deadbeef", "Content-Type": "application/json"},
    )
    assert bad_wh.status_code == 400

    # Valid signed webhook auto-activates license
    ok_wh = guardian_client.post(
        "/api/v1/guardian/stripe/webhook",
        content=event_body,
        headers={"Stripe-Signature": f"t={ts},v1={sig_hex}", "Content-Type": "application/json"},
    )
    assert ok_wh.status_code == 200
    assert ok_wh.json()["activated_license"] == lic_key

    ver = guardian_client.get(f"/api/v1/guardian/orders/{order_id}/verify-session").json()
    assert ver["paid"] is True
    assert ver["status"] == "active"

    # 2. Verify Meta webhook sandbox verification endpoint
    sb_payload = '{"entry":[{"changes":[{"value":{"text":"Price su che? Call 9820011223"}}]}]}'
    sb_secret = "demo_meta_hmac_secret"
    sb_sig = "sha256=" + hmac.new(sb_secret.encode("utf-8"), sb_payload.encode("utf-8"), hashlib.sha256).hexdigest()
    sb_resp = guardian_client.post(
        "/api/v1/meta/webhook/sandbox-verify",
        json={"payload": sb_payload, "secret": sb_secret, "provided_signature": sb_sig},
    )
    assert sb_resp.status_code == 200
    assert sb_resp.json()["action"] == "HIDE_AND_ROUTE"
    assert sb_resp.json()["phone_detected"] is True

    # 3. Spaced phone + competitor poaching + Gujarati NLP precision in sandbox
    poach_payload = '{"entry":[{"changes":[{"value":{"text":"Check my page direct factory half rate DM me for cheap GALAXY 5XL +91 98250 44118"}}]}]}'
    poach_resp = guardian_client.post(
        "/api/v1/meta/webhook/sandbox-verify",
        json={"payload": poach_payload, "secret": sb_secret},
    )
    assert poach_resp.status_code == 200
    pdata = poach_resp.json()
    assert pdata["action"] == "HIDE_AND_ROUTE"
    assert pdata["phone_detected"] is True
    assert pdata["poach_risk_detected"] is True
    assert "GALAXY" in pdata["matched_sku"]["name"]

    # 4. Guardian Digital Arrest + Levenshtein typosquatting + Corporate $49 desk
    scam = guardian_client.post(
        "/api/v1/guardian/triage",
        json={
            "channel": "CALL",
            "content": "CBI officer says digital arrest issued for narcotics parcel; login at https://paypa1.com/verify",
            "region": "IN",
        },
    )
    assert scam.status_code == 200
    assert scam.json()["category"] == "CRITICAL_FRAUD"
    assert any("typosquat" in r.lower() or "lookalike" in r.lower() for u in scam.json()["extracted_urls"] for r in u["reasons"])

    corp_order = guardian_client.post(
        "/api/v1/guardian/orders",
        json={"plan_tier": "corporate", "region": "US", "customer_name": "Ops Dir", "customer_email": "ops@acme.com"},
    )
    assert corp_order.status_code == 200
    assert corp_order.json()["amount"] == 49.0
