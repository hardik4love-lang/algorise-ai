"""
FastAPI Sub-Router for Algorise BooksOS TallyPro (Tally.ERP 9 & TallyPrime 1.0–6.0 Parity).
Included into `engine/accounting_routes.py` under `/api/v1/accounting`.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field

from engine.accounting import AccountingError, accounting_store
from engine.accounting_commercial import get_company_entitlement, verify_tenant_session_key
from engine.accounting_tally_pro import (
    TDS_SECTIONS_PRO,
    alter_voucher,
    authorize_staff_action,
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
    create_voucher_from_bank_feed,
    export_report_csv,
    get_ar_ap_ageing,
    get_batch_expiry_alerts,
    get_bill_outstanding,
    get_brs_statement,
    get_budget_variance,
    get_cash_flow_statement,
    get_cheque_print_dto,
    get_company_controls,
    get_cost_centre_report,
    get_daybook_filtered,
    get_financial_ratios,
    get_forex_restatement,
    get_full_balance_sheet,
    get_full_profit_and_loss,
    get_funds_flow_statement,
    get_gst_tally_returns,
    get_inventory_reports,
    get_payroll_runs,
    get_payslip_dto,
    get_tcs_register,
    get_tds_26q_register,
    list_boms,
    list_budgets,
    list_cheque_register,
    list_company_groups,
    list_currencies,
    list_employees,
    list_godowns,
    list_inventory_orders,
    list_price_levels,
    list_staff_users,
    login_staff_user,
    mark_brs_dates,
    post_forex_settlement,
    post_interest_voucher,
    post_manufacturing_journal,
    post_payroll_to_ledger,
    post_physical_stock,
    post_stock_journal,
    post_voucher_pro,
    post_voucher_with_tds,
    record_attendance,
    record_itns281_challan,
    record_tcs_entry,
    regularize_voucher,
    resolve_item_price,
    resolve_staff_role,
    seed_tally_pro_sample_data,
    split_financial_year,
    update_cheque_status,
    update_company_controls,
    update_staff_user,
    upsert_batch,
    upsert_currency_rate,
    upsert_godown,
    upsert_interest_rule,
    upsert_price_level,
    upsert_employee,
)
from engine.security import verify_api_key

tally_pro_router = APIRouter(tags=["Algorise BooksOS TallyPro"])
_CID_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")


async def _authorize_rbac(
    company_id: str,
    action: str,
    x_algorise_key: Optional[str],
    x_staff_token: Optional[str],
) -> Dict[str, str]:
    if not _CID_RE.match(company_id or ""):
        raise HTTPException(status_code=400, detail="Invalid company_id format")

    role = "OWNER"
    actor = "owner"
    is_demo = company_id.startswith("demo_")

    if x_staff_token:
        staff = resolve_staff_role(accounting_store, company_id, x_staff_token)
        if not staff:
            raise HTTPException(status_code=401, detail="Invalid or expired X-Books-Staff-Token")
        role = staff["role"]
        actor = f"{staff['username']} ({role})"
    elif not is_demo:
        if not x_algorise_key:
            raise HTTPException(status_code=401, detail="Missing X-Algorise-Key header")
        if not verify_tenant_session_key(accounting_store, company_id, x_algorise_key):
            ok, info = await verify_api_key(x_algorise_key)
            if not ok:
                raise HTTPException(status_code=401, detail="Invalid or inactive X-Algorise-Key")
            from engine.config import get_settings
            meta = get_settings().api_keys.get(x_algorise_key)
            is_viewer = (
                (isinstance(meta, dict) and meta.get("role") == "viewer")
                or (isinstance(info, dict) and info.get("role") == "viewer")
                or ("viewer" in str(getattr(info, "tier", "")).lower())
            )
            if is_viewer and action != "report_read":
                raise HTTPException(status_code=403, detail="Read-only API key cannot perform write actions")

    allowed, reason = authorize_staff_action(role, action)
    if not allowed:
        raise HTTPException(status_code=403, detail=reason)
    return {"company_id": company_id, "role": role, "actor": actor}


def _check_entitlement(company_id: str, feature: str) -> None:
    ok, msg = get_company_entitlement(accounting_store, company_id, feature)
    if not ok:
        raise HTTPException(status_code=402, detail=msg)


class CustomGroupRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    parent_group: str = Field(..., min_length=1, max_length=100)
    affects_gross_profit: bool = False


class CompanyControlsUpdateRequest(BaseModel):
    books_locked_before: Optional[str] = None
    fy_start: Optional[str] = None
    fy_end: Optional[str] = None
    gst_reg_type: Optional[str] = None
    composition_rate_pct: Optional[str] = None
    tds_enabled: Optional[bool] = None
    tan_number: Optional[str] = None
    deductor_type: Optional[str] = None
    tcs_enabled: Optional[bool] = None
    enable_godowns: Optional[bool] = None
    enable_batches: Optional[bool] = None
    enable_cost_centres: Optional[bool] = None
    enable_multi_currency: Optional[bool] = None
    enable_payroll: Optional[bool] = None


class VoucherProRequest(BaseModel):
    voucher_type: str = Field(..., max_length=32)
    voucher_date: Optional[str] = None
    voucher_no: Optional[str] = Field(default=None, max_length=40)
    narration: str = Field("", max_length=500)
    is_pdc: bool = False
    pdc_date: str = ""
    is_optional: bool = False
    is_memorandum: bool = False
    is_reversing: bool = False
    effective_upto_date: str = ""
    currency_code: str = "INR"
    exchange_rate: Any = "1.000000"
    is_rcm: bool = False
    party_gstin: str = ""
    has_written_agreement: bool = False
    agreed_credit_days: int = 15
    entries: List[Dict[str, Any]]
    cost_allocations: Optional[List[Dict[str, Any]]] = None
    reason: str = ""


class RegularizeVoucherRequest(BaseModel):
    clearance_date: Optional[str] = None


class SplitFYRequest(BaseModel):
    split_date: str
    new_company_name: str = Field(..., min_length=2, max_length=120)
    new_fy_start: Optional[str] = None
    new_fy_end: Optional[str] = None


class InterestRuleRequest(BaseModel):
    ledger_name: str
    rate_pct_pa: Any = "18.00"
    interest_style: str = "365_DAY"
    balance_type: str = "DEBIT_ONLY"
    applicability: str = "PAST_DUE_DATE"
    grace_days: int = 0
    compound_freq: str = "NONE"


class InterestPostRequest(BaseModel):
    ledger_name: str
    amount: Any
    side: str = "RECEIVABLE"
    voucher_date: Optional[str] = None


class CurrencyRateRequest(BaseModel):
    code: str = Field(..., min_length=3, max_length=6)
    symbol: str = Field("$", max_length=8)
    formal_name: str = ""
    rate_date: Optional[str] = None
    std_rate: Any = "84.50"
    buying_rate: Optional[Any] = None
    selling_rate: Optional[Any] = None


class ForexSettleRequest(BaseModel):
    party_ledger: str
    bank_ledger: str = "HDFC Bank Current A/c"
    bill_ref: str
    fcy_amount: Any
    currency_code: str = "USD"
    invoice_rate: Any
    settlement_rate: Any
    voucher_date: Optional[str] = None
    direction: str = "RECEIPT"


class CostCentreRequest(BaseModel):
    category_name: str = "Primary Cost Category"
    name: str = Field(..., min_length=1, max_length=100)
    parent_centre: str = ""


class BudgetRequest(BaseModel):
    name: str
    period_from: str
    period_to: str
    lines: List[Dict[str, Any]]


class BRSUpdateRequest(BaseModel):
    bank_ledger: str = "HDFC Bank Current A/c"
    updates: List[Dict[str, Any]]


class BRSCsvRequest(BaseModel):
    bank_ledger: str = "HDFC Bank Current A/c"
    csv_text: str


class FeedCreateVoucherRequest(BaseModel):
    contra_ledger: str
    actor: str = "accountant"


class ChequeBookRequest(BaseModel):
    bank_ledger: str = "HDFC Bank Current A/c"
    cheque_from: int = Field(..., ge=1)
    cheque_to: int = Field(..., ge=1)
    book_name: str = ""


class ChequeStatusRequest(BaseModel):
    bank_ledger: str = "HDFC Bank Current A/c"
    status: str
    payee_name: str = ""
    cheque_date: str = ""
    amount: Optional[Any] = None
    voucher_id: str = ""


class GodownRequest(BaseModel):
    name: str
    parent_godown: str = ""
    address: str = ""


class StockJournalRequest(BaseModel):
    voucher_date: str
    voucher_no: Optional[str] = None
    narration: str = ""
    source_lines: List[Dict[str, Any]]
    dest_lines: List[Dict[str, Any]]


class BatchRequest(BaseModel):
    item_name: str
    godown: str = "Main Location"
    batch_no: str
    mfg_date: str = ""
    expiry_date: str = ""
    opening_qty: Any = "0"
    cost_rate: Any = "0"
    mrp: Any = "0"


class PriceLevelRequest(BaseModel):
    level_name: str = "Wholesale"
    item_name: str
    from_qty: Any = "0"
    to_qty: Any = "9999999"
    rate: Any
    discount_pct: Any = "0"
    effective_from: str = "2026-04-01"


class BOMRequest(BaseModel):
    bom_name: str
    finished_item_name: str
    finished_qty: Any = "1"
    finished_unit: str = "Nos"
    default_godown: str = "Main Location"
    components: List[Dict[str, Any]]


class ManufactureRequest(BaseModel):
    bom_id: str
    voucher_date: str
    qty_produced: Any
    target_godown: str = "Main Location"
    batch_no: str = ""
    mfg_date: str = ""
    expiry_date: str = ""
    additional_costs: Optional[List[Dict[str, Any]]] = None
    scrap_lines: Optional[List[Dict[str, Any]]] = None


class PhysicalStockRequest(BaseModel):
    voucher_date: str
    godown: str = "Main Location"
    counts: List[Dict[str, Any]]


class InventoryOrderRequest(BaseModel):
    order_type: str = "SALES_ORDER"
    doc_no: Optional[str] = None
    doc_date: Optional[str] = None
    due_date: str = ""
    party_name: str
    party_gstin: str = ""
    linked_order_id: str = ""
    narration: str = ""
    items: List[Dict[str, Any]]


class ConvertOrderRequest(BaseModel):
    target_type: str
    doc_no: Optional[str] = None
    doc_date: Optional[str] = None


class TDSPostRequest(BaseModel):
    voucher_date: Optional[str] = None
    party_ledger: str
    party_pan: str = ""
    expense_ledger: str = "Professional & Technical Fees"
    gross_amount: Any
    section_code: str = "194C_2"
    is_pan_available: bool = True
    voucher_no: Optional[str] = None
    narration: str = ""


class TDSChallanRequest(BaseModel):
    bsr_code: str
    challan_date: Optional[str] = None
    challan_serial_no: str
    section_code: str = "194C_2"
    quarter: str = "Q3"
    bank_ledger: str = "HDFC Bank Current A/c"
    tds_ids: List[str] = Field(default_factory=list)
    interest_amount: Any = "0"
    late_fee: Any = "0"


class TCSRecordRequest(BaseModel):
    buyer_ledger: str
    buyer_pan: str = ""
    receipt_amount: Any
    tcs_rate_pct: Optional[Any] = None
    is_pan_available: bool = True
    collection_date: Optional[str] = None


class EmployeeRequest(BaseModel):
    emp_code: str
    full_name: str
    department: str = "Operations"
    designation: str = "Executive"
    doj: str = ""
    pan: str = ""
    uan: str = ""
    esic_no: str = ""
    bank_account: str = ""
    ifsc: str = ""
    basic_pay: Any
    hra: Any = "0"
    conveyance: Any = "0"
    special_allowance: Any = "0"
    pf_applicable: bool = True
    esi_applicable: bool = True
    pt_state: str = "GJ"
    tds_monthly: Any = "0"


class AttendanceRequest(BaseModel):
    month_yyyy_mm: str
    records: List[Dict[str, Any]]


class PayrollRunRequest(BaseModel):
    month_yyyy_mm: str


class PayrollPostRequest(BaseModel):
    pay_via_bank_ledger: Optional[str] = None


class StaffUserRequest(BaseModel):
    username: str
    email: str
    role: str = "ACCOUNTANT"
    pin: str = Field(..., min_length=4, max_length=16)


class StaffLoginRequest(BaseModel):
    email: str
    pin: str


class StaffUserUpdateRequest(BaseModel):
    role: str
    is_active: bool = True


class WhatsAppShareRequest(BaseModel):
    doc_type: str = "INVOICE"
    doc_id: str
    phone: str = ""
    language: str = "en"


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@tally_pro_router.get("/companies/{company_id}/groups")
async def api_list_groups(
    company_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return {"company_id": auth["company_id"], "groups": list_company_groups(accounting_store, auth["company_id"])}


@tally_pro_router.post("/companies/{company_id}/groups")
async def api_create_group(
    company_id: str,
    req: CustomGroupRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "master_write", x_algorise_key, x_books_staff_token)
    try:
        return create_custom_group(accounting_store, auth["company_id"], req.name, req.parent_group, req.affects_gross_profit, actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/controls")
async def api_get_controls(
    company_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return get_company_controls(accounting_store, auth["company_id"])


@tally_pro_router.put("/companies/{company_id}/controls")
async def api_update_controls(
    company_id: str,
    req: CompanyControlsUpdateRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "controls_write", x_algorise_key, x_books_staff_token)
    try:
        updates = {k: v for k, v in req.model_dump().items() if v is not None}
        return update_company_controls(accounting_store, auth["company_id"], updates, actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.post("/companies/{company_id}/vouchers/pro")
async def api_post_voucher_pro(
    company_id: str,
    req: VoucherProRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "voucher_create", x_algorise_key, x_books_staff_token)
    _check_entitlement(auth["company_id"], "voucher")
    try:
        return post_voucher_pro(
            accounting_store,
            company_id=auth["company_id"],
            voucher_type=req.voucher_type,
            voucher_date=req.voucher_date,
            entries=req.entries,
            voucher_no=req.voucher_no,
            narration=req.narration,
            is_pdc=req.is_pdc,
            pdc_date=req.pdc_date,
            is_optional=req.is_optional,
            is_memorandum=req.is_memorandum,
            is_reversing=req.is_reversing,
            effective_upto_date=req.effective_upto_date,
            currency_code=req.currency_code,
            exchange_rate=req.exchange_rate,
            is_rcm=req.is_rcm,
            party_gstin=req.party_gstin,
            has_written_agreement=req.has_written_agreement,
            agreed_credit_days=req.agreed_credit_days,
            cost_allocations=req.cost_allocations,
            actor=auth["actor"],
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.put("/companies/{company_id}/vouchers/{voucher_id}")
async def api_alter_voucher(
    company_id: str,
    voucher_id: str,
    req: VoucherProRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "voucher_alter", x_algorise_key, x_books_staff_token)
    try:
        return alter_voucher(accounting_store, auth["company_id"], voucher_id, req.model_dump(), actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.post("/companies/{company_id}/vouchers/{voucher_id}/regularize")
async def api_regularize_voucher(
    company_id: str,
    voucher_id: str,
    req: RegularizeVoucherRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "regularize", x_algorise_key, x_books_staff_token)
    try:
        return regularize_voucher(accounting_store, auth["company_id"], voucher_id, clearance_date=req.clearance_date, actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/audit-trail/diffs")
async def api_audit_diffs(
    company_id: str,
    entity_id: Optional[str] = None,
    action: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return {"company_id": auth["company_id"], "diffs": compute_audit_diffs(accounting_store, auth["company_id"], entity_id=entity_id, action=action, limit=limit)}


@tally_pro_router.get("/companies/{company_id}/daybook")
async def api_daybook(
    company_id: str,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    voucher_type: Optional[str] = None,
    status: Optional[str] = None,
    search: Optional[str] = None,
    include_optional: bool = True,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return get_daybook_filtered(accounting_store, auth["company_id"], date_from, date_to, voucher_type, status, search, include_optional)


@tally_pro_router.post("/companies/{company_id}/split-fy")
async def api_split_fy(
    company_id: str,
    req: SplitFYRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "split_fy", x_algorise_key, x_books_staff_token)
    try:
        return split_financial_year(accounting_store, auth["company_id"], req.split_date, req.new_company_name, req.new_fy_start, req.new_fy_end, actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/bills/outstanding")
async def api_bills_outstanding(
    company_id: str,
    ledger_name: Optional[str] = None,
    side: str = "ALL",
    as_of: Optional[str] = None,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return get_bill_outstanding(accounting_store, auth["company_id"], ledger_name, side, as_of)


@tally_pro_router.put("/companies/{company_id}/interest-rules")
async def api_upsert_interest(
    company_id: str,
    req: InterestRuleRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "master_write", x_algorise_key, x_books_staff_token)
    try:
        return upsert_interest_rule(accounting_store, auth["company_id"], req.model_dump())
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/interest-report")
async def api_interest_report(
    company_id: str,
    as_of: Optional[str] = None,
    ledger_name: Optional[str] = None,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return calculate_overdue_interest(accounting_store, auth["company_id"], as_of, ledger_name)


@tally_pro_router.post("/companies/{company_id}/interest-post")
async def api_interest_post(
    company_id: str,
    req: InterestPostRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "voucher_create", x_algorise_key, x_books_staff_token)
    try:
        return post_interest_voucher(accounting_store, auth["company_id"], req.ledger_name, req.amount, req.side, req.voucher_date, actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/currencies")
async def api_list_currencies(
    company_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return {"company_id": auth["company_id"], "currencies": list_currencies(accounting_store, auth["company_id"])}


@tally_pro_router.post("/companies/{company_id}/currencies/rates")
async def api_upsert_currency_rate(
    company_id: str,
    req: CurrencyRateRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "master_write", x_algorise_key, x_books_staff_token)
    try:
        return upsert_currency_rate(accounting_store, auth["company_id"], req.model_dump())
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.post("/companies/{company_id}/forex-settle")
async def api_forex_settle(
    company_id: str,
    req: ForexSettleRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "voucher_create", x_algorise_key, x_books_staff_token)
    try:
        return post_forex_settlement(
            accounting_store, auth["company_id"], req.party_ledger, req.bank_ledger, req.bill_ref,
            req.fcy_amount, req.currency_code, req.invoice_rate, req.settlement_rate, req.voucher_date, req.direction, actor=auth["actor"],
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/forex-gain-loss")
async def api_forex_summary(
    company_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return get_forex_restatement(accounting_store, auth["company_id"])


@tally_pro_router.get("/companies/{company_id}/cost-centres")
async def api_list_cost_centres(
    company_id: str,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return get_cost_centre_report(accounting_store, auth["company_id"], date_from, date_to)


@tally_pro_router.post("/companies/{company_id}/cost-centres")
async def api_create_cost_centre(
    company_id: str,
    req: CostCentreRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "master_write", x_algorise_key, x_books_staff_token)
    try:
        return create_cost_centre(accounting_store, auth["company_id"], req.category_name, req.name, req.parent_centre)
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/budgets")
async def api_list_budgets(
    company_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return {"company_id": auth["company_id"], "budgets": list_budgets(accounting_store, auth["company_id"])}


@tally_pro_router.post("/companies/{company_id}/budgets")
async def api_create_budget(
    company_id: str,
    req: BudgetRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "master_write", x_algorise_key, x_books_staff_token)
    try:
        return create_budget(accounting_store, auth["company_id"], req.name, req.period_from, req.period_to, req.lines)
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/budgets/{budget_id}/variance")
async def api_budget_variance(
    company_id: str,
    budget_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    try:
        return get_budget_variance(accounting_store, auth["company_id"], budget_id)
    except AccountingError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/banking/brs")
async def api_get_brs(
    company_id: str,
    bank_ledger: str = "HDFC Bank Current A/c",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return get_brs_statement(accounting_store, auth["company_id"], bank_ledger, date_from, date_to)


@tally_pro_router.post("/companies/{company_id}/banking/brs/reconcile")
async def api_mark_brs(
    company_id: str,
    req: BRSUpdateRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "brs_reconcile", x_algorise_key, x_books_staff_token)
    try:
        return mark_brs_dates(accounting_store, auth["company_id"], req.bank_ledger, req.updates, actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.post("/companies/{company_id}/banking/brs/upload-csv")
async def api_brs_csv(
    company_id: str,
    req: BRSCsvRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "brs_reconcile", x_algorise_key, x_books_staff_token)
    try:
        return auto_match_brs_csv(accounting_store, auth["company_id"], req.bank_ledger, req.csv_text, actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.post("/companies/{company_id}/banking/brs/feed/{feed_id}/create-voucher")
async def api_brs_feed_voucher(
    company_id: str,
    feed_id: int,
    req: FeedCreateVoucherRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "voucher_create", x_algorise_key, x_books_staff_token)
    try:
        return create_voucher_from_bank_feed(accounting_store, auth["company_id"], feed_id, req.contra_ledger, actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/banking/cheques")
async def api_list_cheques(
    company_id: str,
    bank_ledger: Optional[str] = None,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return list_cheque_register(accounting_store, auth["company_id"], bank_ledger)


@tally_pro_router.post("/companies/{company_id}/banking/cheque-books")
async def api_create_cheque_book(
    company_id: str,
    req: ChequeBookRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "master_write", x_algorise_key, x_books_staff_token)
    try:
        return create_cheque_book(accounting_store, auth["company_id"], req.bank_ledger, req.cheque_from, req.cheque_to, req.book_name)
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.post("/companies/{company_id}/banking/cheques/{cheque_no}/status")
async def api_cheque_status(
    company_id: str,
    cheque_no: int,
    req: ChequeStatusRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "brs_reconcile", x_algorise_key, x_books_staff_token)
    try:
        return update_cheque_status(accounting_store, auth["company_id"], req.bank_ledger, cheque_no, req.model_dump())
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/banking/cheques/{cheque_no}/print")
async def api_cheque_print(
    company_id: str,
    cheque_no: int,
    bank_ledger: str = "HDFC Bank Current A/c",
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    try:
        return get_cheque_print_dto(accounting_store, auth["company_id"], bank_ledger, cheque_no)
    except AccountingError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/godowns")
async def api_list_godowns(
    company_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return {"company_id": auth["company_id"], "godowns": list_godowns(accounting_store, auth["company_id"])}


@tally_pro_router.post("/companies/{company_id}/godowns")
async def api_upsert_godown(
    company_id: str,
    req: GodownRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "inventory_write", x_algorise_key, x_books_staff_token)
    try:
        return upsert_godown(accounting_store, auth["company_id"], req.name, req.parent_godown, req.address)
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.post("/companies/{company_id}/inventory/stock-journal")
async def api_stock_journal(
    company_id: str,
    req: StockJournalRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "inventory_write", x_algorise_key, x_books_staff_token)
    try:
        return post_stock_journal(accounting_store, auth["company_id"], req.voucher_date, req.source_lines, req.dest_lines, req.voucher_no, req.narration, actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/inventory/batches")
async def api_batches(
    company_id: str,
    days: int = Query(30, ge=0, le=3650),
    as_of: Optional[str] = None,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return get_batch_expiry_alerts(accounting_store, auth["company_id"], days, as_of)


@tally_pro_router.post("/companies/{company_id}/inventory/batches")
async def api_upsert_batch(
    company_id: str,
    req: BatchRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "inventory_write", x_algorise_key, x_books_staff_token)
    try:
        return upsert_batch(accounting_store, auth["company_id"], req.model_dump())
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/inventory/price-levels")
async def api_list_price_levels(
    company_id: str,
    item_name: Optional[str] = None,
    level_name: Optional[str] = None,
    qty: float = 1.0,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    if item_name and level_name:
        return resolve_item_price(accounting_store, auth["company_id"], level_name, item_name, qty)
    return {"company_id": auth["company_id"], "price_levels": list_price_levels(accounting_store, auth["company_id"])}


@tally_pro_router.post("/companies/{company_id}/inventory/price-levels")
async def api_upsert_price_level(
    company_id: str,
    req: PriceLevelRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "inventory_write", x_algorise_key, x_books_staff_token)
    try:
        return upsert_price_level(accounting_store, auth["company_id"], req.model_dump())
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/inventory/boms")
async def api_list_boms(
    company_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return {"company_id": auth["company_id"], "boms": list_boms(accounting_store, auth["company_id"])}


@tally_pro_router.post("/companies/{company_id}/inventory/boms")
async def api_create_bom(
    company_id: str,
    req: BOMRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "inventory_write", x_algorise_key, x_books_staff_token)
    try:
        return create_bom(accounting_store, auth["company_id"], req.model_dump())
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.post("/companies/{company_id}/inventory/manufacture")
async def api_manufacture(
    company_id: str,
    req: ManufactureRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "inventory_write", x_algorise_key, x_books_staff_token)
    try:
        return post_manufacturing_journal(
            accounting_store, auth["company_id"], req.bom_id, req.voucher_date, req.qty_produced,
            req.target_godown, req.batch_no, req.mfg_date, req.expiry_date, req.additional_costs, req.scrap_lines, actor=auth["actor"],
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.post("/companies/{company_id}/inventory/physical-stock")
async def api_physical_stock(
    company_id: str,
    req: PhysicalStockRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "inventory_write", x_algorise_key, x_books_staff_token)
    try:
        return post_physical_stock(accounting_store, auth["company_id"], req.voucher_date, req.godown, req.counts, actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/inventory/reports")
async def api_inventory_reports(
    company_id: str,
    type: str = "summary",
    item_name: Optional[str] = None,
    godown: Optional[str] = None,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return get_inventory_reports(accounting_store, auth["company_id"], type, item_name, godown)


@tally_pro_router.get("/companies/{company_id}/orders")
async def api_list_orders(
    company_id: str,
    order_type: Optional[str] = None,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return {"company_id": auth["company_id"], "orders": list_inventory_orders(accounting_store, auth["company_id"], order_type)}


@tally_pro_router.post("/companies/{company_id}/orders")
async def api_create_order(
    company_id: str,
    req: InventoryOrderRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "order_write", x_algorise_key, x_books_staff_token)
    try:
        return create_inventory_order(accounting_store, auth["company_id"], req.model_dump(), actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.post("/companies/{company_id}/orders/{order_id}/convert")
async def api_convert_order(
    company_id: str,
    order_id: str,
    req: ConvertOrderRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "voucher_create", x_algorise_key, x_books_staff_token)
    try:
        return convert_order_to_voucher(accounting_store, auth["company_id"], order_id, req.model_dump(), actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/tds/sections")
async def api_tds_sections(
    company_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return {"sections": [{k: {sk: (str(sv) if not isinstance(sv, str) else sv) for sk, sv in v.items()}, "code": k} for k, v in TDS_SECTIONS_PRO.items()]}


@tally_pro_router.post("/companies/{company_id}/tds/calculate-post")
async def api_tds_post(
    company_id: str,
    req: TDSPostRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "tds_post", x_algorise_key, x_books_staff_token)
    try:
        return post_voucher_with_tds(accounting_store, auth["company_id"], req.model_dump(), actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/tds/26q")
async def api_tds_26q(
    company_id: str,
    quarter: Optional[str] = None,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return get_tds_26q_register(accounting_store, auth["company_id"], quarter)


@tally_pro_router.post("/companies/{company_id}/tds/challan")
async def api_tds_challan(
    company_id: str,
    req: TDSChallanRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "tds_challan", x_algorise_key, x_books_staff_token)
    try:
        return record_itns281_challan(accounting_store, auth["company_id"], req.model_dump(), actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/tcs/register")
async def api_tcs_register(
    company_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return {"company_id": auth["company_id"], "entries": get_tcs_register(accounting_store, auth["company_id"])}


@tally_pro_router.post("/companies/{company_id}/tcs/record")
async def api_tcs_record(
    company_id: str,
    req: TCSRecordRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "tcs_post", x_algorise_key, x_books_staff_token)
    try:
        return record_tcs_entry(accounting_store, auth["company_id"], req.model_dump(), actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/gst/tally-returns")
async def api_gst_tally_returns(
    company_id: str,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return get_gst_tally_returns(accounting_store, auth["company_id"], date_from, date_to)


@tally_pro_router.get("/companies/{company_id}/eway-bill/{irn_or_doc}/json")
async def api_eway_json(
    company_id: str,
    irn_or_doc: str,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    try:
        return build_eway_bill_json_and_dto(accounting_store, auth["company_id"], irn_or_doc)
    except AccountingError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/payroll/employees")
async def api_list_employees(
    company_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return {"company_id": auth["company_id"], "employees": list_employees(accounting_store, auth["company_id"])}


@tally_pro_router.post("/companies/{company_id}/payroll/employees")
async def api_upsert_employee(
    company_id: str,
    req: EmployeeRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "payroll_write", x_algorise_key, x_books_staff_token)
    try:
        return upsert_employee(accounting_store, auth["company_id"], req.model_dump())
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.post("/companies/{company_id}/payroll/attendance")
async def api_record_attendance(
    company_id: str,
    req: AttendanceRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "payroll_write", x_algorise_key, x_books_staff_token)
    return record_attendance(accounting_store, auth["company_id"], req.month_yyyy_mm, req.records)


@tally_pro_router.post("/companies/{company_id}/payroll/run")
async def api_run_payroll(
    company_id: str,
    req: PayrollRunRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "payroll_run", x_algorise_key, x_books_staff_token)
    try:
        return compute_and_run_payroll(accounting_store, auth["company_id"], req.month_yyyy_mm, actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/payroll/runs")
async def api_list_payroll_runs(
    company_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return {"company_id": auth["company_id"], "runs": get_payroll_runs(accounting_store, auth["company_id"])}


@tally_pro_router.post("/companies/{company_id}/payroll/runs/{run_id}/post-journal")
async def api_post_payroll_journal(
    company_id: str,
    run_id: str,
    req: PayrollPostRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "payroll_post", x_algorise_key, x_books_staff_token)
    try:
        return post_payroll_to_ledger(accounting_store, auth["company_id"], run_id, req.pay_via_bank_ledger, actor=auth["actor"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/payroll/payslip")
async def api_get_payslip(
    company_id: str,
    run_id: str,
    emp_code: str,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    try:
        return get_payslip_dto(accounting_store, auth["company_id"], run_id, emp_code)
    except AccountingError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@tally_pro_router.get("/companies/{company_id}/reports/financials")
async def api_reports_financials(
    company_id: str,
    report: str = "pnl",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    cid = auth["company_id"]
    rep = (report or "pnl").lower().strip()
    if rep == "bs":
        return get_full_balance_sheet(accounting_store, cid, date_to)
    if rep == "cashflow":
        return get_cash_flow_statement(accounting_store, cid, date_from, date_to)
    if rep == "fundsflow":
        return get_funds_flow_statement(accounting_store, cid)
    if rep == "ratios":
        return get_financial_ratios(accounting_store, cid)
    if rep == "ageing":
        return get_ar_ap_ageing(accounting_store, cid, date_to)
    return get_full_profit_and_loss(accounting_store, cid, date_from, date_to)


@tally_pro_router.get("/companies/{company_id}/reports/export-csv")
async def api_export_csv(
    company_id: str,
    report: str = "tb",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    voucher_type: Optional[str] = None,
    quarter: Optional[str] = None,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    csv_body = export_report_csv(
        accounting_store, auth["company_id"], report, date_from=date_from, date_to=date_to, voucher_type=voucher_type, quarter=quarter,
    )
    fname = f"booksos_{report}_{auth['company_id']}.csv"
    return Response(content=csv_body, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@tally_pro_router.post("/companies/{company_id}/whatsapp-share")
async def api_whatsapp_share(
    company_id: str,
    req: WhatsAppShareRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return build_whatsapp_share_payload(accounting_store, auth["company_id"], req.doc_type, req.doc_id, req.phone, req.language)


@tally_pro_router.get("/companies/{company_id}/users")
async def api_list_users(
    company_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "read", x_algorise_key, x_books_staff_token)
    return {"company_id": auth["company_id"], "users": list_staff_users(accounting_store, auth["company_id"])}


@tally_pro_router.post("/companies/{company_id}/users")
async def api_create_user(
    company_id: str,
    req: StaffUserRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "users_manage", x_algorise_key, x_books_staff_token)
    try:
        return create_staff_user(accounting_store, auth["company_id"], req.username, req.email, req.role, req.pin)
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.put("/companies/{company_id}/users/{user_id}")
async def api_update_user(
    company_id: str,
    user_id: str,
    req: StaffUserUpdateRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "users_manage", x_algorise_key, x_books_staff_token)
    try:
        return update_staff_user(accounting_store, auth["company_id"], user_id, req.model_dump())
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tally_pro_router.post("/companies/{company_id}/staff-login")
async def api_staff_login(company_id: str, req: StaffLoginRequest):
    if not _CID_RE.match(company_id or ""):
        raise HTTPException(status_code=400, detail="Invalid company_id format")
    try:
        return login_staff_user(accounting_store, company_id, req.email, req.pin)
    except AccountingError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@tally_pro_router.post("/companies/{company_id}/seed-tally-pro-sample")
async def api_seed_tally_pro(
    company_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
    x_books_staff_token: Optional[str] = Header(default=None),
):
    auth = await _authorize_rbac(company_id, "seed_sample", x_algorise_key, x_books_staff_token)
    try:
        return seed_tally_pro_sample_data(accounting_store, auth["company_id"])
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
