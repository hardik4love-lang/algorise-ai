"""
Commercial SaaS Tests for Algorise BooksOS v2.0 (`engine.accounting_commercial` & routes):
- Workspace Sign-Up, Salted PBKDF2 PIN Login & Multi-Tenant Isolation
- Trial Entitlement Gates (402), Manual UPI Checkout, UTR Submission & Founder Admin Activation
- 25% CA Partner Referral Attribution & Multi-GSTIN Branch Quotas
- Stock/HSN Itemized Invoicing, Cancellation Stock Restoration, A4 Invoice PDF DTO & Party Khata
"""

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.accounting import AccountingError, AccountingStore
from engine.accounting_commercial import (
    activate_license_order,
    create_additional_company,
    create_license_order,
    get_company_entitlement,
    get_party_statement,
    get_printable_invoice_payload,
    list_admin_orders,
    list_stock_items_live,
    login_business_workspace,
    post_itemized_voucher,
    register_business_workspace,
    submit_payment_utr,
    update_business_settings,
    upsert_stock_item,
    verify_tenant_session_key,
)
from engine.accounting_phase2 import get_ca_portfolio


def test_workspace_register_login_and_tenant_isolation(tmp_path):
    store = AccountingStore(db_path=tmp_path / "comm.sqlite")
    reg_a = register_business_workspace(
        store,
        business_name="Patel Silk Mills",
        owner_name="Ramesh Patel",
        email="ramesh@patelsilk.in",
        pin="4829",
        gstin="24AABCP9911A1Z4",
        ca_partner_id="ca_mehta_demo",
    )
    cid_a = reg_a["active_company"]["company_id"]
    key_a = reg_a["api_key"]
    assert cid_a.startswith("bk_")
    assert key_a.startswith("alg_bk_")
    assert reg_a["active_company"]["plan_tier"] == "TRIAL"
    assert verify_tenant_session_key(store, cid_a, key_a) is True

    reg_b = register_business_workspace(
        store,
        business_name="Shree Diamonds",
        owner_name="Kiran Shah",
        email="kiran@shreediam.in",
        pin="9911",
    )
    cid_b = reg_b["active_company"]["company_id"]
    assert verify_tenant_session_key(store, cid_b, key_a) is False

    with pytest.raises(AccountingError, match="Invalid workspace PIN"):
        login_business_workspace(store, "ramesh@patelsilk.in", "0000")

    login_ok = login_business_workspace(store, "ramesh@patelsilk.in", "4829")
    assert login_ok["active_company"]["company_id"] == cid_a
    assert verify_tenant_session_key(store, cid_a, login_ok["api_key"]) is True


def test_stock_itemized_invoice_print_and_khata(tmp_path):
    store = AccountingStore(db_path=tmp_path / "inv.sqlite")
    reg = register_business_workspace(
        store,
        business_name="Patel Silk Mills",
        owner_name="Ramesh",
        email="billing@patelsilk.in",
        pin="1234",
        gstin="24AABCP9911A1Z4",
    )
    cid = reg["active_company"]["company_id"]

    update_business_settings(
        store,
        cid,
        upi_vpa="patelsilk@okaxis",
        invoice_prefix="PSM/26-27/",
        bank_details={"bank_name": "HDFC Bank", "account_no": "50200011223344", "ifsc": "HDFC0000123"},
    )
    upsert_stock_item(
        store,
        cid,
        name="60gm Dola Silk",
        hsn_code="5407",
        gst_rate="5.00",
        base_unit="Mtr",
        selling_rate="400.00",
        purchase_rate="320.00",
        opening_qty="100",
    )

    inv1 = post_itemized_voucher(
        store,
        company_id=cid,
        voucher_type="SALES",
        party_name="Mahalaxmi Saree House",
        party_gstin="24AABCM7721Q1Z9",
        voucher_no="PSM/26-27/101",
        items=[{"item_name": "60gm Dola Silk", "hsn_code": "5407", "qty": 15, "unit": "Mtr", "rate": 400, "gst_rate": 5}],
    )
    assert inv1["total_amount"] == "6300.00"

    inv2 = post_itemized_voucher(
        store,
        company_id=cid,
        voucher_type="SALES",
        party_name="Mumbai Saree Bazar",
        party_gstin="27AABCD8812M1Z1",
        voucher_no="PSM/26-27/102",
        items=[{"item_name": "60gm Dola Silk", "hsn_code": "5407", "qty": 10, "unit": "Mtr", "rate": 400, "gst_rate": 5}],
    )
    store.cancel_voucher(cid, inv2["voucher_id"], reason="Order cancelled")

    stock = list_stock_items_live(store, cid)
    assert stock[0]["closing_qty"] == "85.00"

    tb = store.get_trial_balance(cid)
    assert tb["is_balanced"] is True
    assert tb["variance"] == "0.00"

    print_dto = get_printable_invoice_payload(store, cid, inv1["voucher_id"])
    assert print_dto["totals"]["taxable_value"] == "6000.00"
    assert print_dto["totals"]["cgst"] == "150.00"
    assert print_dto["totals"]["sgst"] == "150.00"
    assert "Six Thousand Three Hundred Only" in print_dto["totals"]["amount_in_words"]
    assert "patelsilk%40okaxis" in print_dto["upi_uri"]
    assert "6300.00" in print_dto["upi_uri"]

    khata = get_party_statement(store, cid, "Mahalaxmi Saree House")
    assert khata["closing_balance"] == "6300.00"
    assert khata["closing_side"] == "Dr"


def test_commercial_upi_billing_utr_activation_and_branch_quota(tmp_path, monkeypatch):
    monkeypatch.setenv("FOUNDER_UPI_VPA", "algorise@okhdfcbank")
    store = AccountingStore(db_path=tmp_path / "billing.sqlite")
    reg = register_business_workspace(
        store,
        business_name="Surat Yarn Depot",
        owner_name="Mahesh",
        email="mahesh@suratyarn.in",
        pin="5678",
        gstin="24AABCS7721Q1Z2",
        ca_partner_id="ca_mehta_demo",
    )
    cid = reg["active_company"]["company_id"]
    key = reg["api_key"]

    allowed_cloud, _ = get_company_entitlement(store, cid, "cloud_vault")
    assert allowed_cloud is False

    with pytest.raises(AccountingError, match="Upgrade to Growth"):
        create_additional_company(store, key, "Surat Yarn Branch 2", gstin="27AABCS7721Q1Z1")

    order = create_license_order(store, cid, plan_tier="GROWTH", payment_method="UPI_MANUAL")
    assert order["amount_inr"] == "5999.00"
    assert order["ca_commission_inr"] == "1499.75"
    assert "algorise%40okhdfcbank" in order["upi_uri"]

    utr_res = submit_payment_utr(store, cid, order["order_id"], utr_reference="433199887766", payer_upi="mahesh@upi")
    assert utr_res["status"] == "UTR_SUBMITTED"

    act = activate_license_order(store, order["order_id"], actor="founder_test")
    assert act["status"] == "LICENSE_ACTIVATED"

    allowed_after, _ = get_company_entitlement(store, cid, "cloud_vault")
    assert allowed_after is True

    branch = create_additional_company(store, key, "Surat Yarn Mumbai Branch", gstin="27AABCS7721Q1Z1")
    assert branch["plan_tier"] == "GROWTH"
    assert branch["license_status"] == "PAID_ACTIVE"

    portfolio = get_ca_portfolio(store, "ca_mehta_demo")
    assert any(c["company_id"] == cid and c["ca_rev_share_inr"] == "1499.75" for c in portfolio["clients"])

    admin_view = list_admin_orders(store, status_filter="ACTIVATED")
    assert admin_view["summary"]["activated_arr_inr"] == "5999.00"
    assert admin_view["summary"]["ca_commission_payable_inr"] == "1499.75"


def test_commercial_api_routes_e2e(tmp_path, monkeypatch):
    import engine.accounting_routes as accounting_routes

    monkeypatch.setattr(
        accounting_routes,
        "accounting_store",
        AccountingStore(db_path=tmp_path / "comm_api.db"),
    )
    previous = dict(os.environ)
    os.environ["ENVIRONMENT"] = "development"
    os.environ["MIGRATE_ON_START"] = "false"
    os.environ["REDIS_REQUIRED"] = "false"
    os.environ["ENABLE_EMBEDDED_SCHEDULER"] = "false"
    os.environ["FOUNDER_UPI_VPA"] = "founder@okicici"

    try:
        from fastapi.testclient import TestClient
        from engine.main import app

        with TestClient(app) as client:
            plans = client.get("/api/v1/accounting/plans")
            assert plans.status_code == 200
            assert "GROWTH" in plans.json()["plans"]

            reg = client.post(
                "/api/v1/accounting/workspace/register",
                json={
                    "business_name": "Kothari Impex",
                    "owner_name": "Amit Kothari",
                    "email": "amit@kothari.in",
                    "pin": "7744",
                    "gstin": "24AABCK1122D1Z9",
                },
            )
            assert reg.status_code == 200
            cid = reg.json()["active_company"]["company_id"]
            tok = reg.json()["api_key"]
            hdr = {"X-Algorise-Key": tok}

            # Blocked on trial for cloud sync -> HTTP 402
            blocked = client.post(
                f"/api/v1/accounting/companies/{cid}/vault/sync-push",
                headers=hdr,
                json={"device_id": "laptop", "envelope_b64": "QUxHQkswMQ" + "A" * 40},
            )
            assert blocked.status_code == 402

            # Create UPI order & submit UTR
            ord_resp = client.post(
                f"/api/v1/accounting/companies/{cid}/billing/orders",
                headers=hdr,
                json={"plan_tier": "STARTER", "payment_method": "UPI_MANUAL"},
            )
            assert ord_resp.status_code == 200
            ord_id = ord_resp.json()["order_id"]

            utr_resp = client.post(
                f"/api/v1/accounting/companies/{cid}/billing/orders/{ord_id}/utr",
                headers=hdr,
                json={"utr_reference": "UTR9988776655", "payer_upi": "amit@upi"},
            )
            assert utr_resp.status_code == 200
            assert utr_resp.json()["status"] == "UTR_SUBMITTED"

            # Admin secret guard
            bad_admin = client.post(
                f"/api/v1/accounting/admin/billing/orders/{ord_id}/activate",
                headers={"X-Admin-Key": "wrong"},
                json={"actor": "hacker"},
            )
            assert bad_admin.status_code in (401, 403)

            good_admin = client.post(
                f"/api/v1/accounting/admin/billing/orders/{ord_id}/activate",
                headers={"X-Admin-Key": accounting_routes._settings.admin_secret},
                json={"actor": "founder_desk"},
            )
            assert good_admin.status_code == 200
            assert good_admin.json()["status"] == "LICENSE_ACTIVATED"

            boot = client.get(f"/api/v1/accounting/companies/{cid}/bootstrap", headers=hdr)
            assert boot.status_code == 200
            assert boot.json()["license"]["plan_tier"] == "STARTER"
            assert boot.json()["license"]["license_status"] == "PAID_ACTIVE"
    finally:
        os.environ.clear()
        os.environ.update(previous)
