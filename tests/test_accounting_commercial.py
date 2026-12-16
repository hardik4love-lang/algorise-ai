"""
Commercial SaaS Tests for Algorise BooksOS v2.0 (`engine.accounting_commercial` & routes):
- Workspace Sign-Up, Salted PBKDF2 PIN Login & Multi-Tenant Isolation
- Trial Entitlement Gates (402), Manual UPI Checkout, UTR Submission & Founder Admin Activation
- 25% CA Partner Referral Attribution & Multi-GSTIN Branch Quotas
- Stock/HSN Itemized Invoicing, Cancellation Stock Restoration, A4 Invoice PDF DTO & Party Khata
"""

import base64
import os
import smtplib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.accounting import AccountingError, AccountingStore
from engine.accounting_commercial import (
    activate_license_order,
    change_workspace_pin,
    create_additional_company,
    create_license_order,
    generate_gstr1_gstr3b_json,
    get_company_entitlement,
    get_party_statement,
    get_printable_invoice_payload,
    list_admin_orders,
    list_stock_items_live,
    login_business_workspace,
    post_itemized_voucher,
    register_business_workspace,
    reset_workspace_pin_admin,
    submit_payment_utr,
    update_business_settings,
    upsert_stock_item,
    verify_tenant_session_key,
    verify_workspace_pin,
)
from engine.accounting_phase2 import get_ca_portfolio
from engine.accounting_vault import seal_algobk_envelope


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

    with pytest.raises(AccountingError, match="Multi-GST Enterprise"):
        create_additional_company(store, key, "Surat Yarn Branch 2", gstin="27AABCS7721Q1Z1")

    # Verify Monthly (500/30d), Annual (5000/365d), Single Lifetime (15000) & Multi-GST (30000)
    m_ord = create_license_order(store, cid, plan_tier="MONTHLY", payment_method="UPI_MANUAL")
    assert m_ord["amount_inr"] == "500.00"
    assert create_license_order(store, cid, plan_tier="STARTER")["amount_inr"] == "5000.00"
    assert create_license_order(store, cid, plan_tier="GROWTH")["amount_inr"] == "15000.00"

    order = create_license_order(store, cid, plan_tier="ENTERPRISE", payment_method="UPI_MANUAL")
    assert order["amount_inr"] == "30000.00"
    assert order["ca_commission_inr"] == "7500.00"
    assert "algorise%40okhdfcbank" in order["upi_uri"]

    utr_res = submit_payment_utr(store, cid, order["order_id"], utr_reference="433199887766", payer_upi="mahesh@upi")
    assert utr_res["status"] == "UTR_SUBMITTED"

    act = activate_license_order(store, order["order_id"], actor="founder_test")
    assert act["status"] == "LICENSE_ACTIVATED"
    assert act["valid_until"][:4] >= "2100"

    allowed_after, _ = get_company_entitlement(store, cid, "cloud_vault")
    assert allowed_after is True

    branch = create_additional_company(store, key, "Surat Yarn Mumbai Branch", gstin="27AABCS7721Q1Z1")
    assert branch["plan_tier"] == "ENTERPRISE"
    assert branch["license_status"] == "PAID_ACTIVE"

    portfolio = get_ca_portfolio(store, "ca_mehta_demo")
    assert any(c["company_id"] == cid and c["ca_rev_share_inr"] == "7500.00" for c in portfolio["clients"])

    admin_view = list_admin_orders(store, status_filter="ACTIVATED")
    assert admin_view["summary"]["activated_arr_inr"] == "30000.00"
    assert admin_view["summary"]["ca_commission_payable_inr"] == "7500.00"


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

            # Verify valid_until present on admin order listing (> activated_at date)
            adm_list = client.get(
                "/api/v1/accounting/admin/billing/orders",
                headers={"X-Admin-Key": accounting_routes._settings.admin_secret},
            )
            assert adm_list.status_code == 200
            matched_ord = [o for o in adm_list.json()["orders"] if o["order_id"] == ord_id][0]
            assert matched_ord["license_valid_until"] > matched_ord["activated_at"]

            # Verify Security PIN endpoint
            assert client.post(f"/api/v1/accounting/companies/{cid}/verify-pin", headers=hdr, json={"pin": "wrong"}).status_code == 401
            assert client.post(f"/api/v1/accounting/companies/{cid}/verify-pin", headers=hdr, json={"pin": "7744"}).status_code == 200

            # Rotate & admin-reset PIN
            assert client.post(
                f"/api/v1/accounting/companies/{cid}/change-pin",
                headers=hdr,
                json={"current_pin": "7744", "new_pin": "9090"},
            ).status_code == 200
            assert client.post(f"/api/v1/accounting/companies/{cid}/verify-pin", headers=hdr, json={"pin": "9090"}).status_code == 200

            assert client.post(
                "/api/v1/accounting/admin/workspace/reset-pin",
                headers={"X-Admin-Key": accounting_routes._settings.admin_secret},
                json={"email": "amit@kothari.in", "new_pin": "5151"},
            ).status_code == 200
            assert client.post(f"/api/v1/accounting/companies/{cid}/verify-pin", headers=hdr, json={"pin": "5151"}).status_code == 200

            # GSTR export endpoint
            gstr = client.get(f"/api/v1/accounting/companies/{cid}/gstr-export", headers=hdr)
            assert gstr.status_code == 200
            assert "gstr1" in gstr.json() and "gstr3b" in gstr.json()

            # Zero-knowledge browser-sealed Gmail SMTP dispatch (never sends passphrase)
            sent_emails = []

            class MockSMTP:
                def __init__(self, *_a, **_kw):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *_a):
                    return False

                def ehlo(self):
                    pass

                def starttls(self):
                    pass

                def login(self, *_a):
                    pass

                def send_message(self, msg):
                    sent_emails.append(msg)

            monkeypatch.setattr(smtplib, "SMTP", MockSMTP)
            bad_env = base64.b64encode(b"NOT_ALGBK_PLAINTEXT_" + b"x" * 60).decode("ascii")
            assert client.post(
                f"/api/v1/accounting/companies/{cid}/vault/gmail-smtp-backup",
                headers=hdr,
                json={"envelope_b64": bad_env, "recipient_email": "amit@kothari.in", "gmail_app_password": "app_pass_demo"},
            ).status_code == 400

            real_env = seal_algobk_envelope(b'{"books":"ok"}', "BrowserOnlyPass#1", iterations=10_000)
            ok_mail = client.post(
                f"/api/v1/accounting/companies/{cid}/vault/gmail-smtp-backup",
                headers=hdr,
                json={
                    "envelope_b64": base64.b64encode(real_env).decode("ascii"),
                    "recipient_email": "amit@kothari.in",
                    "gmail_app_password": "app_pass_demo",
                },
            )
            assert ok_mail.status_code == 200
            assert len(sent_emails) == 1
    finally:
        os.environ.clear()
        os.environ.update(previous)


def test_credit_debit_notes_gstr_export_and_pin_security(tmp_path):
    store = AccountingStore(db_path=tmp_path / "cn_dn.sqlite")
    reg = register_business_workspace(
        store,
        business_name="Vastra Prints Pvt Ltd",
        owner_name="Kiran Vora",
        email="kiran@vastraprints.in",
        pin="1357",
        gstin="24AABCV1122E1Z4",
    )
    cid = reg["active_company"]["company_id"]
    assert verify_workspace_pin(store, cid, "") is False
    assert verify_workspace_pin(store, cid, "9999") is False
    assert verify_workspace_pin(store, cid, "1357") is True

    change_workspace_pin(store, cid, "1357", "2468")
    assert verify_workspace_pin(store, cid, "2468") is True
    reset_workspace_pin_admin(store, "kiran@vastraprints.in", "8888")
    assert verify_workspace_pin(store, cid, "8888") is True

    upsert_stock_item(store, cid, name="Printed Poplin", hsn_code="5208", gst_rate="5.00", base_unit="Mtr", selling_rate="200.00", purchase_rate="150.00", opening_qty="100")

    # Purchase 20 Mtr -> stock = 120, Debit Note 5 Mtr return -> stock = 115
    post_itemized_voucher(
        store, cid, "PURCHASE", "Surat Dyeing",
        items=[{"item_name": "Printed Poplin", "hsn_code": "5208", "qty": 20, "unit": "Mtr", "rate": 150, "gst_rate": 5}],
        party_gstin="24AABCS9911Q1Z2", voucher_no="PUR/01",
    )
    post_itemized_voucher(
        store, cid, "DEBIT_NOTE", "Surat Dyeing",
        items=[{"item_name": "Printed Poplin", "hsn_code": "5208", "qty": 5, "unit": "Mtr", "rate": 150, "gst_rate": 5}],
        party_gstin="24AABCS9911Q1Z2", voucher_no="DBN/01",
    )
    # Sale 30 Mtr -> stock = 85, Credit Note 10 Mtr sales return -> stock = 95
    post_itemized_voucher(
        store, cid, "SALES", "B2B Buyer Retail",
        items=[{"item_name": "Printed Poplin", "hsn_code": "5208", "qty": 30, "unit": "Mtr", "rate": 200, "gst_rate": 5}],
        party_gstin="24AABCB2233K1Z8", voucher_no="INV/01",
    )
    cn = post_itemized_voucher(
        store, cid, "CREDIT_NOTE", "B2B Buyer Retail",
        items=[{"item_name": "Printed Poplin", "hsn_code": "5208", "qty": 10, "unit": "Mtr", "rate": 200, "gst_rate": 5}],
        party_gstin="24AABCB2233K1Z8", voucher_no="CRN/01",
    )

    cn_pdf = get_printable_invoice_payload(store, cid, cn["voucher_id"])
    assert cn_pdf["document_title"] == "CREDIT NOTE (GST RETURN)"

    items_live = list_stock_items_live(store, cid)
    assert items_live[0]["closing_qty"] == "95.00"
    assert store.get_trial_balance(cid)["is_balanced"] is True

    gstr = generate_gstr1_gstr3b_json(store, cid)
    assert len(gstr["gstr1"]["b2b"]) == 1
    assert len(gstr["gstr1"]["cdnr"]) == 1
    assert gstr["gstr3b"]["sup_details"]["osup_det"]["txval"] == "4000.00"
    assert gstr["gstr3b"]["itc_elg"]["itc_net"]["camt"] == "56.25"


def test_discount_extra_charges_roundoff_branding_and_quotation(tmp_path):
    store = AccountingStore(db_path=tmp_path / "disc_brand.sqlite")
    reg = register_business_workspace(
        store,
        business_name="Radhe Silk Mills",
        owner_name="Deepak",
        email="deepak@radhesilk.in",
        pin="4321",
        gstin="24AABCR1234F1Z2",
    )
    cid = reg["active_company"]["company_id"]

    update_business_settings(
        store,
        cid,
        upi_vpa="radhe@kotak",
        bank_details={
            "bank_name": "HDFC",
            "account_no": "5020001234",
            "ifsc": "HDFC0000123",
            "address": "Ring Road, Surat",
            "phone": "+919876543210",
            "email": "bills@radhesilk.in",
            "terms": "Subject to Surat Jurisdiction.",
            "invoice_theme": "vyapar",
            "logo_data_url": "data:image/png;base64,iVBORw0KGgo=",
            "signature_data_url": "data:image/png;base64,iVBORw0KGgo=",
        },
    )
    store.create_or_update_ledger(
        cid,
        "Gopal Saree Kendra",
        parent_group="Sundry Debtors",
        gstin="24AABCG5555K1Z1",
        phone="+919825011111",
    )
    upsert_stock_item(
        store, cid,
        name="60gm Zari Silk", hsn_code="5407", gst_rate="5.00",
        base_unit="Mtr", selling_rate="333.33", purchase_rate="250.00", opening_qty="100",
    )

    vch = post_itemized_voucher(
        store, cid, "SALES", "Gopal Saree Kendra",
        items=[{
            "item_name": "60gm Zari Silk",
            "hsn_code": "5407",
            "qty": 3,
            "unit": "Mtr",
            "rate": 333.33,
            "discount_pct": 10.0,
            "gst_rate": 5,
        }],
        party_gstin="24AABCG5555K1Z1",
        voucher_no="INV/26-27/777",
        extra_charges="42.35",
        extra_charges_label="Shipping & Packing Charges",
        auto_round_off=True,
    )
    assert vch["extra_charges"] == "42.35"
    assert vch["round_off"] == "-0.34"
    assert vch["grand_total"] == "987.00"
    assert store.get_trial_balance(cid)["is_balanced"] is True

    dto = get_printable_invoice_payload(store, cid, vch["voucher_id"])
    assert dto["totals"]["taxable_value"] == "899.99"
    assert dto["totals"]["extra_charges"] == "42.35"
    assert dto["totals"]["round_off"] == "-0.34"
    assert dto["totals"]["grand_total"] == "987.00"
    assert dto["items"][0]["discount_pct"] == "10.00"
    assert dto["seller"]["address"] == "Ring Road, Surat"
    assert dto["seller"]["invoice_theme"] == "vyapar"
    assert dto["seller"]["logo_data_url"].startswith("data:image/png")
    assert dto["buyer"]["phone"] == "+919825011111"

    # Estimate/Quotation creation & 1-click conversion without double-stock deduction
    from engine.accounting_tally_pro import convert_order_to_voucher, create_inventory_order
    q = create_inventory_order(
        store, cid,
        {
            "order_type": "QUOTATION",
            "doc_no": "QT-26-01",
            "party_name": "Gopal Saree Kendra",
            "items": [{"item_name": "60gm Zari Silk", "qty": 5, "rate": 333.33, "gst_rate": 5, "hsn_code": "5407"}],
        },
    )
    assert list_stock_items_live(store, cid)[0]["closing_qty"] == "97.00"
    conv = convert_order_to_voucher(store, cid, q["order_id"], {"target_type": "SALES", "doc_no": "INV/26-27/778"})
    assert conv["converted_to"] == "SALES"
    assert list_stock_items_live(store, cid)[0]["closing_qty"] == "92.00"

