"""
FastAPI Router for Algorise BooksOS (Accounting, Tally XML Bridge, GST/IMS, 43B(h),
GSP e-Invoice Sandbox & Multi-Tenant CA Super-Console).

Security Policy:
- Demo sandbox companies (`demo_*`), demo CA firms (`demo_ca_*`), and the stateless
  Tally Shadow Audit tool allow interactive evaluation on algorise-ai.com.
- All production tenant company IDs and CA firm IDs require a valid `X-Algorise-Key`.
- AlgoBridge signed sync enforces HMAC-SHA256 + ±300s timestamp + single-use nonce.
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import urllib.parse
from typing import Any, Dict, List, Optional

import httpx
from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from engine.accounting import (
    AccountingError,
    accounting_store,
    build_whatsapp_ledger_reminder,
    compute_gst_breakdown,
    evaluate_msme_43bh,
    parse_tally_xml,
    reconcile_gstr2b,
    validate_gstin_checksum,
)
from engine.accounting_phase2 import (
    cancel_einvoice_irn,
    generate_einvoice_irn,
    generate_schedule_iii_and_gstr9,
    get_ca_portfolio,
    list_einvoices,
    record_bridge_sync,
    register_ca_firm_and_link_client,
    verify_algobridge_hmac,
    verify_all_ca_merkle_chains,
)
from engine.accounting_migrator import (
    commit_universal_migration,
    parse_natural_voucher_entry,
    preview_universal_migration,
)
from engine.accounting_vault import (
    ALGBK_MAGIC,
    HEADER_LEN,
    GmailVaultDispatcher,
    GoogleFreeVaultClient,
    create_local_sqlite_checkpoint,
    export_company_snapshot,
    inspect_local_storage_protection,
    list_backup_history,
    pull_encrypted_vault_blob,
    push_encrypted_vault_blob,
    record_backup_event,
    restore_company_snapshot,
    seal_algobk_envelope,
    unseal_algobk_envelope,
)
from engine.security import verify_api_key
from engine.config import get_settings
from engine.client_auth import verify_admin_key
from engine.accounting_tally_pro_routes import tally_pro_router
from engine.accounting_commercial import (
    PLAN_CATALOG,
    activate_license_order,
    change_workspace_pin,
    create_additional_company,
    create_license_order,
    generate_gstr1_gstr3b_json,
    get_company_bootstrap,
    get_company_entitlement,
    get_party_statement,
    get_printable_invoice_payload,
    list_admin_orders,
    list_company_orders,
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

router = APIRouter(prefix="/api/v1/accounting", tags=["Algorise BooksOS Accounting"])
router.include_router(tally_pro_router)
_settings = get_settings()

COMPANY_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")


def _validate_company_id(company_id: str) -> str:
    if not COMPANY_ID_RE.match(company_id or ""):
        raise HTTPException(
            status_code=400,
            detail="Invalid company_id: must be 3-64 alphanumeric, underscore, or hyphen characters",
        )
    return company_id


def _is_readonly_api_key(raw_key: str, key_info: Any) -> bool:
    meta = get_settings().api_keys.get(raw_key)
    if isinstance(meta, dict) and meta.get("role") == "viewer":
        return True
    if isinstance(key_info, dict) and key_info.get("role") == "viewer":
        return True
    tier = getattr(key_info, "tier", "")
    return "viewer" in str(tier).lower()


async def _authorize_company(company_id: str, x_algorise_key: Optional[str], write: bool = False) -> str:
    cid = _validate_company_id(company_id)
    if cid.startswith("demo_"):
        return cid
    if not x_algorise_key:
        raise HTTPException(
            status_code=401,
            detail="Missing X-Algorise-Key header for non-demo accounting tenant",
        )
    if verify_tenant_session_key(accounting_store, cid, x_algorise_key):
        return cid
    valid, key_info = await verify_api_key(x_algorise_key)
    if not valid:
        raise HTTPException(status_code=401, detail="Invalid or inactive X-Algorise-Key")
    if write and _is_readonly_api_key(x_algorise_key, key_info):
        raise HTTPException(status_code=403, detail="Read-only API key cannot mutate accounting records")
    return cid


def _enforce_entitlement(company_id: str, feature: str) -> None:
    ok, reason = get_company_entitlement(accounting_store, company_id, feature)
    if not ok:
        raise HTTPException(status_code=402, detail=reason)


class GSTCalculateRequest(BaseModel):
    taxable_amount: float = Field(..., gt=0)
    gst_rate_pct: float = Field(18.0, ge=0, le=28)
    company_state_code: str = Field("24", min_length=2, max_length=2)
    party_gstin: Optional[str] = None
    party_state_code: Optional[str] = None
    tds_section: str = Field("NONE", max_length=16)


class LedgerCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    parent_group: str = Field("Sundry Debtors", max_length=64)
    gstin: str = Field("", max_length=20)
    msme_category: str = Field("NONE", max_length=16)
    udyam_no: str = Field("", max_length=32)
    opening_balance: float = Field(0.0, ge=0)
    opening_dr_cr: str = Field("DR")
    phone: str = Field("", max_length=24)
    actor: str = Field("accountant", max_length=64)


class VoucherLineRequest(BaseModel):
    ledger_name: str = Field(..., min_length=1, max_length=128)
    dr_cr: str = Field(...)
    amount: float = Field(..., gt=0)
    bill_ref: str = Field("", max_length=64)
    bill_type: str = Field("New Ref", max_length=32)


class VoucherCreateRequest(BaseModel):
    voucher_type: str = Field("JOURNAL", max_length=32)
    voucher_date: Optional[str] = None
    voucher_no: Optional[str] = None
    narration: str = Field("", max_length=512)
    is_pdc: bool = False
    pdc_date: str = ""
    party_gstin: str = ""
    has_written_agreement: bool = False
    agreed_credit_days: int = Field(15, ge=1, le=365)
    actor: str = Field("accountant", max_length=64)
    entries: List[VoucherLineRequest]


class VoucherCancelRequest(BaseModel):
    reason: str = Field("Cancelled via BooksOS", max_length=256)
    actor: str = Field("accountant", max_length=64)


class TallyXMLImportRequest(BaseModel):
    xml_content: str = Field(..., min_length=10)
    actor: str = Field("algobridge", max_length=64)


class GSTR2BReconcileRequest(BaseModel):
    books_purchases: List[Dict[str, Any]] = Field(default_factory=list)
    portal_2b_entries: List[Dict[str, Any]] = Field(default_factory=list)
    rounding_tolerance: float = Field(2.0, ge=0, le=50)
    date_tolerance_days: int = Field(5, ge=0, le=30)


class MSME43BHRequest(BaseModel):
    bills: List[Dict[str, Any]] = Field(default_factory=list)
    as_of_date: Optional[str] = None


class WhatsAppReminderRequest(BaseModel):
    company_name: str = Field("Algorise Client Enterprise", max_length=128)
    party_name: str = Field(..., min_length=1, max_length=128)
    outstanding_amount: float = Field(..., gt=0)
    overdue_days: int = Field(0, ge=0)
    language: str = Field("en", max_length=16)
    upi_id: str = Field("", max_length=64)


class EInvoiceItemRequest(BaseModel):
    item_name: str = Field("Goods / Service", max_length=128)
    hsn_code: str = Field(..., min_length=4, max_length=8)
    taxable_value: float = Field(..., gt=0)
    gst_rate_pct: float = Field(5.0, ge=0, le=28)


class EInvoiceGenerateRequest(BaseModel):
    seller_gstin: str = Field(..., min_length=15, max_length=15)
    buyer_gstin: str = Field(..., min_length=15, max_length=15)
    doc_no: str = Field(..., min_length=1, max_length=32)
    doc_date: str
    doc_type: str = Field("INV", max_length=3)
    voucher_id: str = Field("", max_length=64)
    generate_eway_bill: bool = True
    distance_km: int = Field(45, ge=1, le=5000)
    vehicle_no: str = Field("", max_length=24)
    actor: str = Field("gsp_sandbox", max_length=64)
    items: List[EInvoiceItemRequest]


class EInvoiceCancelRequest(BaseModel):
    reason: str = Field("Data entry mistake", max_length=256)
    actor: str = Field("gsp_sandbox", max_length=64)


class BridgeSyncRequest(BaseModel):
    company_id: str = Field(..., min_length=3, max_length=64)
    source_host: str = Field("localhost:9000", max_length=128)
    tally_company: str = Field("", max_length=128)
    xml_content: str = Field(..., min_length=10)


class CAClientLinkRequest(BaseModel):
    firm_name: str = Field(..., min_length=2, max_length=128)
    frn_number: str = Field("", max_length=32)
    company_id: str = Field(..., min_length=3, max_length=64)
    company_name: str = Field(..., min_length=2, max_length=128)
    company_gstin: str = Field("24AABCA1234F1Z5", min_length=15, max_length=15)
    plan_tier: str = Field("GROWTH", max_length=16)


@router.get("/health")
async def accounting_health():
    return {
        "status": "HEALTHY",
        "product": "Algorise BooksOS",
        "capabilities": [
            "double_entry_decimal_ledger",
            "mca_rule_11g_merkle_audit",
            "tally_port_9000_xml_bridge",
            "fuzzy_gstr2b_ims_reconciler",
            "msme_43bh_disallowance_radar",
            "gsp_irp_einvoice_sandbox",
            "ca_super_console_schedule_iii_gstr9",
        ],
    }


@router.post("/gst/calculate")
async def calculate_gst(req: GSTCalculateRequest):
    try:
        return compute_gst_breakdown(
            taxable_amount=req.taxable_amount,
            gst_rate_pct=req.gst_rate_pct,
            company_state_code=req.company_state_code,
            party_gstin=req.party_gstin,
            party_state_code=req.party_state_code,
            tds_section=req.tds_section,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/compliance/validate-gstin")
async def validate_gstin_endpoint(gstin: str = Query(..., min_length=15, max_length=15)):
    return validate_gstin_checksum(gstin)


@router.post("/shadow-audit")
async def tally_shadow_audit(req: TallyXMLImportRequest):
    """Lead-magnet diagnostic: audits a Tally XML export for Rule 11(g), 43B(h), and parity gaps."""
    try:
        parsed = parse_tally_xml(req.xml_content)
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    debtors = [l for l in parsed["ledgers"] if "debtor" in l["parent_group"].lower() and l["opening_dr_cr"] == "DR"]
    creditors = [l for l in parsed["ledgers"] if "creditor" in l["parent_group"].lower()]
    total_receivables = sum(float(l["opening_balance"]) for l in debtors)

    return {
        "status": "AUDIT_COMPLETE",
        "source_detected": "Tally.ERP 9 / TallyPrime XML",
        "masters_scanned": {
            "ledgers": len(parsed["ledgers"]),
            "stock_items": len(parsed["stock_items"]),
            "vouchers": len(parsed["vouchers"]),
            "sundry_debtors": len(debtors),
            "sundry_creditors": len(creditors),
        },
        "risk_findings": [
            {
                "code": "MCA_RULE_11G_GAP",
                "severity": "HIGH",
                "message": "Legacy Tally XML carries zero cryptographic edit-log proof. Algorise BooksOS adds automatic SHA-256 Merkle audit chaining.",
            },
            {
                "code": "RECEIVABLES_RECOVERY_OPPORTUNITY",
                "severity": "MEDIUM",
                "amount_inr": round(total_receivables, 2),
                "message": "Automatable via zero-markup WhatsApp ledger confirmations & UPI pay links.",
            },
            {
                "code": "SINGLE_THREADED_CORRUPTION_RISK",
                "severity": "HIGH",
                "message": "Eliminated upon migrating from local .900/.tsf files to Algorise ACID WAL + cloud sync.",
            },
        ],
    }


@router.get("/companies/{company_id}/summary")
async def get_company_summary(company_id: str, x_algorise_key: Optional[str] = Header(default=None)):
    cid = await _authorize_company(company_id, x_algorise_key)
    return accounting_store.get_financial_summary(cid)


@router.get("/companies/{company_id}/ledgers")
async def list_ledgers(company_id: str, x_algorise_key: Optional[str] = Header(default=None)):
    cid = await _authorize_company(company_id, x_algorise_key)
    return {"company_id": cid, "ledgers": accounting_store.get_ledgers(cid)}


@router.post("/companies/{company_id}/ledgers")
async def create_ledger(
    company_id: str, req: LedgerCreateRequest, x_algorise_key: Optional[str] = Header(default=None)
):
    cid = await _authorize_company(company_id, x_algorise_key, write=True)
    try:
        return accounting_store.create_or_update_ledger(
            company_id=cid,
            name=req.name,
            parent_group=req.parent_group,
            gstin=req.gstin,
            msme_category=req.msme_category,
            udyam_no=req.udyam_no,
            opening_balance=req.opening_balance,
            opening_dr_cr=req.opening_dr_cr,
            phone=req.phone,
            actor=req.actor,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/companies/{company_id}/vouchers")
async def list_vouchers(company_id: str, x_algorise_key: Optional[str] = Header(default=None)):
    cid = await _authorize_company(company_id, x_algorise_key)
    return {"company_id": cid, "vouchers": accounting_store.get_vouchers(cid)}


@router.post("/companies/{company_id}/vouchers")
async def create_voucher(
    company_id: str, req: VoucherCreateRequest, x_algorise_key: Optional[str] = Header(default=None)
):
    cid = await _authorize_company(company_id, x_algorise_key, write=True)
    _enforce_entitlement(cid, "voucher")
    try:
        return accounting_store.post_voucher(
            company_id=cid,
            voucher_type=req.voucher_type,
            voucher_date=req.voucher_date,
            entries=[e.model_dump() for e in req.entries],
            voucher_no=req.voucher_no,
            narration=req.narration,
            is_pdc=req.is_pdc,
            pdc_date=req.pdc_date,
            party_gstin=req.party_gstin,
            has_written_agreement=req.has_written_agreement,
            agreed_credit_days=req.agreed_credit_days,
            actor=req.actor,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/companies/{company_id}/vouchers/{voucher_id}/cancel")
async def cancel_voucher(
    company_id: str,
    voucher_id: str,
    req: VoucherCancelRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key, write=True)
    try:
        return accounting_store.cancel_voucher(cid, voucher_id, reason=req.reason, actor=req.actor)
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/companies/{company_id}/import-tally-xml")
async def import_tally_xml(
    company_id: str, req: TallyXMLImportRequest, x_algorise_key: Optional[str] = Header(default=None)
):
    cid = await _authorize_company(company_id, x_algorise_key, write=True)
    _enforce_entitlement(cid, "voucher")
    try:
        return accounting_store.import_tally_xml(cid, req.xml_content, actor=req.actor)
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/companies/{company_id}/reconcile-gstr2b")
async def run_gstr2b_reconciliation(
    company_id: str, req: GSTR2BReconcileRequest, x_algorise_key: Optional[str] = Header(default=None)
):
    await _authorize_company(company_id, x_algorise_key)
    try:
        return reconcile_gstr2b(
            books_purchases=req.books_purchases,
            portal_2b_entries=req.portal_2b_entries,
            rounding_tolerance=req.rounding_tolerance,
            date_tolerance_days=req.date_tolerance_days,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/companies/{company_id}/msme-43bh-radar")
async def run_msme_43bh_radar(
    company_id: str, req: MSME43BHRequest, x_algorise_key: Optional[str] = Header(default=None)
):
    await _authorize_company(company_id, x_algorise_key)
    try:
        return evaluate_msme_43bh(bills=req.bills, as_of_date=req.as_of_date)
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/companies/{company_id}/audit-trail")
async def get_audit_trail(company_id: str, limit: int = 100, x_algorise_key: Optional[str] = Header(default=None)):
    cid = await _authorize_company(company_id, x_algorise_key)
    return {"company_id": cid, "blocks": accounting_store.get_audit_trail(cid, limit=limit)}


@router.get("/companies/{company_id}/audit-trail/verify")
async def verify_audit_trail(company_id: str, x_algorise_key: Optional[str] = Header(default=None)):
    cid = await _authorize_company(company_id, x_algorise_key)
    return accounting_store.verify_audit_chain(cid)


@router.post("/companies/{company_id}/whatsapp-reminder")
async def generate_whatsapp_reminder(
    company_id: str, req: WhatsAppReminderRequest, x_algorise_key: Optional[str] = Header(default=None)
):
    await _authorize_company(company_id, x_algorise_key)
    try:
        return build_whatsapp_ledger_reminder(
            company_name=req.company_name,
            party_name=req.party_name,
            outstanding_amount=req.outstanding_amount,
            overdue_days=req.overdue_days,
            language=req.language,
            upi_id=req.upi_id,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/companies/{company_id}/einvoices")
async def get_company_einvoices(company_id: str, x_algorise_key: Optional[str] = Header(default=None)):
    cid = await _authorize_company(company_id, x_algorise_key)
    return {"company_id": cid, "einvoices": list_einvoices(accounting_store, cid)}


@router.post("/companies/{company_id}/einvoice/generate")
async def create_einvoice_irn(
    company_id: str, req: EInvoiceGenerateRequest, x_algorise_key: Optional[str] = Header(default=None)
):
    cid = await _authorize_company(company_id, x_algorise_key)
    try:
        return generate_einvoice_irn(
            store=accounting_store,
            company_id=cid,
            seller_gstin=req.seller_gstin,
            buyer_gstin=req.buyer_gstin,
            doc_no=req.doc_no,
            doc_date=req.doc_date,
            items=[i.model_dump() for i in req.items],
            doc_type=req.doc_type,
            voucher_id=req.voucher_id,
            generate_eway_bill=req.generate_eway_bill,
            distance_km=req.distance_km,
            vehicle_no=req.vehicle_no,
            actor=req.actor,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/companies/{company_id}/einvoice/{irn}/cancel")
async def cancel_company_einvoice(
    company_id: str,
    irn: str,
    req: EInvoiceCancelRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key)
    try:
        return cancel_einvoice_irn(accounting_store, cid, irn, reason=req.reason, actor=req.actor)
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/companies/{company_id}/schedule-iii-gstr9")
async def get_schedule_iii_gstr9(company_id: str, x_algorise_key: Optional[str] = Header(default=None)):
    cid = await _authorize_company(company_id, x_algorise_key)
    return generate_schedule_iii_and_gstr9(accounting_store, cid)


@router.post("/bridge/sync")
async def algobridge_signed_sync(
    request: Request,
    req: BridgeSyncRequest,
    x_algorise_key: Optional[str] = Header(default=None),
    x_algobridge_timestamp: Optional[str] = Header(default=None),
    x_algobridge_nonce: Optional[str] = Header(default=None),
    x_algobridge_signature: Optional[str] = Header(default=None),
):
    """Receive HMAC-SHA256 authenticated Tally Port 9000 XML sync from AlgoBridge."""
    cid = await _authorize_company(req.company_id, x_algorise_key)
    raw_body = await request.body()
    try:
        verify_algobridge_hmac(
            accounting_store,
            raw_body=raw_body,
            timestamp_hdr=x_algobridge_timestamp,
            nonce_hdr=x_algobridge_nonce,
            signature_hdr=x_algobridge_signature,
        )
        res = accounting_store.import_tally_xml(cid, req.xml_content, actor="algobridge")
        record_bridge_sync(accounting_store, cid, req.source_host, req.tally_company, res)
        res["hmac_verified"] = True
        return res
    except AccountingError as exc:
        msg = str(exc)
        status = 403 if ("HMAC" in msg or "Replay" in msg or "drift" in msg or "Signature" in msg) else 400
        raise HTTPException(status_code=status, detail=msg) from exc


@router.get("/ca/{ca_id}/portfolio")
async def get_ca_firm_portfolio(ca_id: str, x_algorise_key: Optional[str] = Header(default=None)):
    cid = await _authorize_company(ca_id, x_algorise_key)
    return get_ca_portfolio(accounting_store, cid)


@router.post("/ca/{ca_id}/clients")
async def link_ca_client(
    ca_id: str, req: CAClientLinkRequest, x_algorise_key: Optional[str] = Header(default=None)
):
    firm_id = await _authorize_company(ca_id, x_algorise_key, write=True)
    client_cid = _validate_company_id(req.company_id)
    if firm_id.startswith("demo_") and not client_cid.startswith("demo_"):
        raise HTTPException(status_code=403, detail="Demo CA firms can only link demo_* companies")
    try:
        return register_ca_firm_and_link_client(
            store=accounting_store,
            ca_id=firm_id,
            firm_name=req.firm_name,
            company_id=client_cid,
            company_name=req.company_name,
            company_gstin=req.company_gstin,
            plan_tier=req.plan_tier,
            frn_number=req.frn_number,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/ca/{ca_id}/verify-all-merkle")
async def verify_ca_merkle_batch(ca_id: str, x_algorise_key: Optional[str] = Header(default=None)):
    cid = await _authorize_company(ca_id, x_algorise_key)
    return verify_all_ca_merkle_chains(accounting_store, cid)


# ============================================================================
# PHASE 3: ALGOMIGRATE, 1-LINE NATURAL AI ENTRY & ZERO-KNOWLEDGE GOOGLE VAULT
# ============================================================================

class NaturalEntryRequest(BaseModel):
    sentence: str = Field(..., min_length=3, max_length=400)
    company_state_code: str = Field("24", min_length=2, max_length=2)
    party_gstin: Optional[str] = None


class UniversalMigrateRequest(BaseModel):
    filename: str = Field("import.csv", max_length=128)
    raw_text: Optional[str] = None
    raw_base64: Optional[str] = None
    source_hint: Optional[str] = None
    actor: str = Field("algomigrate", max_length=64)


class VaultSealRequest(BaseModel):
    passphrase: str = Field(..., min_length=6, max_length=128)
    compress: bool = True


class VaultUnsealRequest(BaseModel):
    passphrase: str = Field(..., min_length=6, max_length=128)
    envelope_b64: str = Field(..., min_length=32)
    actor: str = Field("vault_restore", max_length=64)


class VaultSnapshotRestoreRequest(BaseModel):
    snapshot: Dict[str, Any]
    actor: str = Field("vault_browser_restore", max_length=64)


class CloudLoginRelayRequest(BaseModel):
    cloud_api_base: Optional[str] = None
    email: str = Field(..., min_length=3, max_length=160)
    pin: str = Field(..., min_length=4, max_length=64)


class CloudMirrorRelayRequest(BaseModel):
    cloud_api_base: Optional[str] = None
    cloud_company_id: str = Field(..., min_length=2, max_length=64)
    cloud_api_key: str = Field(..., min_length=8, max_length=256)
    actor: str = Field("desktop_cloud_mirror", max_length=64)


DEFAULT_CLOUD_MIRROR_BASE = "https://algorise-ai-backend.onrender.com/api/v1"


def _normalize_cloud_mirror_base(raw_base: Optional[str]) -> str:
    """Validate target Cloud Mirror API URL against an explicit HTTPS allowlist (SSRF-safe)."""
    candidate = (raw_base or DEFAULT_CLOUD_MIRROR_BASE).strip().rstrip("/")
    parsed = urllib.parse.urlparse(candidate)
    host = (parsed.hostname or "").lower()
    settings = get_settings()
    allowed_https = {
        "algorise-ai-backend.onrender.com",
        "algorise-ai.com",
        "www.algorise-ai.com",
        "algorise.ai",
        "www.algorise.ai",
    }
    extra = os.getenv("ALGORISE_CLOUD_MIRROR_HOSTS", "")
    for item in extra.split(","):
        if item.strip():
            allowed_https.add(item.strip().lower())

    is_dev_loopback = (
        settings.environment != "production"
        and parsed.scheme in {"http", "https"}
        and host in {"127.0.0.1", "localhost"}
    )
    if not (is_dev_loopback or (parsed.scheme == "https" and host in allowed_https)):
        raise HTTPException(
            status_code=400,
            detail="Unsupported Cloud Mirror host. Use official https://algorise-ai-backend.onrender.com/api/v1.",
        )
    path = parsed.path.rstrip("/")
    if not path.endswith("/api/v1"):
        path = "/api/v1" if not path else f"{path}/api/v1"
    netloc = parsed.netloc
    return f"{parsed.scheme}://{netloc}{path}"


class VaultSyncPushRequest(BaseModel):
    device_id: str = Field("web_client", max_length=64)
    envelope_b64: str = Field(..., min_length=32)
    expected_min_version: Optional[int] = None


class GmailSMTPBackupRequest(BaseModel):
    passphrase: Optional[str] = Field(None, min_length=6, max_length=128)
    envelope_b64: Optional[str] = Field(None, min_length=32)
    recipient_email: str
    sender_email: Optional[str] = None
    gmail_app_password: str = Field(..., min_length=4)


class GoogleOAuthUrlRequest(BaseModel):
    client_id: str = Field(..., min_length=8)
    redirect_uri: str = Field(..., min_length=8)
    include_sheets_opt_in: bool = False


class GoogleCloudBackupRequest(BaseModel):
    access_token: str = Field(..., min_length=10)
    passphrase: Optional[str] = Field(None, min_length=6, max_length=128)
    envelope_b64: Optional[str] = Field(None, min_length=32)
    user_email: Optional[str] = None
    upload_to_drive: bool = True
    insert_into_gmail: bool = False
    sync_optin_sheets: bool = False
    spreadsheet_id: Optional[str] = None


def _resolve_backup_envelope(
    company_id: str,
    passphrase: Optional[str],
    envelope_b64: Optional[str],
) -> tuple[bytes, str]:
    """Use client-sealed ALGBK01 blob when provided (strict zero-knowledge) or seal snapshot."""
    comp = accounting_store.ensure_company(company_id)
    if envelope_b64:
        try:
            raw_env = base64.b64decode(envelope_b64.encode("ascii"), validate=True)
        except Exception as exc:
            raise AccountingError("Invalid base64 ALGBK01 encrypted envelope") from exc
        if len(raw_env) < HEADER_LEN + 16 or raw_env[: len(ALGBK_MAGIC)] != ALGBK_MAGIC:
            raise AccountingError("Encrypted vault payload must start with ALGBK01 header")
        return raw_env, comp["name"]
    if not passphrase:
        raise AccountingError("Provide either browser-encrypted envelope_b64 or vault passphrase")
    snapshot = export_company_snapshot(accounting_store, company_id)
    raw_json = json.dumps(snapshot, separators=(",", ":"), default=str).encode("utf-8")
    return seal_algobk_envelope(raw_json, passphrase, compress=True), snapshot["company"]["name"]


@router.post("/natural-entry/parse")
async def parse_natural_entry(req: NaturalEntryRequest):
    try:
        return parse_natural_voucher_entry(
            sentence=req.sentence,
            company_state_code=req.company_state_code,
            party_gstin=req.party_gstin,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/migrate/preview")
async def preview_market_migration(req: UniversalMigrateRequest):
    raw_bytes = None
    if req.raw_base64:
        try:
            raw_bytes = base64.b64decode(req.raw_base64.encode("ascii"), validate=True)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid base64 migration payload") from exc
    try:
        return preview_universal_migration(
            filename=req.filename,
            raw_bytes=raw_bytes,
            raw_text=req.raw_text,
            source_hint=req.source_hint,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/companies/{company_id}/migrate/commit")
async def commit_market_migration(
    company_id: str,
    req: UniversalMigrateRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key)
    raw_bytes = None
    if req.raw_base64:
        try:
            raw_bytes = base64.b64decode(req.raw_base64.encode("ascii"), validate=True)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid base64 migration payload") from exc
    try:
        return commit_universal_migration(
            store=accounting_store,
            company_id=cid,
            filename=req.filename,
            raw_bytes=raw_bytes,
            raw_text=req.raw_text,
            source_hint=req.source_hint,
            actor=req.actor,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/companies/{company_id}/vault/seal")
async def seal_company_vault(
    company_id: str,
    req: VaultSealRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key)
    try:
        snapshot = export_company_snapshot(accounting_store, cid)
        raw_json = json.dumps(snapshot, separators=(",", ":"), default=str).encode("utf-8")
        envelope = seal_algobk_envelope(raw_json, req.passphrase, compress=req.compress)
        digest = hashlib.sha256(envelope).hexdigest()
        return {
            "format": "ALGBK01",
            "company_id": cid,
            "file_name": f"{cid}-vault.algobook",
            "size_bytes": len(envelope),
            "sha256": digest,
            "envelope_b64": base64.b64encode(envelope).decode("ascii"),
        }
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/companies/{company_id}/vault/unseal-restore")
async def unseal_and_restore_vault(
    company_id: str,
    req: VaultUnsealRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key, write=True)
    _enforce_entitlement(cid, "voucher")
    try:
        raw_env = base64.b64decode(req.envelope_b64.encode("ascii"), validate=True)
        plaintext = unseal_algobk_envelope(raw_env, req.passphrase)
        snapshot = json.loads(plaintext.decode("utf-8"))
        return restore_company_snapshot(accounting_store, cid, snapshot, actor=req.actor)
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid snapshot content: {exc}") from exc


@router.post("/companies/{company_id}/vault/restore-snapshot")
async def restore_decrypted_vault_snapshot(
    company_id: str,
    req: VaultSnapshotRestoreRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    """Persist browser-decrypted vault state (`v1` or `v2`) back to SQLite without exposing passphrase."""
    cid = await _authorize_company(company_id, x_algorise_key, write=True)
    _enforce_entitlement(cid, "voucher")
    try:
        return restore_company_snapshot(accounting_store, cid, req.snapshot, actor=req.actor)
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid snapshot payload: {exc}") from exc


@router.get("/system/storage-health")
async def get_storage_protection_health():
    """Report non-C: Windows drive protection and rolling SQLite backup status safely."""
    settings = get_settings()
    if settings.environment == "production":
        return {
            "mode": "cloud_managed",
            "storage_drive": "CLOUD",
            "system_drive": "C:",
            "is_protected_non_c": True,
            "cloud_replication": True,
            "available_non_c_drives": [],
            "rolling_backup_count": 0,
            "latest_backup_at": "",
            "wal_mode": True,
        }
    return {
        "mode": "desktop_local",
        "cloud_replication": False,
        **inspect_local_storage_protection(accounting_store),
    }


@router.get("/companies/{company_id}/vault/snapshot")
async def export_vault_snapshot_endpoint(
    company_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
):
    """Export deterministic full company ledger/stock/voucher snapshot for Cloud Mirror."""
    cid = await _authorize_company(company_id, x_algorise_key)
    try:
        return export_company_snapshot(accounting_store, cid)
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/companies/{company_id}/vault/cloud-mirror")
async def receive_cloud_mirror_snapshot(
    company_id: str,
    req: VaultSnapshotRestoreRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    """Receive an idempotent Cloud Mirror snapshot push (Premium Starter+ Zero-Loss Shield)."""
    cid = await _authorize_company(company_id, x_algorise_key, write=True)
    _enforce_entitlement(cid, "cloud_vault")
    try:
        res = restore_company_snapshot(accounting_store, cid, req.snapshot, actor=req.actor)
        marker = json.dumps(
            {
                "restored_ledgers": res.get("restored_ledgers", 0),
                "restored_vouchers": res.get("restored_vouchers", 0),
            },
            separators=(",", ":"),
        ).encode("utf-8")
        record_backup_event(accounting_store, cid, "CLOUD_MIRROR_SYNC", req.actor, marker, "MIRRORED")
        return {**res, "mirrored_at": datetime.now(timezone.utc).isoformat()}
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid cloud mirror payload: {exc}") from exc


@router.post("/companies/{company_id}/vault/local-checkpoint")
async def create_local_checkpoint_endpoint(
    company_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
):
    """Write an immediate SQLite hot-backup snapshot into the local rolling_backups folder."""
    cid = await _authorize_company(company_id, x_algorise_key, write=True)
    try:
        return create_local_sqlite_checkpoint(accounting_store, cid)
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/vault/relay-cloud-login")
async def relay_desktop_cloud_login(req: CloudLoginRelayRequest):
    """Sign in to the user's Algorise Cloud workspace from local Desktop mode without CORS friction."""
    if get_settings().environment == "production":
        raise HTTPException(status_code=403, detail="Desktop cloud relay is disabled on cloud hosts")
    cloud_base = _normalize_cloud_mirror_base(req.cloud_api_base)
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                f"{cloud_base}/accounting/workspace/login",
                json={"email": req.email, "pin": req.pin},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Cloud host unreachable: {exc}") from exc
    try:
        data = resp.json()
    except ValueError:
        data = {"detail": resp.text[:250]}
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=data.get("detail") or f"Cloud login failed ({resp.status_code})")
    return {**data, "cloud_api_base": cloud_base}


@router.post("/companies/{company_id}/vault/relay-cloud-mirror")
async def relay_desktop_snapshot_to_cloud(
    company_id: str,
    req: CloudMirrorRelayRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    """Push local Desktop SQLite books idempotently up to the linked Cloud Mirror workspace."""
    if get_settings().environment == "production":
        raise HTTPException(status_code=403, detail="Desktop cloud relay is disabled on cloud hosts")
    cid = await _authorize_company(company_id, x_algorise_key)
    cloud_base = _normalize_cloud_mirror_base(req.cloud_api_base)
    snap = export_company_snapshot(accounting_store, cid)
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{cloud_base}/accounting/companies/{urllib.parse.quote(req.cloud_company_id, safe='')}/vault/cloud-mirror",
                headers={"X-Algorise-Key": req.cloud_api_key, "Content-Type": "application/json"},
                json={"snapshot": snap, "actor": req.actor},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Cloud host unreachable: {exc}") from exc
    try:
        data = resp.json()
    except ValueError:
        data = {"detail": resp.text[:250]}
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=data.get("detail") or f"Cloud Mirror failed ({resp.status_code})")
    try:
        create_local_sqlite_checkpoint(accounting_store, cid)
    except AccountingError:
        pass
    return {
        "status": "MIRRORED_TO_CLOUD",
        "local_company_id": cid,
        "cloud_company_id": req.cloud_company_id,
        "cloud_api_base": cloud_base,
        **data,
    }


@router.post("/companies/{company_id}/vault/relay-cloud-pull")
async def relay_pull_cloud_snapshot_to_desktop(
    company_id: str,
    req: CloudMirrorRelayRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    """Pull latest books from the linked Cloud Mirror workspace down into local Desktop SQLite."""
    if get_settings().environment == "production":
        raise HTTPException(status_code=403, detail="Desktop cloud relay is disabled on cloud hosts")
    cid = await _authorize_company(company_id, x_algorise_key, write=True)
    cloud_base = _normalize_cloud_mirror_base(req.cloud_api_base)
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                f"{cloud_base}/accounting/companies/{urllib.parse.quote(req.cloud_company_id, safe='')}/vault/snapshot",
                headers={"X-Algorise-Key": req.cloud_api_key},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Cloud host unreachable: {exc}") from exc
    try:
        snap = resp.json()
    except ValueError:
        snap = {"detail": resp.text[:250]}
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=snap.get("detail") or f"Cloud pull failed ({resp.status_code})")
    restored = restore_company_snapshot(accounting_store, cid, snap, actor="cloud_mirror_pull")
    return {
        "status": "PULLED_FROM_CLOUD",
        "local_company_id": cid,
        "cloud_company_id": req.cloud_company_id,
        "cloud_api_base": cloud_base,
        **restored,
    }


@router.post("/companies/{company_id}/vault/sync-push")
async def push_vault_sync(
    company_id: str,
    req: VaultSyncPushRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key)
    _enforce_entitlement(cid, "cloud_vault")
    try:
        return push_encrypted_vault_blob(
            store=accounting_store,
            company_id=cid,
            envelope_b64=req.envelope_b64,
            device_id=req.device_id,
            expected_min_version=req.expected_min_version,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/companies/{company_id}/vault/sync-pull")
async def pull_vault_sync(company_id: str, x_algorise_key: Optional[str] = Header(default=None)):
    cid = await _authorize_company(company_id, x_algorise_key)
    return pull_encrypted_vault_blob(accounting_store, cid)


@router.get("/companies/{company_id}/vault/history")
async def get_vault_backup_history(company_id: str, x_algorise_key: Optional[str] = Header(default=None)):
    cid = await _authorize_company(company_id, x_algorise_key)
    return {"company_id": cid, "history": list_backup_history(accounting_store, cid)}


@router.post("/companies/{company_id}/vault/gmail-smtp-backup")
async def send_encrypted_gmail_smtp_backup(
    company_id: str,
    req: GmailSMTPBackupRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key)
    _enforce_entitlement(cid, "cloud_vault")
    try:
        envelope, comp_name = _resolve_backup_envelope(cid, req.passphrase, req.envelope_b64)
        fname = f"{cid}-booksos-vault.algobook"
        res = GmailVaultDispatcher.dispatch_via_smtp(
            envelope_bytes=envelope,
            file_name=fname,
            recipient_email=req.recipient_email,
            sender_email=req.sender_email or req.recipient_email,
            gmail_app_password=req.gmail_app_password,
            company_name=comp_name,
        )
        record_backup_event(accounting_store, cid, "GMAIL_SMTP", req.recipient_email, envelope, res["status"])
        return res
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Gmail SMTP dispatch error: {exc}") from exc


@router.post("/vault/google-oauth-url")
async def create_google_vault_oauth_url(req: GoogleOAuthUrlRequest):
    try:
        return GoogleFreeVaultClient.build_oauth_authorize_url(
            client_id=req.client_id,
            redirect_uri=req.redirect_uri,
            include_sheets_opt_in=req.include_sheets_opt_in,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/companies/{company_id}/vault/google-cloud-backup")
async def dispatch_google_oauth_cloud_backup(
    company_id: str,
    req: GoogleCloudBackupRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key)
    _enforce_entitlement(cid, "cloud_vault")
    try:
        envelope, comp_name = _resolve_backup_envelope(cid, req.passphrase, req.envelope_b64)
        fname = f"{cid}-booksos-vault.algobook"
        results: Dict[str, Any] = {"company_id": cid, "format": "ALGBK01", "targets": {}}

        if req.upload_to_drive:
            drv = await GoogleFreeVaultClient.upload_to_google_drive(req.access_token, envelope, fname)
            record_backup_event(accounting_store, cid, "GOOGLE_DRIVE", fname, envelope, drv["status"])
            results["targets"]["google_drive"] = drv

        if req.insert_into_gmail:
            if not req.user_email:
                raise AccountingError("user_email is required when insert_into_gmail=True")
            gml = await GmailVaultDispatcher.insert_via_gmail_api(
                req.access_token, envelope, fname, req.user_email, comp_name
            )
            record_backup_event(accounting_store, cid, "GMAIL_OAUTH", req.user_email, envelope, gml["status"])
            results["targets"]["gmail"] = gml

        if req.sync_optin_sheets:
            tb = accounting_store.get_trial_balance(cid)
            rows = [["Ledger", "Group", "Debit", "Credit"]] + [
                [r["ledger_name"], r["parent_group"], r["closing_debit"], r["closing_credit"]] for r in tb["ledgers"]
            ]
            sh = await GoogleFreeVaultClient.sync_optin_google_sheet(
                req.access_token,
                req.spreadsheet_id or "",
                rows,
                opt_in_confirmed=True,
            )
            results["targets"]["google_sheets"] = sh

        return results
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ============================================================================
# COMMERCIAL SAAS: WORKSPACE AUTH, INVENTORY, PRINT INVOICE, UPI LICENSING
# ============================================================================

class WorkspaceRegisterRequest(BaseModel):
    business_name: str = Field(..., min_length=2, max_length=128)
    owner_name: str = Field("", max_length=128)
    email: str = Field(..., min_length=5, max_length=160)
    pin: str = Field(..., min_length=4, max_length=64)
    phone: str = Field("", max_length=24)
    gstin: str = Field("", max_length=15)
    state_code: str = Field("24", min_length=2, max_length=2)
    ca_partner_id: str = Field("", max_length=64)


class WorkspaceLoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=160)
    pin: str = Field(..., min_length=4, max_length=64)


class WorkspaceBranchRequest(BaseModel):
    business_name: str = Field(..., min_length=2, max_length=128)
    gstin: str = Field("", max_length=15)
    state_code: str = Field("24", min_length=2, max_length=2)


class CompanySettingsRequest(BaseModel):
    business_name: Optional[str] = Field(None, max_length=128)
    gstin: Optional[str] = Field(None, max_length=15)
    upi_vpa: Optional[str] = Field(None, max_length=96)
    invoice_prefix: Optional[str] = Field(None, max_length=24)
    bank_details: Optional[Dict[str, str]] = None


class StockItemRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    hsn_code: str = Field("", max_length=8)
    gst_rate: float = Field(5.0, ge=0, le=28)
    base_unit: str = Field("Nos", max_length=24)
    stock_group: str = Field("Primary", max_length=64)
    selling_rate: float = Field(0.0, ge=0)
    purchase_rate: float = Field(0.0, ge=0)
    opening_qty: float = Field(0.0, ge=0)
    opening_value: float = Field(0.0, ge=0)
    godown: str = Field("Main Location", max_length=64)
    barcode: str = Field("", max_length=64)


class ItemizedInvoiceLine(BaseModel):
    item_name: str = Field(..., min_length=1, max_length=128)
    hsn_code: str = Field("", max_length=8)
    qty: float = Field(..., gt=0)
    unit: str = Field("Nos", max_length=24)
    rate: float = Field(..., gt=0)
    discount_pct: float = Field(0.0, ge=0, le=100)
    gst_rate: float = Field(5.0, ge=0, le=28)


class ItemizedInvoiceRequest(BaseModel):
    voucher_type: str = Field("SALES", max_length=16)
    party_name: str = Field(..., min_length=1, max_length=128)
    voucher_date: Optional[str] = None
    voucher_no: Optional[str] = None
    party_gstin: str = Field("", max_length=15)
    party_state_code: Optional[str] = None
    narration: str = Field("", max_length=512)
    extra_charges: float = Field(0.0, ge=0)
    extra_charges_label: str = Field("Shipping & Packing Charges", max_length=64)
    auto_round_off: bool = False
    actor: str = Field("accountant", max_length=64)
    items: List[ItemizedInvoiceLine]


class LicenseOrderCreateRequest(BaseModel):
    plan_tier: str = Field("GROWTH", max_length=24)
    payment_method: str = Field("UPI_MANUAL", max_length=32)
    ca_partner_id: str = Field("", max_length=64)


class LicenseUtrSubmitRequest(BaseModel):
    utr_reference: str = Field(..., min_length=6, max_length=64)
    payer_upi: str = Field("", max_length=96)


class AdminOrderActivateRequest(BaseModel):
    actor: str = Field("founder_admin", max_length=64)
    ca_partner_id: Optional[str] = Field(None, max_length=64)


class WorkspaceVerifyPinRequest(BaseModel):
    pin: str = Field(..., min_length=1, max_length=64)


class WorkspaceChangePinRequest(BaseModel):
    current_pin: str = Field(..., min_length=4, max_length=64)
    new_pin: str = Field(..., min_length=4, max_length=64)


class AdminResetPinRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=160)
    new_pin: str = Field(..., min_length=4, max_length=64)


@router.get("/plans")
async def get_commercial_plans():
    return {"plans": PLAN_CATALOG}


@router.post("/workspace/register")
async def register_books_workspace(req: WorkspaceRegisterRequest):
    try:
        return register_business_workspace(
            store=accounting_store,
            business_name=req.business_name,
            owner_name=req.owner_name,
            email=req.email,
            pin=req.pin,
            phone=req.phone,
            gstin=req.gstin,
            state_code=req.state_code,
            ca_partner_id=req.ca_partner_id,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/workspace/login")
async def login_books_workspace(req: WorkspaceLoginRequest):
    try:
        return login_business_workspace(accounting_store, req.email, req.pin)
    except AccountingError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@router.post("/workspace/companies")
async def add_workspace_branch(
    req: WorkspaceBranchRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    if not x_algorise_key:
        raise HTTPException(status_code=401, detail="Missing X-Algorise-Key header")
    try:
        return create_additional_company(
            store=accounting_store,
            raw_session_key=x_algorise_key,
            business_name=req.business_name,
            gstin=req.gstin,
            state_code=req.state_code,
        )
    except AccountingError as exc:
        msg = str(exc)
        status = 402 if "Upgrade" in msg else 400
        raise HTTPException(status_code=status, detail=msg) from exc


@router.get("/companies/{company_id}/bootstrap")
async def bootstrap_company_workspace(company_id: str, x_algorise_key: Optional[str] = Header(default=None)):
    cid = await _authorize_company(company_id, x_algorise_key)
    return get_company_bootstrap(accounting_store, cid)


@router.put("/companies/{company_id}/settings")
async def save_company_billing_settings(
    company_id: str,
    req: CompanySettingsRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key, write=True)
    try:
        return update_business_settings(
            store=accounting_store,
            company_id=cid,
            business_name=req.business_name,
            gstin=req.gstin,
            upi_vpa=req.upi_vpa,
            invoice_prefix=req.invoice_prefix,
            bank_details=req.bank_details,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/companies/{company_id}/stock-items")
async def list_company_stock_items(company_id: str, x_algorise_key: Optional[str] = Header(default=None)):
    cid = await _authorize_company(company_id, x_algorise_key)
    return {"company_id": cid, "stock_items": list_stock_items_live(accounting_store, cid)}


@router.post("/companies/{company_id}/stock-items")
async def create_or_update_stock_item(
    company_id: str,
    req: StockItemRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key, write=True)
    try:
        return upsert_stock_item(
            store=accounting_store,
            company_id=cid,
            name=req.name,
            hsn_code=req.hsn_code,
            gst_rate=req.gst_rate,
            base_unit=req.base_unit,
            stock_group=req.stock_group,
            selling_rate=req.selling_rate,
            purchase_rate=req.purchase_rate,
            opening_qty=req.opening_qty,
            opening_value=req.opening_value,
            godown=req.godown,
            barcode=req.barcode,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/companies/{company_id}/invoices/itemized")
async def post_itemized_gst_invoice(
    company_id: str,
    req: ItemizedInvoiceRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key, write=True)
    try:
        return post_itemized_voucher(
            store=accounting_store,
            company_id=cid,
            voucher_type=req.voucher_type,
            party_name=req.party_name,
            items=[i.model_dump() for i in req.items],
            voucher_date=req.voucher_date,
            voucher_no=req.voucher_no,
            party_gstin=req.party_gstin,
            party_state_code=req.party_state_code,
            narration=req.narration,
            actor=req.actor,
            extra_charges=req.extra_charges,
            extra_charges_label=req.extra_charges_label,
            auto_round_off=req.auto_round_off,
        )
    except AccountingError as exc:
        msg = str(exc)
        status = 402 if "Upgrade" in msg else 400
        raise HTTPException(status_code=status, detail=msg) from exc


@router.get("/companies/{company_id}/vouchers/{voucher_id}/print")
async def get_voucher_print_invoice(
    company_id: str,
    voucher_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key)
    try:
        return get_printable_invoice_payload(accounting_store, cid, voucher_id)
    except AccountingError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/companies/{company_id}/party-statement")
async def get_party_khata_statement(
    company_id: str,
    ledger_name: str,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key)
    try:
        return get_party_statement(accounting_store, cid, ledger_name)
    except AccountingError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/companies/{company_id}/billing/orders")
async def get_company_license_orders(company_id: str, x_algorise_key: Optional[str] = Header(default=None)):
    cid = await _authorize_company(company_id, x_algorise_key)
    return {"company_id": cid, "orders": list_company_orders(accounting_store, cid)}


@router.post("/companies/{company_id}/billing/orders")
async def create_company_license_order(
    company_id: str,
    req: LicenseOrderCreateRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key)
    try:
        return create_license_order(
            store=accounting_store,
            company_id=cid,
            plan_tier=req.plan_tier,
            payment_method=req.payment_method,
            ca_partner_id=req.ca_partner_id,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/companies/{company_id}/billing/orders/{order_id}/utr")
async def submit_company_order_utr(
    company_id: str,
    order_id: str,
    req: LicenseUtrSubmitRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key)
    try:
        return submit_payment_utr(
            store=accounting_store,
            company_id=cid,
            order_id=order_id,
            utr_reference=req.utr_reference,
            payer_upi=req.payer_upi,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/admin/billing/orders")
async def list_founder_billing_orders(
    status: Optional[str] = None,
    x_admin_key: Optional[str] = Header(default=None),
):
    verify_admin_key(x_admin_key, _settings.admin_secret)
    return list_admin_orders(accounting_store, status_filter=status)


@router.post("/admin/billing/orders/{order_id}/activate")
async def activate_founder_billing_order(
    order_id: str,
    req: AdminOrderActivateRequest,
    x_admin_key: Optional[str] = Header(default=None),
):
    verify_admin_key(x_admin_key, _settings.admin_secret)
    try:
        return activate_license_order(
            store=accounting_store,
            order_id=order_id,
            actor=req.actor,
            ca_id_override=req.ca_partner_id,
        )
    except AccountingError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/companies/{company_id}/verify-pin")
async def verify_company_security_pin(
    company_id: str,
    req: WorkspaceVerifyPinRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key)
    if not verify_workspace_pin(accounting_store, cid, req.pin):
        raise HTTPException(status_code=401, detail="Incorrect workspace security PIN")
    return {"verified": True, "company_id": cid}


@router.post("/companies/{company_id}/change-pin")
async def change_company_security_pin(
    company_id: str,
    req: WorkspaceChangePinRequest,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key)
    try:
        return change_workspace_pin(accounting_store, cid, req.current_pin, req.new_pin)
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/admin/workspace/reset-pin")
async def admin_reset_merchant_pin(
    req: AdminResetPinRequest,
    x_admin_key: Optional[str] = Header(default=None),
):
    verify_admin_key(x_admin_key, _settings.admin_secret)
    try:
        return reset_workspace_pin_admin(accounting_store, req.email, req.new_pin)
    except AccountingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/companies/{company_id}/gstr-export")
async def export_company_gstr_json(
    company_id: str,
    x_algorise_key: Optional[str] = Header(default=None),
):
    cid = await _authorize_company(company_id, x_algorise_key)
    return generate_gstr1_gstr3b_json(accounting_store, cid)
