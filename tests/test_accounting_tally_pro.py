"""End-to-end tests for Algorise BooksOS TallyPro (Tally.ERP 9 Rel 6.6 & TallyPrime 1.0–6.0 Parity)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import engine.accounting as acc_mod
import engine.accounting_routes as routes_mod
import engine.accounting_tally_pro_routes as pro_routes_mod
from engine.accounting import AccountingError, AccountingStore
from engine.accounting_commercial import list_stock_items_live, register_business_workspace, upsert_stock_item
from engine.accounting_migrator import commit_universal_migration
from engine.accounting_phase2 import generate_einvoice_irn
from engine.accounting_tally_pro import (
    TALLY_28_GROUP_META,
    alter_voucher,
    auto_match_brs_csv,
    build_eway_bill_json_and_dto,
    build_whatsapp_share_payload,
    calculate_overdue_interest,
    compute_and_run_payroll,
    compute_audit_diffs,
    convert_order_to_voucher,
    create_bom,
    create_budget,
    create_cheque_book,
    create_cost_centre,
    create_custom_group,
    create_inventory_order,
    create_staff_user,
    ensure_company_tally_defaults,
    export_report_csv,
    get_ar_ap_ageing,
    get_batch_expiry_alerts,
    get_bill_outstanding,
    get_brs_statement,
    get_budget_variance,
    get_cash_flow_statement,
    get_cost_centre_report,
    get_daybook_filtered,
    get_financial_ratios,
    get_full_balance_sheet,
    get_full_profit_and_loss,
    get_gst_tally_returns,
    get_inventory_reports,
    get_payslip_dto,
    get_tds_26q_register,
    list_company_groups,
    login_staff_user,
    post_forex_settlement,
    post_interest_voucher,
    post_manufacturing_journal,
    post_payroll_to_ledger,
    post_physical_stock,
    post_stock_journal,
    post_voucher_pro,
    post_voucher_with_tds,
    record_itns281_challan,
    record_tcs_entry,
    regularize_voucher,
    resolve_item_price,
    seed_tally_pro_sample_data,
    split_financial_year,
    update_cheque_status,
    update_company_controls,
    upsert_batch,
    upsert_currency_rate,
    upsert_employee,
    upsert_godown,
    upsert_interest_rule,
    upsert_price_level,
)
from engine.main import app


@pytest.fixture()
def isolated_store(tmp_path, monkeypatch):
    store = AccountingStore(db_path=tmp_path / "books_tally_pro_test.db")
    monkeypatch.setattr(acc_mod, "accounting_store", store)
    monkeypatch.setattr(routes_mod, "accounting_store", store)
    monkeypatch.setattr(pro_routes_mod, "accounting_store", store)
    return store


def test_28_tally_groups_and_custom_subgroup(isolated_store):
    cid = "demo_tpro_groups"
    groups = list_company_groups(isolated_store, cid)
    names = {g["name"] for g in groups}
    assert len(TALLY_28_GROUP_META) == 28
    for expected in (
        "Branch / Divisions",
        "Reserves & Surplus",
        "Bank OD A/c",
        "Secured Loans",
        "Deposits (Asset)",
        "Loans & Advances (Asset)",
        "Suspense A/c",
    ):
        assert expected in names

    custom = create_custom_group(isolated_store, cid, "Export Debtors", "Sundry Debtors", affects_gross_profit=False)
    assert custom["nature"] == "ASSET"
    assert custom["parent_group"] == "Sundry Debtors"


def test_voucher_alter_diffs_and_optional_period_lock(isolated_store):
    cid = "demo_tpro_core"
    ensure_company_tally_defaults(isolated_store, cid)
    v = post_voucher_pro(
        isolated_store, cid, "PAYMENT", "2026-11-15",
        entries=[
            {"ledger_name": "Office Rent", "dr_cr": "DR", "amount": "15000.00"},
            {"ledger_name": "HDFC Bank Current A/c", "dr_cr": "CR", "amount": "15000.00"},
        ],
        voucher_no="PAY-101", narration="Nov office rent",
    )
    altered = alter_voucher(
        isolated_store, cid, v["voucher_id"],
        {
            "voucher_no": "PAY-101A",
            "voucher_date": "2026-11-16",
            "narration": "Corrected Nov rent",
            "reason": "Typo in rent amount",
            "entries": [
                {"ledger_name": "Office Rent", "dr_cr": "DR", "amount": "16500.00"},
                {"ledger_name": "HDFC Bank Current A/c", "dr_cr": "CR", "amount": "16500.00"},
            ],
        },
        actor="ca_reviewer",
    )
    assert altered["edit_version"] == 2
    assert altered["total_amount"] == "16500.00"

    diffs = compute_audit_diffs(isolated_store, cid, entity_id=v["voucher_id"], action="ALTER_VOUCHER")
    assert len(diffs) == 1
    changed_fields = {d["field"]: d for d in diffs[0]["changed_fields"]}
    assert changed_fields["total_amount"]["before"] == "15000.00"
    assert changed_fields["total_amount"]["after"] == "16500.00"
    assert isolated_store.verify_audit_chain(cid)["valid"] is True

    # Optional & Memorandum excluded from Trial Balance until regularized
    opt = post_voucher_pro(
        isolated_store, cid, "JOURNAL", "2026-11-18",
        entries=[
            {"ledger_name": "Provisional Bonus", "dr_cr": "DR", "amount": "50000.00"},
            {"ledger_name": "Provisions", "dr_cr": "CR", "amount": "50000.00"},
        ],
        is_optional=True,
    )
    tb1 = isolated_store.get_trial_balance(cid)
    assert all(r["ledger_name"] != "Provisional Bonus" for r in tb1["ledgers"])

    regularize_voucher(isolated_store, cid, opt["voucher_id"], clearance_date="2026-11-19")
    tb2 = isolated_store.get_trial_balance(cid)
    assert any(r["ledger_name"] == "Provisional Bonus" for r in tb2["ledgers"])

    # Period lock enforcement
    update_company_controls(isolated_store, cid, {"books_locked_before": "2026-10-31"})
    with pytest.raises(AccountingError, match="Period locked"):
        post_voucher_pro(
            isolated_store, cid, "PAYMENT", "2026-10-15",
            entries=[
                {"ledger_name": "Office Rent", "dr_cr": "DR", "amount": "1000.00"},
                {"ledger_name": "HDFC Bank Current A/c", "dr_cr": "CR", "amount": "1000.00"},
            ],
        )


def test_fy_split_carries_forward_balances_with_zero_variance(isolated_store):
    cid = "demo_tpro_split"
    ensure_company_tally_defaults(isolated_store, cid)
    upsert_stock_item(isolated_store, cid, name="Denim Cloth", base_unit="Mtr", opening_qty=100, opening_value=20000, purchase_rate=200, selling_rate=320)
    post_voucher_pro(
        isolated_store, cid, "SALES", "2026-12-10",
        entries=[
            {"ledger_name": "Mehta Apparels", "dr_cr": "DR", "amount": "60000.00", "bill_ref": "INV-1"},
            {"ledger_name": "Sales GST", "dr_cr": "CR", "amount": "60000.00"},
        ],
    )
    split = split_financial_year(isolated_store, cid, "2027-04-01", "Mehta Demo FY27-28")
    assert split["new_trial_balance_parity"]["is_balanced"] is True
    assert Decimal(split["new_trial_balance_parity"]["variance"]) == Decimal("0.00")
    assert Decimal(split["net_profit_carried"]) > Decimal("0.00")
    assert split["carried_stock_items"] >= 1


def test_msme_43bh_settlement_interest_and_forex(isolated_store):
    cid = "demo_tpro_bills"
    ensure_company_tally_defaults(isolated_store, cid)
    old_dt = (date.today() - timedelta(days=50)).isoformat()
    isolated_store.create_or_update_ledger(cid, "Small Weaver Looms", parent_group="Sundry Creditors", msme_category="MICRO")
    post_voucher_pro(
        isolated_store, cid, "PURCHASE", old_dt,
        entries=[
            {"ledger_name": "Purchase GST", "dr_cr": "DR", "amount": "40000.00"},
            {"ledger_name": "Small Weaver Looms", "dr_cr": "CR", "amount": "40000.00", "bill_ref": "BILL-MSME-1"},
        ],
    )
    assert Decimal(isolated_store.get_financial_summary(cid)["msme_43bh"]["disallowed_exposure_amount"]) == Decimal("40000.00")

    # Settle in full via Agst Ref Payment -> MSME exposure clears cleanly!
    post_voucher_pro(
        isolated_store, cid, "PAYMENT", date.today().isoformat(),
        entries=[
            {"ledger_name": "Small Weaver Looms", "dr_cr": "DR", "amount": "40000.00", "bill_ref": "BILL-MSME-1", "bill_type": "Agst Ref"},
            {"ledger_name": "HDFC Bank Current A/c", "dr_cr": "CR", "amount": "40000.00"},
        ],
    )
    assert Decimal(isolated_store.get_financial_summary(cid)["msme_43bh"]["disallowed_exposure_amount"]) == Decimal("0.00")

    # Overdue interest & Debit Note posting
    post_voucher_pro(
        isolated_store, cid, "SALES", (date.today() - timedelta(days=60)).isoformat(),
        entries=[
            {"ledger_name": "Export Buyer LLC", "dr_cr": "DR", "amount": "100000.00", "bill_ref": "EXP-01"},
            {"ledger_name": "Sales GST", "dr_cr": "CR", "amount": "100000.00"},
        ],
    )
    upsert_interest_rule(isolated_store, cid, {"ledger_name": "Export Buyer LLC", "rate_pct_pa": "18.00"})
    irep = calculate_overdue_interest(isolated_store, cid, ledger_name="Export Buyer LLC")
    assert Decimal(irep["total_receivable_interest"]) > Decimal("0.00")
    dn = post_interest_voucher(isolated_store, cid, "Export Buyer LLC", irep["total_receivable_interest"], "RECEIVABLE")
    assert dn["voucher_type"] == "DEBIT_NOTE"

    # Forex settlement Gain/Loss
    upsert_currency_rate(isolated_store, cid, {"code": "USD", "symbol": "$", "std_rate": "85.50"})
    fx = post_forex_settlement(isolated_store, cid, "Export Buyer LLC", "HDFC Bank Current A/c", "EXP-01", "1000", "USD", "84.00", "85.50")
    assert Decimal(fx["realized_forex_gain_loss"]) == Decimal("1500.00")


def test_brs_csv_cheques_pdc_cost_centres_and_budgets(isolated_store):
    cid = "demo_tpro_brs"
    ensure_company_tally_defaults(isolated_store, cid)
    post_voucher_pro(
        isolated_store, cid, "RECEIPT", "2026-11-20",
        entries=[
            {"ledger_name": "HDFC Bank Current A/c", "dr_cr": "DR", "amount": "50000.00"},
            {"ledger_name": "Surat Buyer", "dr_cr": "CR", "amount": "50000.00"},
        ],
        voucher_no="REC-99", narration="NEFT-8812 Receipt",
    )
    pdc = post_voucher_pro(
        isolated_store, cid, "PAYMENT", "2026-11-21",
        entries=[
            {"ledger_name": "Surat Yarn Mill", "dr_cr": "DR", "amount": "20000.00"},
            {"ledger_name": "HDFC Bank Current A/c", "dr_cr": "CR", "amount": "20000.00"},
        ],
        is_pdc=True, pdc_date="2026-12-01",
    )
    csv_feed = "Txn Date,Narration,Ref No,Withdrawal,Deposit,Balance\n2026-11-21,NEFT-8812 Receipt,8812,0.00,50000.00,50000.00\n2026-11-22,Bank Charges,CHG-1,250.00,0.00,49750.00"
    res_csv = auto_match_brs_csv(isolated_store, cid, "HDFC Bank Current A/c", csv_feed)
    assert res_csv["matched_count"] == 1
    assert res_csv["unmatched_count"] == 1

    brs = get_brs_statement(isolated_store, cid, "HDFC Bank Current A/c")
    assert Decimal(brs["book_balance"]) == Decimal("50000.00")
    assert Decimal(brs["bank_balance"]) == Decimal("50000.00")

    regularize_voucher(isolated_store, cid, pdc["voucher_id"], clearance_date="2026-12-01")
    brs2 = get_brs_statement(isolated_store, cid, "HDFC Bank Current A/c")
    assert Decimal(brs2["book_balance"]) == Decimal("30000.00")

    # Cheques & Cost Centres & Budgets
    chq = create_cheque_book(isolated_store, cid, "HDFC Bank Current A/c", 101, 105)
    assert chq["leaves"] == 5
    issued = update_cheque_status(isolated_store, cid, "HDFC Bank Current A/c", 101, {"status": "ISSUED", "payee_name": "Surat Yarn Mill", "amount": "20000"})
    assert issued["status"] == "ISSUED"

    create_cost_centre(isolated_store, cid, "Departments", "Spinning Plant")
    post_voucher_pro(
        isolated_store, cid, "PAYMENT", "2026-11-25",
        entries=[
            {"ledger_name": "Power & Fuel", "dr_cr": "DR", "amount": "35000.00"},
            {"ledger_name": "HDFC Bank Current A/c", "dr_cr": "CR", "amount": "35000.00"},
        ],
        cost_allocations=[{"category_name": "Departments", "centre_name": "Spinning Plant", "dr_cr": "DR", "amount": "35000.00"}],
    )
    cc_rep = get_cost_centre_report(isolated_store, cid)
    assert any(c["centre_name"] == "Spinning Plant" and Decimal(c["expense"]) == Decimal("35000.00") for c in cc_rep["centres"])
    bdg = create_budget(isolated_store, cid, "FY26 Spinning Power", "2026-04-01", "2027-03-31", [{"target_type": "COST_CENTRE", "target_name": "Spinning Plant", "amount": "30000.00"}])
    v_rep = get_budget_variance(isolated_store, cid, bdg["budget_id"])
    assert v_rep["lines"][0]["status"] == "OVER_BUDGET"


def test_inventory_mfg_orders_without_double_stock_counting(isolated_store):
    cid = "demo_tpro_inv"
    ensure_company_tally_defaults(isolated_store, cid)
    upsert_godown(isolated_store, cid, "Factory Store")
    upsert_stock_item(isolated_store, cid, name="Cotton Thread", base_unit="Kg", opening_qty=100, opening_value=20000, purchase_rate=200, selling_rate=250, godown="Main Location")
    upsert_stock_item(isolated_store, cid, name="Dyed Saree", base_unit="Nos", opening_qty=0, opening_value=0, purchase_rate=500, selling_rate=1200, godown="Factory Store")
    upsert_batch(isolated_store, cid, {"item_name": "Cotton Thread", "godown": "Main Location", "batch_no": "B-EXP", "expiry_date": (date.today() - timedelta(days=5)).isoformat(), "opening_qty": 10})
    assert any(b["expiry_status"] == "EXPIRED" for b in get_batch_expiry_alerts(isolated_store, cid)["batches"])

    upsert_price_level(isolated_store, cid, {"level_name": "Wholesale", "item_name": "Dyed Saree", "from_qty": 10, "rate": "950.00", "discount_pct": "5.00"})
    assert resolve_item_price(isolated_store, cid, "Wholesale", "Dyed Saree", 15)["rate"] == "950.00"

    post_stock_journal(isolated_store, cid, "2026-11-10", [{"item_name": "Cotton Thread", "godown": "Main Location", "qty": 20, "rate": 200}], [{"item_name": "Cotton Thread", "godown": "Factory Store", "qty": 20, "rate": 200}])
    bom = create_bom(isolated_store, cid, {"bom_name": "Saree Recipe", "finished_item_name": "Dyed Saree", "finished_qty": 1, "components": [{"component_item": "Cotton Thread", "qty_per_unit": 2, "godown": "Factory Store"}]})
    mfg = post_manufacturing_journal(isolated_store, cid, bom["bom_id"], "2026-11-12", qty_produced=5, target_godown="Factory Store", additional_costs=[{"ledger_name": "Dyeing Wages", "amount": 500}])
    # 5 sarees * (2kg * 200) = 2000 raw + 500 wages = 2500 / 5 = 500 per saree
    assert Decimal(mfg["effective_unit_cost"]) == Decimal("500.00")

    # SO -> DELIVERY_NOTE (moves OUT 2 qty) -> SALES Invoice (must NOT move OUT another 2 qty!)
    so = create_inventory_order(isolated_store, cid, {"order_type": "SALES_ORDER", "party_name": "Kala Silk", "items": [{"item_name": "Dyed Saree", "qty": 2, "rate": 1200, "gst_rate": 5}]})
    dn = convert_order_to_voucher(isolated_store, cid, so["order_id"], {"target_type": "DELIVERY_NOTE"})
    conv = convert_order_to_voucher(isolated_store, cid, dn["order"]["order_id"], {"target_type": "SALES"})
    assert conv["stock_already_moved_via_note"] is True

    rep = get_inventory_reports(isolated_store, cid, "summary", item_name="Dyed Saree")
    assert Decimal(rep["items"][0]["closing_qty"]) == Decimal("3.00")  # 5 manufactured - 2 delivered = 3

    phy = post_physical_stock(isolated_store, cid, "2026-11-30", "Factory Store", [{"item_name": "Dyed Saree", "physical_qty": 4}])
    assert Decimal(phy["deltas"][0]["variance_qty"]) == Decimal("1.00")


def test_statutory_tds_tcs_gst_rcm_setoff_ewb_and_payroll(isolated_store):
    cid = "demo_tpro_stat"
    ensure_company_tally_defaults(isolated_store, cid)
    t_res = post_voucher_with_tds(isolated_store, cid, {"party_ledger": "Tech Consulting LLP", "expense_ledger": "IT Consultancy", "gross_amount": "100000", "section_code": "194J_TECH", "is_pan_available": True, "voucher_date": "2026-11-05"})
    assert Decimal(t_res["tds_amount"]) == Decimal("2000.00")  # 2% Technical Services
    reg = get_tds_26q_register(isolated_store, cid, quarter="Q3")
    assert Decimal(reg["balance_payable"]) == Decimal("2000.00")
    ch = record_itns281_challan(isolated_store, cid, {"bsr_code": "0510308", "challan_serial_no": "00112", "section_code": "194J_TECH", "quarter": "Q3", "tds_ids": [t_res["tds_id"]]})
    assert ch["entries_settled"] == 1
    assert Decimal(get_tds_26q_register(isolated_store, cid, quarter="Q3")["balance_payable"]) == Decimal("0.00")

    tcs = record_tcs_entry(isolated_store, cid, {"buyer_ledger": "Scrap Dealer Co", "receipt_amount": "1000000", "collection_date": "2026-11-10"})
    assert Decimal(tcs["tcs_amount"]) == Decimal("1000.00")

    # GST RCM + Rule 88A + E-Way Vehicle Persistence
    post_voucher_pro(
        isolated_store, cid, "PURCHASE", "2026-11-15",
        entries=[
            {"ledger_name": "GTA Freight", "dr_cr": "DR", "amount": "10000.00"},
            {"ledger_name": "IGST Input", "dr_cr": "DR", "amount": "1800.00"},
            {"ledger_name": "ABC Logistics", "dr_cr": "CR", "amount": "11800.00"},
        ],
        is_rcm=True,
    )
    post_voucher_pro(
        isolated_store, cid, "SALES", "2026-11-16",
        entries=[
            {"ledger_name": "Domestic Client", "dr_cr": "DR", "amount": "10900.00"},
            {"ledger_name": "Sales GST", "dr_cr": "CR", "amount": "10000.00"},
            {"ledger_name": "CGST Output", "dr_cr": "CR", "amount": "450.00"},
            {"ledger_name": "SGST Output", "dr_cr": "CR", "amount": "450.00"},
        ],
    )
    gst_ret = get_gst_tally_returns(isolated_store, cid)
    assert Decimal(gst_ret["gst_setoff_matrix"]["cash_payable"]["total"]) == Decimal("0.00")  # IGST 1800 knocks off 450 CGST + 450 SGST!
    assert Decimal(gst_ret["rcm_summary"]["cash_liability_3_1_d"]) > Decimal("0.00")

    einv = generate_einvoice_irn(
        isolated_store, cid, "24AABCA1234F1Z5", "24AABCM7721Q1Z9", "INV-EWB-99", "2026-11-20",
        [{"hsn_code": "5407", "taxable_value": 100000, "gst_rate_pct": 5}],
        generate_eway_bill=True, distance_km=120, vehicle_no="GJ05BX9988",
    )
    assert einv["vehicle_no"] == "GJ05BX9988"
    ewb_dto = build_eway_bill_json_and_dto(isolated_store, cid, einv["irn"])
    assert ewb_dto["nic_eway_bill_json"]["vehicleNo"] == "GJ05BX9988"

    # Native Payroll EPF + ESI + PT + Voucher Posting
    upsert_employee(isolated_store, cid, {"emp_code": "E1", "full_name": "Asha Worker", "basic_pay": "12000", "hra": "2000", "conveyance": "1000", "pf_applicable": True, "esi_applicable": True})
    run = compute_and_run_payroll(isolated_store, cid, "2026-11")
    assert Decimal(run["epf_ee_total"]) == Decimal("1440.00")  # 12% of 12,000
    assert Decimal(run["esi_ee_total"]) == Decimal("112.50")  # 0.75% of 15,000
    assert Decimal(run["pt_total"]) == Decimal("200.00")
    pv = post_payroll_to_ledger(isolated_store, cid, run["run_id"])
    assert pv["voucher_id"].startswith("VCH-")
    assert get_payslip_dto(isolated_store, cid, run["run_id"], "E1")["payslip"]["emp_code"] == "E1"


def test_http_routes_rbac_security_reports_csv_and_seed(isolated_store):
    cid = "demo_tpro_http"
    client = TestClient(app)

    # Seed sample via HTTP
    r_seed = client.post(f"/api/v1/accounting/companies/{cid}/seed-tally-pro-sample")
    assert r_seed.status_code == 200
    assert r_seed.json()["seeded"] is True

    # Financial Reports & CSV BOM
    for rep in ("pnl", "bs", "cashflow", "fundsflow", "ratios", "ageing"):
        r = client.get(f"/api/v1/accounting/companies/{cid}/reports/financials?report={rep}")
        assert r.status_code == 200
    assert Decimal(get_full_balance_sheet(isolated_store, cid)["difference"]) == Decimal("0.00")
    assert "ratio" in str(get_financial_ratios(isolated_store, cid))
    assert "receivable_buckets" in get_ar_ap_ageing(isolated_store, cid)
    assert "operating" in get_cash_flow_statement(isolated_store, cid)
    assert get_daybook_filtered(isolated_store, cid, voucher_type="MANUFACTURING_JOURNAL")["count"] >= 1

    r_csv = client.get(f"/api/v1/accounting/companies/{cid}/reports/export-csv?report=daybook")
    assert r_csv.status_code == 200
    assert r_csv.text.startswith("\ufeff")
    assert "STOCK_JOURNAL" in export_report_csv(isolated_store, cid, "daybook") or "MANUFACTURING_JOURNAL" in r_csv.text

    # WhatsApp Share
    r_wa = client.post(f"/api/v1/accounting/companies/{cid}/whatsapp-share", json={"doc_type": "RECEIPT", "doc_id": "REC-BRS-01", "phone": "9876543210"})
    assert r_wa.status_code == 200
    assert "https://wa.me/919876543210?text=" in r_wa.json()["wa_me_url"]
    assert build_whatsapp_share_payload(isolated_store, cid, "PAYSLIP", "EMP001")["doc_type"] == "PAYSLIP"

    # RBAC Enforcement (DATA_ENTRY vs CA_AUDITOR vs OWNER)
    r_u1 = client.post(f"/api/v1/accounting/companies/{cid}/users", json={"username": "Op1", "email": "op1@firm.in", "role": "DATA_ENTRY", "pin": "1234"})
    assert r_u1.status_code == 200
    r_u2 = client.post(f"/api/v1/accounting/companies/{cid}/users", json={"username": "Aud1", "email": "aud1@firm.in", "role": "CA_AUDITOR", "pin": "5678"})
    assert r_u2.status_code == 200

    tok_de = client.post(f"/api/v1/accounting/companies/{cid}/staff-login", json={"email": "op1@firm.in", "pin": "1234"}).json()["staff_token"]
    tok_ca = login_staff_user(isolated_store, cid, "aud1@firm.in", "5678")["staff_token"]

    # CA_AUDITOR blocked (403) from creating controls/users/vouchers
    assert client.put(f"/api/v1/accounting/companies/{cid}/controls", headers={"X-Books-Staff-Token": tok_ca}, json={"books_locked_before": "2026-04-01"}).status_code == 403
    assert client.post(f"/api/v1/accounting/companies/{cid}/vouchers/pro", headers={"X-Books-Staff-Token": tok_ca}, json={"voucher_type": "JOURNAL", "entries": [{"ledger_name": "Cash", "dr_cr": "DR", "amount": 10}, {"ledger_name": "Sales GST", "dr_cr": "CR", "amount": 10}]}).status_code == 403
    # CA_AUDITOR allowed (200) to read reports
    assert client.get(f"/api/v1/accounting/companies/{cid}/reports/financials?report=bs", headers={"X-Books-Staff-Token": tok_ca}).status_code == 200
    # DATA_ENTRY allowed to post voucher (200), blocked from Period Lock (403)
    assert client.post(f"/api/v1/accounting/companies/{cid}/vouchers/pro", headers={"X-Books-Staff-Token": tok_de}, json={"voucher_type": "JOURNAL", "entries": [{"ledger_name": "Cash", "dr_cr": "DR", "amount": 100}, {"ledger_name": "Sales GST", "dr_cr": "CR", "amount": 100}]}).status_code == 200
    assert client.put(f"/api/v1/accounting/companies/{cid}/controls", headers={"X-Books-Staff-Token": tok_de}, json={"books_locked_before": "2026-04-01"}).status_code == 403


def test_tally_sample_pack_import_and_brs_match(isolated_store):
    cid = "demo_tpro_sample_pack"
    root = Path(__file__).resolve().parent.parent / "algorise-accounting" / "samples"
    masters_bytes = (root / "tally_sample_masters.xml").read_bytes()
    daybook_bytes = (root / "tally_sample_daybook.xml").read_bytes()
    bank_csv = (root / "bank_statement_sample.csv").read_text(encoding="utf-8")

    res_m = commit_universal_migration(isolated_store, cid, filename="tally_sample_masters.xml", raw_bytes=masters_bytes)
    assert res_m["detected_source"] == "TALLY_XML"
    assert res_m["imported_ledgers"] == 16
    assert res_m["imported_stock_items"] == 3
    assert res_m["trial_balance_parity"]["is_balanced"] is True
    assert Decimal(res_m["trial_balance_parity"]["variance"]) == Decimal("0.00")
    assert len(list_stock_items_live(isolated_store, cid)) == 3

    res_d = commit_universal_migration(isolated_store, cid, filename="tally_sample_daybook.xml", raw_bytes=daybook_bytes)
    assert res_d["imported_vouchers"] == 7
    assert res_d["skipped_vouchers"] == []
    assert res_d["trial_balance_parity"]["is_balanced"] is True
    assert Decimal(res_d["trial_balance_parity"]["variance"]) == Decimal("0.00")

    # Verify UTF-16 Tally desktop BOM decoding too
    utf16_masters = masters_bytes.decode("utf-8").replace('version="1.0"', 'version="1.0" encoding="UTF-16"').encode("utf-16")
    cid16 = "demo_tpro_utf16"
    res_16 = commit_universal_migration(isolated_store, cid16, filename="Masters_UTF16.xml", raw_bytes=utf16_masters)
    assert res_16["imported_ledgers"] == 16
    assert res_16["trial_balance_parity"]["is_balanced"] is True

    brs_csv_res = auto_match_brs_csv(isolated_store, cid, "HDFC Bank Current A/c", bank_csv)
    assert brs_csv_res["matched_count"] == 3
    assert brs_csv_res["unmatched_count"] == 1


def test_registered_tenant_fy_split_copies_books_account_without_sql_error(isolated_store):
    reg = register_business_workspace(
        isolated_store,
        business_name="Registered Surat Silk House",
        owner_name="Mahesh Bhai",
        email="mahesh_split@suratyarn.in",
        pin="4321",
        gstin="24AABCS7721Q1Z2",
    )
    cid = reg["active_company"]["company_id"]
    ensure_company_tally_defaults(isolated_store, cid)
    upsert_stock_item(isolated_store, cid, name="Pure Silk Saree", base_unit="Pcs", opening_qty=20, opening_value=40000, purchase_rate=2000, selling_rate=3200)
    post_voucher_pro(
        isolated_store, cid, "SALES", "2026-12-15",
        entries=[
            {"ledger_name": "Retail Buyer", "dr_cr": "DR", "amount": "32000.00", "bill_ref": "INV-REG-1"},
            {"ledger_name": "Sales GST", "dr_cr": "CR", "amount": "32000.00"},
        ],
    )
    split = split_financial_year(isolated_store, cid, "2027-04-01", "Registered Surat Silk House FY27-28")
    assert split["new_trial_balance_parity"]["is_balanced"] is True
    assert Decimal(split["new_trial_balance_parity"]["variance"]) == Decimal("0.00")
    assert Decimal(split["net_profit_carried"]) > Decimal("0.00")
    with isolated_store._connect() as conn:
        new_acct = conn.execute("SELECT business_name, email, gstin, fy_start FROM books_accounts WHERE company_id = ?", (split["new_company_id"],)).fetchone()
    assert new_acct is not None
    assert new_acct["business_name"] == "Registered Surat Silk House FY27-28"
    assert new_acct["email"] == "mahesh_split@suratyarn.in"
    assert new_acct["fy_start"] == "2027-04-01"
