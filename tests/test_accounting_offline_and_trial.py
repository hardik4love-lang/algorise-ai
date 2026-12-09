"""
Offline PWA, Desktop Launcher, 7-Day Trial, Vault Restore & POS Launch Regression Tests.
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import booksos_desktop
from engine.accounting import AccountingStore
from engine.accounting_commercial import (
    PLAN_CATALOG,
    TRIAL_DAYS,
    get_company_entitlement,
    register_business_workspace,
)


def test_seven_day_trial_duration_and_expiry_gate(tmp_path):
    assert TRIAL_DAYS == 7
    assert PLAN_CATALOG["TRIAL"]["name"] == "7-Day Free Trial"
    assert PLAN_CATALOG["TRIAL"]["badge"] == "7-Day Trial"

    store = AccountingStore(db_path=tmp_path / "trial7.sqlite")
    reg = register_business_workspace(
        store,
        business_name="Seven Day Textiles",
        owner_name="Neha Shah",
        email="neha@sevenday.in",
        pin="4321",
        gstin="24AABCS1122K1Z3",
    )
    cid = reg["active_company"]["company_id"]
    created = datetime.fromisoformat(reg["active_company"]["created_at"])
    valid_until = datetime.fromisoformat(reg["active_company"]["valid_until"])
    span_days = (valid_until - created).total_seconds() / 86400.0
    assert 6.95 <= span_days <= 7.05

    ok_now, _ = get_company_entitlement(store, cid, "voucher")
    assert ok_now is True

    expired_ts = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    with store._connect() as conn:
        conn.execute(
            "UPDATE books_accounts SET valid_until = ? WHERE company_id = ?",
            (expired_ts, cid),
        )

    ok_expired, msg = get_company_entitlement(store, cid, "voucher")
    assert ok_expired is False
    assert "7-day free trial" in msg


def test_offline_desktop_launcher_helpers_and_environment(tmp_path, monkeypatch):
    target_dir = tmp_path / "offline_vault"
    monkeypatch.delenv("ALGORISE_ACCOUNTING_DIR", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "development")

    env_paths = booksos_desktop.configure_offline_environment(str(target_dir))
    assert Path(env_paths["accounting_dir"]).resolve() == target_dir.resolve()
    assert Path(env_paths["accounting_dir"]).is_dir()
    assert os.environ["ALGORISE_ACCOUNTING_DIR"] == str(target_dir.resolve())

    port, already_running = booksos_desktop.choose_port("127.0.0.1", preferred_port=59991)
    assert isinstance(port, int) and port > 0
    assert already_running in (True, False)


def test_offline_pwa_assets_barcode_pos_and_vault_restore_e2e(tmp_path, monkeypatch):
    from scripts.build import sync

    sync(verbose=False)

    import engine.accounting_routes as accounting_routes

    monkeypatch.setattr(
        accounting_routes,
        "accounting_store",
        AccountingStore(db_path=tmp_path / "pwa_pos_api.db"),
    )
    previous = dict(os.environ)
    os.environ["ENVIRONMENT"] = "development"
    os.environ["MIGRATE_ON_START"] = "false"
    os.environ["REDIS_REQUIRED"] = "false"
    os.environ["ENABLE_EMBEDDED_SCHEDULER"] = "false"
    os.environ["FOUNDER_UPI_VPA"] = "demo95624@kotak811"
    os.environ["FOUNDER_UPI_NAME"] = "HARDIK KAKKAD"

    try:
        from fastapi.testclient import TestClient
        from engine.main import app

        with TestClient(app) as client:
            manifest_resp = client.get("/algorise-accounting/manifest.webmanifest")
            assert manifest_resp.status_code == 200
            manifest = json.loads(manifest_resp.text)
            assert manifest["id"] == "/algorise-accounting/"
            assert manifest["display"] == "standalone"
            icon_paths = [i["src"] for i in manifest["icons"]]
            assert "/assets/icon-192.png" in icon_paths
            assert "/assets/icon-512.png" in icon_paths

            for asset_path in (
                "/algorise-accounting/sw.js",
                "/algorise-accounting/offline-sync.js",
                "/algorise-accounting/invoice-print.js",
                "/assets/icon-192.png",
                "/assets/icon-512.png",
                "/algorise-accounting/index.html",
                "/compare/tally-alternative.html",
            ):
                r = client.get(asset_path)
                assert r.status_code == 200, f"{asset_path} returned {r.status_code}"

            html = client.get("/algorise-accounting/index.html").text
            assert 'rel="manifest"' in html
            assert 'id="offlineStatusPill"' in html
            assert 'id="installPwaBtn"' in html
            assert 'id="posBarcodeScan"' in html
            assert 'id="stBarcode"' in html
            assert 'id="printToggleThermalBtn"' in html
            assert "Start 7-Day Free Trial" in html
            assert "14-day" not in html.lower()

            inv_js = client.get("/algorise-accounting/invoice-print.js").text
            assert "openThermalReceiptModal" in inv_js
            assert "Sandbox Preview" in inv_js

            plans = client.get("/api/v1/accounting/plans").json()["plans"]
            assert plans["TRIAL"]["name"] == "7-Day Free Trial"

            reg = client.post(
                "/api/v1/accounting/workspace/register",
                json={
                    "business_name": "Kakkad Silks POS",
                    "owner_name": "Hardik",
                    "email": "pos@kakkadsilks.in",
                    "pin": "5624",
                    "gstin": "24AABCK1122D1Z9",
                },
            ).json()
            cid = reg["active_company"]["company_id"]
            hdr = {"X-Algorise-Key": reg["api_key"]}

            # Barcode field persisted on stock items
            st_resp = client.post(
                f"/api/v1/accounting/companies/{cid}/stock-items",
                headers=hdr,
                json={
                    "name": "Banarasi Saree SKU1",
                    "barcode": "8901234500011",
                    "hsn_code": "5407",
                    "gst_rate": 5.0,
                    "base_unit": "Pcs",
                    "selling_rate": 1500.0,
                    "purchase_rate": 1000.0,
                    "opening_qty": 25.0,
                    "opening_value": 25000.0,
                },
            )
            assert st_resp.status_code == 200
            assert st_resp.json()["barcode"] == "8901234500011"

            # Order checkout includes configured Kotak UPI URI
            ord_resp = client.post(
                f"/api/v1/accounting/companies/{cid}/billing/orders",
                headers=hdr,
                json={"plan_tier": "STARTER", "payment_method": "UPI_MANUAL"},
            )
            assert ord_resp.status_code == 200
            assert "demo95624%40kotak811" in ord_resp.json()["upi_uri"]
            assert ord_resp.json()["payment_rails"]["upi_configured"] is True

            # Browser-decrypted v2 snapshot persists cleanly and stays idempotent on replay
            v2_snap = {
                "schema": "algorise_booksos_v2",
                "state": {
                    "company": {"name": "Kakkad Silks POS", "gstin": "24AABCK1122D1Z9", "stateCode": "24"},
                    "ledgers": [
                        {"name": "Cash Counter", "parentGroup": "Cash-in-Hand", "openingPaise": 500000, "openingDrCr": "DR"},
                        {"name": "Counter Capital", "parentGroup": "Capital Account", "openingPaise": 500000, "openingDrCr": "CR"},
                    ],
                    "stockItems": [
                        {"name": "POS Lace Roll", "barcode": "8901234500099", "hsn_code": "5407", "base_unit": "Pcs", "gst_rate": 5, "selling_rate": 250, "purchase_rate": 180, "opening_qty": 40}
                    ],
                    "vouchers": [
                        {
                            "voucherType": "SALES",
                            "voucherNo": "POS-001",
                            "date": "2026-12-08",
                            "narration": "Counter cash bill",
                            "status": "POSTED",
                            "entries": [
                                {"ledgerName": "Cash Counter", "drCr": "DR", "amountPaise": 105000, "billRef": "POS-001"},
                                {"ledgerName": "Sales GST", "drCr": "CR", "amountPaise": 105000, "billRef": ""},
                            ],
                        }
                    ],
                },
            }
            r1 = client.post(
                f"/api/v1/accounting/companies/{cid}/vault/restore-snapshot",
                headers=hdr,
                json={"snapshot": v2_snap},
            )
            assert r1.status_code == 200
            assert r1.json()["restored_vouchers"] == 1
            assert r1.json()["restored_stock_items"] == 1
            assert r1.json()["trial_balance_balanced"] is True

            # Second restore must skip identical voucher rather than double-posting
            r2 = client.post(
                f"/api/v1/accounting/companies/{cid}/vault/restore-snapshot",
                headers=hdr,
                json={"snapshot": v2_snap},
            )
            assert r2.status_code == 200
            assert r2.json()["restored_vouchers"] == 0
            assert r2.json()["skipped_duplicates"] == 1
    finally:
        os.environ.clear()
        os.environ.update(previous)


def test_launch_security_audit_hardening(tmp_path, monkeypatch):
    from engine.config import Settings

    # 1. Production safety must not crash when MIGRATE_ON_START=False & secrets are set
    prod_cfg = Settings(
        environment="production",
        migrate_on_start=False,
        enforce_production_security=True,
        secret_key="prod-secret-xyz-32-chars-minimum-ok",
        admin_secret="prod-admin-xyz-32-chars-minimum-ok",
        fb_app_secret="prod-fb-xyz-32-chars-minimum-ok",
    )
    prod_cfg.validate_production_safety()

    import engine.accounting_routes as accounting_routes
    import engine.accounting_tally_pro_routes as tally_pro_routes

    store = AccountingStore(db_path=tmp_path / "hardening.db")
    monkeypatch.setattr(accounting_routes, "accounting_store", store)
    monkeypatch.setattr(tally_pro_routes, "accounting_store", store)
    previous = dict(os.environ)
    os.environ["ENVIRONMENT"] = "development"
    os.environ["MIGRATE_ON_START"] = "false"
    os.environ["REDIS_REQUIRED"] = "false"
    os.environ["ENABLE_EMBEDDED_SCHEDULER"] = "false"

    try:
        from fastapi.testclient import TestClient
        from engine.main import app

        with TestClient(app) as client:
            reg = client.post(
                "/api/v1/accounting/workspace/register",
                json={
                    "business_name": "Audit Safe Pvt Ltd",
                    "owner_name": "Hardik",
                    "email": "safe@audit.in",
                    "pin": "9876",
                    "gstin": "24AABCA1234F1Z5",
                },
            ).json()
            cid = reg["active_company"]["company_id"]
            hdr = {"X-Algorise-Key": reg["api_key"]}

            # 2. Viewer API key blocked on mutations (403)
            v_block = client.post(
                f"/api/v1/accounting/companies/{cid}/ledgers",
                headers={"X-Algorise-Key": "alg_readonly_key_002"},
                json={"name": "Rogue Ledger", "parent_group": "Indirect Expenses"},
            )
            assert v_block.status_code == 403

            # 3. Demo CA firm cannot link real tenant company
            ca_block = client.post(
                "/api/v1/accounting/ca/demo_ca_firm_01/clients",
                json={
                    "firm_name": "Fake CA",
                    "company_id": cid,
                    "company_name": "Victim Corp",
                    "company_gstin": "24AABCA1234F1Z5",
                },
            )
            assert ca_block.status_code == 403

            # 4. Trial 25-voucher cap enforced on /vouchers/pro too
            for idx in range(25):
                ok = client.post(
                    f"/api/v1/accounting/companies/{cid}/vouchers/pro",
                    headers=hdr,
                    json={
                        "voucher_type": "JOURNAL",
                        "voucher_no": f"JV-{idx+1}",
                        "voucher_date": "2026-12-08",
                        "entries": [
                            {"ledger_name": "Cash", "dr_cr": "DR", "amount": 100.0},
                            {"ledger_name": "Capital Account", "dr_cr": "CR", "amount": 100.0},
                        ],
                    },
                )
                assert ok.status_code == 200
            cap_hit = client.post(
                f"/api/v1/accounting/companies/{cid}/vouchers/pro",
                headers=hdr,
                json={
                    "voucher_type": "JOURNAL",
                    "voucher_no": "JV-26",
                    "voucher_date": "2026-12-08",
                    "entries": [
                        {"ledger_name": "Cash", "dr_cr": "DR", "amount": 100.0},
                        {"ledger_name": "Capital Account", "dr_cr": "CR", "amount": 100.0},
                    ],
                },
            )
            assert cap_hit.status_code == 402

            # 5. Paid plan expiry enforces HTTP 402
            with store._connect() as conn:
                conn.execute(
                    "UPDATE books_accounts SET plan_tier='STARTER', license_status='PAID_ACTIVE', valid_until='2020-01-01T00:00:00+00:00' WHERE company_id=?",
                    (cid,),
                )
            paid_expired = client.post(
                f"/api/v1/accounting/companies/{cid}/vouchers",
                headers=hdr,
                json={
                    "voucher_type": "JOURNAL",
                    "voucher_no": "JV-27",
                    "voucher_date": "2026-12-08",
                    "entries": [
                        {"ledger_name": "Cash", "dr_cr": "DR", "amount": 100.0},
                        {"ledger_name": "Capital Account", "dr_cr": "CR", "amount": 100.0},
                    ],
                },
            )
            assert paid_expired.status_code == 402
    finally:
        os.environ.clear()
        os.environ.update(previous)
