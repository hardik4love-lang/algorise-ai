"""
Algorise FieldCRM — Multi-User Field Service, Complaint & GPS Operations Engine.

Mounted onto engine.main at /api/v1/field/* with SQLite WAL persistence
(respecting ALGORISE_DATA_DIR for Render persistent disks).
Supports:
- 14-status service & complaint lifecycle with SLA pause/recalculation
- Multi-user workspace & technician PIN sessions + RBAC + login rate limiting
- Itemized spare parts / labor estimates + PeopleOS godown stock lookup
- Per-ticket technician GPS check-in, closure OTP, digital signature & CSAT
- Self-service Customer Tracking & Quote Approval portal (tracking_token)
- 1-click GST Sales Invoice push into Algorise BooksOS
- Full CRUD for Complaints, Service Products/AMC, Field Reps & B2B Leads
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from engine.client_auth import verify_admin_key
from engine.config import get_settings
from engine.logging import get_logger
from engine.security import rate_limiter, verify_api_key

logger = get_logger("algorise.field_crm")
router = APIRouter(prefix="/api/v1/field", tags=["FieldCRM & Live Location"])

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("ALGORISE_DATA_DIR", str(ROOT_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
FIELD_DB_PATH = DATA_DIR / "field_crm.db"

TWOPLACES = Decimal("0.01")
HUNDRED = Decimal("100.00")
WORKSPACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{2,64}$")
SESSION_TTL_DAYS = 30

VALID_STAGES = ("NEW", "QUALIFIED", "VISIT_SCHEDULED", "PROPOSAL_SENT", "WON", "LOST")
VALID_EVENTS = ("PUNCH_IN", "GPS_PING", "CLIENT_VISIT", "PUNCH_OUT")
STAGE_WEIGHTS: Dict[str, Decimal] = {
    "NEW": Decimal("0.15"),
    "QUALIFIED": Decimal("0.35"),
    "VISIT_SCHEDULED": Decimal("0.55"),
    "PROPOSAL_SENT": Decimal("0.80"),
    "WON": Decimal("1.00"),
    "LOST": Decimal("0.00"),
}
TA_DA_RATE_INR_PER_KM = Decimal("8.50")

VALID_COMPLAINT_STATUSES = (
    "SERVICE_PRODUCT",
    "VISIT",
    "TROUBLESHOOT_ONLINE",
    "OFFLINE_TROUBLESHOOT",
    "PENDING",
    "RESOLVED",
    "PICKUP",
    "OUTSIDE_REPAIR",
    "REPLACEMENT",
    "QUOTATION_GIVEN",
    "CANCELED",
    "IN_SERVICE",
    "NEW_INSTALLATION",
    "DELIVERY",
)
TERMINAL_COMPLAINT_STATUSES = {"RESOLVED", "CANCELED"}
PAUSED_COMPLAINT_STATUSES = {"PENDING", "OUTSIDE_REPAIR", "QUOTATION_GIVEN"}
VALID_PRIORITIES = ("CRITICAL", "HIGH", "NORMAL", "LOW")
PRIORITY_SLA_HOURS = {"CRITICAL": 4, "HIGH": 12, "NORMAL": 24, "LOW": 48}
PRIORITY_RANK = {"CRITICAL": 0, "HIGH": 1, "NORMAL": 2, "LOW": 3}
VALID_AMC_STATUSES = ("ACTIVE_AMC", "IN_WARRANTY", "OUT_OF_WARRANTY", "EXPIRED")
VALID_BILLING_TYPES = ("PAID_REPAIR", "ACTIVE_AMC", "IN_WARRANTY", "GOODWILL")
VALID_TEAM_ROLES = ("ADMIN", "OFFICE", "ENGINEER")
VALID_PM_FREQUENCIES = ("NONE", "MONTHLY", "QUARTERLY", "SEMI_ANNUAL", "ANNUAL")
PM_FREQUENCY_MONTHS: Dict[str, int] = {
    "MONTHLY": 1,
    "QUARTERLY": 3,
    "SEMI_ANNUAL": 6,
    "ANNUAL": 12,
}
VALID_PAYMENT_STATUSES = ("UNPAID", "PARTIAL", "PAID")
VALID_PAYMENT_MODES = ("", "UPI", "CASH", "NEFT", "CARD", "CHEQUE")
VALID_ATTACHMENT_TAGS = ("BEFORE", "AFTER", "SERIAL_PLATE", "CHALLAN", "PAYMENT_PROOF", "OTHER")
VALID_VISIT_ACTIONS = ("EN_ROUTE", "CHECK_IN", "CHECK_OUT", "COMPLETE")
IMAGE_DATA_URL_RE = re.compile(r"^data:image/(?:jpeg|jpg|png|webp);base64,[A-Za-z0-9+/=\s]+$", re.IGNORECASE)
VALID_CUSTOM_OPTION_GROUPS = (
    "COMPLAINT_STATUS",
    "DEVICE_CATEGORY",
    "ROOT_CAUSE",
    "PAYMENT_MODE",
    "FAULT_PRESET",
    "SERVICE_CATEGORY",
)
VALID_PRESENCE_STATES = ("ONLINE", "AT_DESK", "ON_DUTY", "EN_ROUTE", "ON_JOB", "BUSY", "BREAK", "OFFLINE")
TECH_PATCH_ALLOWED_FIELDS = {
    "workspace_id",
    "status",
    "resolution_notes",
    "completion_remarks",
    "customer_closure_notes",
    "service_category",
    "device_category",
    "root_cause",
    "signature_data",
    "vendor_or_courier",
    "payment_status",
    "payment_mode",
    "paid_amount_inr",
    "payment_ref",
    "checklist_json",
    "signed_by_name",
    "actor_name",
    "history_note",
    "expected_version",
}
VALID_ROOT_CAUSES = (
    "",
    "HARDWARE_FAULT",
    "SOFTWARE_CONFIG",
    "POWER_SUPPLY",
    "NETWORK_CONNECTIVITY",
    "USER_TRAINING",
    "WARRANTY_DEFECT",
    "WEAR_AND_TEAR",
    "PREVENTIVE_PM",
    "OTHER",
)

STATUS_ALIASES: Dict[str, str] = {
    "ALL": "PENDING",
    "SERVICE PRODUCT": "SERVICE_PRODUCT",
    "VISIT": "VISIT",
    "TROUBLESHOOT ONLINE": "TROUBLESHOOT_ONLINE",
    "OFFLINE TROUBLESHOOT": "OFFLINE_TROUBLESHOOT",
    "PENDING": "PENDING",
    "RESOLVED": "RESOLVED",
    "PICKUP": "PICKUP",
    "OUTSIDE REPAIR": "OUTSIDE_REPAIR",
    "REPLACEMENT": "REPLACEMENT",
    "QUOTATION GIVEN": "QUOTATION_GIVEN",
    "CANCELED": "CANCELED",
    "CANCELLED": "CANCELED",
    "IN SERVICE": "IN_SERVICE",
    "NEW INSTALLATION": "NEW_INSTALLATION",
    "DELIVERY": "DELIVERY",
}


def _normalize_option_code(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", (raw or "").strip().upper()).strip("_")
    return cleaned[:40]


def _normalize_complaint_status(raw: str) -> str:
    cleaned = re.sub(r"[\s_-]+", " ", (raw or "").strip().upper())
    mapped = STATUS_ALIASES.get(cleaned) or cleaned.replace(" ", "_")
    if mapped not in VALID_COMPLAINT_STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of {VALID_COMPLAINT_STATUSES}")
    return mapped


def _get_ws_custom_options(
    conn: sqlite3.Connection,
    workspace_id: str,
    group: str = "",
) -> List[Dict[str, Any]]:
    if group:
        rows = conn.execute(
            """
            SELECT * FROM field_custom_options
            WHERE workspace_id = ? AND option_group = ? AND is_active = 1
            ORDER BY sort_order ASC, created_at ASC
            """,
            (workspace_id, group),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT * FROM field_custom_options
            WHERE workspace_id = ? AND is_active = 1
            ORDER BY option_group ASC, sort_order ASC, created_at ASC
            """,
            (workspace_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def _normalize_complaint_status_ws(conn: sqlite3.Connection, workspace_id: str, raw: str) -> str:
    cleaned = re.sub(r"[\s_-]+", " ", (raw or "").strip().upper())
    mapped = STATUS_ALIASES.get(cleaned) or cleaned.replace(" ", "_")
    if mapped in VALID_COMPLAINT_STATUSES:
        return mapped
    custom_code = _normalize_option_code(raw)
    if custom_code:
        row = conn.execute(
            """
            SELECT option_code FROM field_custom_options
            WHERE workspace_id = ? AND option_group IN ('COMPLAINT_STATUS', 'SERVICE_CATEGORY')
              AND option_code = ? AND is_active = 1
            LIMIT 1
            """,
            (workspace_id, custom_code),
        ).fetchone()
        if row:
            return str(row["option_code"]).upper()
    raise HTTPException(
        status_code=400,
        detail=f"status '{raw}' is not valid; choose a built-in stage or create it via + Custom",
    )


def _validate_root_cause_ws(conn: sqlite3.Connection, workspace_id: str, raw: str) -> str:
    val = (raw or "").strip().upper()
    if val in VALID_ROOT_CAUSES:
        return val
    custom_code = _normalize_option_code(raw)
    if custom_code:
        row = conn.execute(
            "SELECT option_code FROM field_custom_options WHERE workspace_id = ? AND option_group = 'ROOT_CAUSE' AND option_code = ? AND is_active = 1 LIMIT 1",
            (workspace_id, custom_code),
        ).fetchone()
        if row:
            return str(row["option_code"]).upper()
    raise HTTPException(status_code=400, detail=f"root_cause '{raw}' is not recognized; add via + Custom first")


def _validate_payment_mode_ws(conn: sqlite3.Connection, workspace_id: str, raw: str) -> str:
    val = (raw or "").strip().upper()
    if val in VALID_PAYMENT_MODES:
        return val
    custom_code = _normalize_option_code(raw)
    if custom_code:
        row = conn.execute(
            "SELECT option_code FROM field_custom_options WHERE workspace_id = ? AND option_group = 'PAYMENT_MODE' AND option_code = ? AND is_active = 1 LIMIT 1",
            (workspace_id, custom_code),
        ).fetchone()
        if row:
            return str(row["option_code"]).upper()
    raise HTTPException(status_code=400, detail=f"payment_mode '{raw}' is not recognized; add via + Custom first")


def _normalize_phone_digits(raw: str) -> str:
    digits = re.sub(r"\D+", "", raw or "")
    return digits[-10:] if len(digits) >= 10 else digits


def _normalize_wa_phone(raw: str) -> str:
    digits = re.sub(r"\D+", "", raw or "").lstrip("0")
    if len(digits) == 10:
        return f"91{digits}"
    return digits if len(digits) >= 10 else ""


def _validate_image_data_url(raw: str, label: str = "image") -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    if not IMAGE_DATA_URL_RE.match(val):
        raise HTTPException(
            status_code=400,
            detail=f"Only base64 JPEG, PNG, or WebP images are supported for {label}",
        )
    return val


def _apply_sla_transition(
    cur: sqlite3.Row,
    old_status: str,
    new_status: str,
    now_dt: datetime,
    sla_cfg: Dict[str, Any],
    new_prio: Optional[str] = None,
) -> Tuple[str, str, int]:
    """Unified SLA pause/resume & priority recalculation across all mutation endpoints."""
    paused_minutes = int(cur["sla_paused_minutes"] or 0)
    sla_paused_at = str(cur["sla_paused_at"] or "")
    sla_due_at = str(cur["sla_due_at"] or "")
    now_iso = now_dt.isoformat()

    if old_status in PAUSED_COMPLAINT_STATUSES and new_status not in PAUSED_COMPLAINT_STATUSES:
        p_dt = _parse_iso(sla_paused_at)
        if p_dt:
            extra_min = max(0, int((now_dt - p_dt).total_seconds() // 60))
            paused_minutes += extra_min
            due_dt = _parse_iso(sla_due_at)
            if due_dt:
                sla_due_at = (due_dt + timedelta(minutes=extra_min)).isoformat()
        sla_paused_at = ""
    elif old_status not in PAUSED_COMPLAINT_STATUSES and new_status in PAUSED_COMPLAINT_STATUSES:
        sla_paused_at = now_iso

    eff_prio = new_prio or str(cur["priority"] or "NORMAL")
    if new_prio is not None and new_prio != cur["priority"] and new_status not in TERMINAL_COMPLAINT_STATUSES:
        created_dt = _parse_iso(str(cur["created_at"] or "")) or now_dt
        sla_due_at = _compute_sla_due_at(eff_prio, created_dt, paused_minutes=paused_minutes, **sla_cfg)
    return sla_due_at, sla_paused_at, paused_minutes


def _parse_iso(ts: str) -> Optional[datetime]:
    raw = (ts or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _compute_sla_due_at(
    priority: str,
    base_dt: datetime,
    sla_hours: Optional[int] = None,
    paused_minutes: int = 0,
    work_start_hour: int = 9,
    work_end_hour: int = 19,
    work_days: str = "0,1,2,3,4,5",
    tz_offset_min: int = 330,
) -> str:
    """Calculate SLA due timestamp respecting configured workspace business hours & days."""
    hrs = sla_hours if sla_hours is not None else PRIORITY_SLA_HOURS.get(priority, 24)
    total_mins = max(1, int(round(hrs * 60))) + max(0, int(paused_minutes))
    allowed_days = {
        int(d.strip())
        for d in (work_days or "").split(",")
        if d.strip().isdigit() and 0 <= int(d.strip()) <= 6
    }
    w_start = max(0, min(23, int(work_start_hour)))
    w_end = max(1, min(24, int(work_end_hour)))
    if not allowed_days or w_end <= w_start or (w_start == 0 and w_end == 24 and len(allowed_days) == 7):
        return (base_dt + timedelta(hours=hrs, minutes=max(0, int(paused_minutes)))).isoformat()

    tz = timezone(timedelta(minutes=int(tz_offset_min)))
    cur = (base_dt if base_dt.tzinfo else base_dt.replace(tzinfo=timezone.utc)).astimezone(tz)
    remaining = total_mins
    for _ in range(90):
        if cur.weekday() in allowed_days:
            day_start = cur.replace(hour=w_start, minute=0, second=0, microsecond=0)
            if w_end >= 24:
                day_end = cur.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
            else:
                day_end = cur.replace(hour=w_end, minute=0, second=0, microsecond=0)
            if cur < day_start:
                cur = day_start
            if cur < day_end:
                avail_mins = int((day_end - cur).total_seconds() // 60)
                if avail_mins >= remaining:
                    return (cur + timedelta(minutes=remaining)).astimezone(timezone.utc).isoformat()
                remaining -= avail_mins
        cur = (cur.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).replace(hour=w_start)
    return (base_dt + timedelta(minutes=total_mins)).isoformat()


def _get_ws_sla_params(conn: sqlite3.Connection, workspace_id: str) -> Dict[str, Any]:
    row = conn.execute(
        "SELECT work_start_hour, work_end_hour, work_days, tz_offset_min FROM field_workspaces WHERE workspace_id = ?",
        (workspace_id,),
    ).fetchone()
    if not row:
        return {"work_start_hour": 9, "work_end_hour": 19, "work_days": "0,1,2,3,4,5", "tz_offset_min": 330}
    return {
        "work_start_hour": int(row["work_start_hour"] if row["work_start_hour"] is not None else 9),
        "work_end_hour": int(row["work_end_hour"] if row["work_end_hour"] is not None else 19),
        "work_days": str(row["work_days"] or "0,1,2,3,4,5"),
        "tz_offset_min": int(row["tz_offset_min"] if row["tz_offset_min"] is not None else 330),
    }


def _normalize_schedule_start(raw: str) -> str:
    txt = (raw or "").strip()
    if not txt:
        return ""
    cleaned = txt.replace(" ", "T")[:16]
    if re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$", cleaned):
        try:
            datetime.fromisoformat(cleaned)
            return cleaned
        except ValueError:
            pass
    raise HTTPException(status_code=400, detail="scheduled_start_at must match YYYY-MM-DDTHH:MM")


def _format_schedule_label(slot_iso: str) -> str:
    if not slot_iso:
        return ""
    try:
        dt = datetime.fromisoformat(slot_iso[:16])
        return dt.strftime("%d %b %H:%M")
    except Exception:
        return slot_iso


def _add_months_iso(date_str: str, months: int) -> str:
    base_d = datetime.now(timezone.utc).date()
    raw = (date_str or "").strip()[:10]
    if raw:
        try:
            base_d = datetime.fromisoformat(raw).date()
        except ValueError:
            pass
    m_idx = (base_d.month - 1) + months
    yr = base_d.year + (m_idx // 12)
    mo = (m_idx % 12) + 1
    max_day = [31, 29 if yr % 4 == 0 and (yr % 100 != 0 or yr % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][mo - 1]
    return base_d.replace(year=yr, month=mo, day=min(base_d.day, max_day)).isoformat()


def _find_matching_asset(
    conn: sqlite3.Connection,
    workspace_id: str,
    serial_no: str,
    customer_phone: str,
    customer_name: str,
    product_name: str,
) -> Optional[Dict[str, Any]]:
    """Detect Warranty/AMC coverage by serial number or customer+product/brand match."""
    ser = (serial_no or "").strip().lower()
    if len(ser) >= 3:
        row = conn.execute(
            "SELECT * FROM field_service_products WHERE workspace_id = ? AND LOWER(TRIM(serial_no)) = ? LIMIT 1",
            (workspace_id, ser),
        ).fetchone()
        if row:
            return dict(row)
    ph = _normalize_phone_digits(customer_phone)
    cname = (customer_name or "").strip().lower()
    prod = (product_name or "").strip().lower()
    if len(ph) >= 8 or len(cname) >= 3:
        rows = conn.execute(
            "SELECT * FROM field_service_products WHERE workspace_id = ? ORDER BY updated_at DESC",
            (workspace_id,),
        ).fetchall()
        for r in rows:
            ph_match = len(ph) >= 8 and _normalize_phone_digits(str(r["customer_phone"] or "")) == ph
            cname_match = len(cname) >= 3 and cname in str(r["customer_name"] or "").strip().lower()
            if not (ph_match or cname_match):
                continue
            pname = str(r["product_name"] or "").strip().lower()
            bmodel = str(r["brand_model"] or "").strip().lower()
            if not prod:
                return dict(r)
            if (pname and (prod in pname or pname in prod)) or (bmodel and (prod in bmodel or bmodel in prod)):
                return dict(r)
    return None


def _asset_coverage_info(asset: Optional[Dict[str, Any]], now_dt: datetime) -> Tuple[str, str]:
    if not asset:
        return "PAID_REPAIR", "No active AMC or factory warranty matched"
    st = str(asset.get("amc_status") or "").upper()
    exp_days = _asset_expiry_bucket(str(asset.get("expiry_date") or ""), now_dt)
    is_expired = exp_days is not None and exp_days < 0
    if is_expired or st in ("EXPIRED", "OUT_OF_WARRANTY"):
        return "PAID_REPAIR", f"Matched asset {asset['serial_no']} ({st}, expired {asset.get('expiry_date') or 'N/A'}) — Billable"
    if st == "ACTIVE_AMC":
        return "ACTIVE_AMC", f"Covered by Active AMC ({asset['serial_no']}, valid till {asset.get('expiry_date') or 'Active'})"
    if st == "IN_WARRANTY":
        return "IN_WARRANTY", f"Under Factory Warranty ({asset['serial_no']}, valid till {asset.get('expiry_date') or 'Active'})"
    return "PAID_REPAIR", f"Matched asset {asset['serial_no']} ({st})"


def _find_schedule_conflicts(
    conn: sqlite3.Connection,
    workspace_id: str,
    rep_code: str,
    slot_start_iso: str,
    duration_min: int = 60,
    exclude_cid: str = "",
) -> List[Dict[str, Any]]:
    if not rep_code or not slot_start_iso:
        return []
    try:
        s1 = datetime.fromisoformat(slot_start_iso[:16])
    except ValueError:
        return []
    e1 = s1 + timedelta(minutes=max(15, int(duration_min or 60)))
    rows = conn.execute(
        """
        SELECT complaint_id, ticket_no, customer_name, scheduled_start_at, scheduled_duration_min
        FROM field_complaints
        WHERE workspace_id = ? AND assigned_rep_code = ? AND COALESCE(archived_at, '') = ''
          AND status NOT IN ('RESOLVED', 'CANCELED') AND COALESCE(scheduled_start_at, '') != ''
        """,
        (workspace_id, rep_code),
    ).fetchall()
    conflicts: List[Dict[str, Any]] = []
    for r in rows:
        if exclude_cid and r["complaint_id"] == exclude_cid:
            continue
        try:
            s2 = datetime.fromisoformat(str(r["scheduled_start_at"])[:16])
        except ValueError:
            continue
        e2 = s2 + timedelta(minutes=max(15, int(r["scheduled_duration_min"] or 60)))
        if s1 < e2 and s2 < e1:
            conflicts.append({
                "complaint_id": r["complaint_id"],
                "ticket_no": r["ticket_no"],
                "customer_name": r["customer_name"],
                "scheduled_start_at": r["scheduled_start_at"],
            })
    return conflicts


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a)), 3)


def _hash_pin(pin: str, salt_hex: str) -> str:
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        pin.encode("utf-8"),
        bytes.fromhex(salt_hex),
        200_000,
    )
    return dk.hex()


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _validate_workspace_id(workspace_id: str) -> str:
    ws = (workspace_id or "").strip()
    if not WORKSPACE_ID_RE.match(ws):
        raise HTTPException(
            status_code=400,
            detail="Invalid workspace_id: use 2-64 alphanumeric, underscore, or hyphen characters",
        )
    return ws


def _dec2(val: Any) -> Decimal:
    return Decimal(str(val or "0")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def _connect() -> sqlite3.Connection:
    FIELD_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(FIELD_DB_PATH), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


def _init_field_db() -> None:
    """Create FieldCRM tables and apply idempotent schema migrations."""
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS field_workspaces (
                workspace_id TEXT PRIMARY KEY,
                company_name TEXT NOT NULL,
                operator_name TEXT NOT NULL,
                pin_salt TEXT NOT NULL,
                pin_hash TEXT NOT NULL,
                session_token_hash TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS field_sessions (
                token_hash TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                operator_name TEXT NOT NULL DEFAULT 'Operator',
                role TEXT NOT NULL DEFAULT 'OPERATOR',
                rep_code TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS field_reps (
                rep_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                rep_code TEXT NOT NULL,
                full_name TEXT NOT NULL,
                role_title TEXT NOT NULL,
                territory TEXT NOT NULL,
                phone TEXT DEFAULT '',
                duty_status TEXT NOT NULL DEFAULT 'OFF_DUTY',
                is_active INTEGER NOT NULL DEFAULT 1,
                pin_salt TEXT DEFAULT '',
                pin_hash TEXT DEFAULT '',
                last_lat REAL,
                last_lng REAL,
                last_accuracy_m REAL,
                last_label TEXT DEFAULT '',
                last_ping_at TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(workspace_id, rep_code)
            );

            CREATE TABLE IF NOT EXISTS field_attendance_pings (
                ping_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                rep_id TEXT NOT NULL,
                rep_code TEXT NOT NULL,
                rep_name TEXT NOT NULL,
                event_type TEXT NOT NULL,
                lat REAL NOT NULL,
                lng REAL NOT NULL,
                accuracy_m REAL NOT NULL DEFAULT 12.0,
                location_label TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                distance_from_prev_km REAL NOT NULL DEFAULT 0.0,
                speed_kmh REAL NOT NULL DEFAULT 0.0,
                verification_status TEXT NOT NULL DEFAULT 'VERIFIED_GPS',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS field_leads (
                lead_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                company_or_name TEXT NOT NULL,
                sector TEXT NOT NULL,
                city TEXT NOT NULL,
                estimated_value_inr TEXT NOT NULL DEFAULT '0.00',
                assigned_rep_code TEXT NOT NULL,
                assigned_rep_name TEXT NOT NULL,
                stage TEXT NOT NULL DEFAULT 'NEW',
                next_action TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS field_complaints (
                complaint_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                ticket_no TEXT NOT NULL,
                customer_name TEXT NOT NULL,
                customer_phone TEXT DEFAULT '',
                customer_address TEXT DEFAULT '',
                city TEXT DEFAULT 'Surat',
                product_name TEXT NOT NULL,
                serial_no TEXT DEFAULT '',
                issue_summary TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'PENDING',
                priority TEXT NOT NULL DEFAULT 'NORMAL',
                assigned_rep_code TEXT DEFAULT '',
                assigned_rep_name TEXT DEFAULT '',
                quotation_amount_inr TEXT NOT NULL DEFAULT '0.00',
                vendor_or_courier TEXT DEFAULT '',
                scheduled_at TEXT DEFAULT '',
                sla_due_at TEXT DEFAULT '',
                resolution_notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                resolved_at TEXT DEFAULT '',
                archived_at TEXT DEFAULT '',
                tracking_token TEXT DEFAULT '',
                root_cause TEXT DEFAULT '',
                signature_data TEXT DEFAULT '',
                closure_otp TEXT DEFAULT '',
                csat_score INTEGER NOT NULL DEFAULT 0,
                csat_comment TEXT DEFAULT '',
                quote_approved_at TEXT DEFAULT '',
                quote_approved_by TEXT DEFAULT '',
                books_voucher_id TEXT DEFAULT '',
                books_voucher_no TEXT DEFAULT '',
                sla_paused_at TEXT DEFAULT '',
                sla_paused_minutes INTEGER NOT NULL DEFAULT 0,
                customer_lat REAL,
                customer_lng REAL,
                checkin_at TEXT DEFAULT '',
                checkout_at TEXT DEFAULT '',
                checkin_ping_id TEXT DEFAULT '',
                checkout_ping_id TEXT DEFAULT '',
                merged_into_id TEXT DEFAULT '',
                UNIQUE(workspace_id, ticket_no)
            );

            CREATE TABLE IF NOT EXISTS field_complaint_items (
                item_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                complaint_id TEXT NOT NULL,
                item_name TEXT NOT NULL,
                sku TEXT DEFAULT '',
                qty TEXT NOT NULL DEFAULT '1.00',
                unit_rate_inr TEXT NOT NULL DEFAULT '0.00',
                gst_pct TEXT NOT NULL DEFAULT '18.00',
                line_total_inr TEXT NOT NULL DEFAULT '0.00',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS field_complaint_history (
                event_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                complaint_id TEXT NOT NULL,
                from_status TEXT DEFAULT '',
                to_status TEXT NOT NULL,
                actor_name TEXT DEFAULT 'System',
                note TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS field_complaint_attachments (
                attachment_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                complaint_id TEXT NOT NULL,
                tag TEXT NOT NULL DEFAULT 'BEFORE',
                filename TEXT DEFAULT '',
                data_url TEXT NOT NULL,
                uploaded_by TEXT DEFAULT 'Operator',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS field_service_products (
                asset_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                customer_name TEXT NOT NULL,
                customer_phone TEXT DEFAULT '',
                product_name TEXT NOT NULL,
                brand_model TEXT DEFAULT '',
                serial_no TEXT NOT NULL,
                amc_status TEXT NOT NULL DEFAULT 'IN_WARRANTY',
                expiry_date TEXT DEFAULT '',
                site_address TEXT DEFAULT '',
                amc_value_inr TEXT NOT NULL DEFAULT '0.00',
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS field_pricebook_items (
                pricebook_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                sku TEXT NOT NULL,
                item_name TEXT NOT NULL,
                category TEXT DEFAULT 'Spares',
                item_type TEXT DEFAULT 'PART',
                unit TEXT DEFAULT 'Nos',
                unit_rate_inr TEXT NOT NULL DEFAULT '0.00',
                gst_pct TEXT NOT NULL DEFAULT '18.00',
                hsn_sac TEXT DEFAULT '847330',
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(workspace_id, sku)
            );

            CREATE TABLE IF NOT EXISTS field_customers (
                customer_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                customer_key TEXT NOT NULL,
                customer_name TEXT NOT NULL,
                customer_phone TEXT DEFAULT '',
                customer_email TEXT DEFAULT '',
                customer_address TEXT DEFAULT '',
                city TEXT DEFAULT '',
                customer_gstin TEXT DEFAULT '',
                customer_state_code TEXT DEFAULT '24',
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(workspace_id, customer_key)
            );

            CREATE TABLE IF NOT EXISTS field_notification_logs (
                notif_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                complaint_id TEXT DEFAULT '',
                recipient_phone TEXT DEFAULT '',
                channel TEXT NOT NULL DEFAULT 'WHATSAPP_LINK',
                template_key TEXT NOT NULL,
                message_text TEXT NOT NULL,
                delivery_status TEXT NOT NULL DEFAULT 'LOGGED',
                actor_name TEXT DEFAULT 'System',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS field_team_members (
                member_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                user_code TEXT NOT NULL,
                full_name TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'OFFICE',
                role_title TEXT DEFAULT '',
                territory TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                rep_code TEXT DEFAULT '',
                pin_salt TEXT DEFAULT '',
                pin_hash TEXT DEFAULT '',
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(workspace_id, user_code)
            );

            CREATE INDEX IF NOT EXISTS idx_field_sessions_ws
                ON field_sessions(workspace_id);
            CREATE INDEX IF NOT EXISTS idx_field_team_ws
                ON field_team_members(workspace_id, role);
            CREATE INDEX IF NOT EXISTS idx_field_complaints_ws_status
                ON field_complaints(workspace_id, status);
            CREATE INDEX IF NOT EXISTS idx_field_history_cid
                ON field_complaint_history(complaint_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_field_items_cid
                ON field_complaint_items(complaint_id);
            CREATE INDEX IF NOT EXISTS idx_field_attach_cid
                ON field_complaint_attachments(complaint_id);
            CREATE INDEX IF NOT EXISTS idx_field_pricebook_ws
                ON field_pricebook_items(workspace_id);
            CREATE INDEX IF NOT EXISTS idx_field_customers_ws
                ON field_customers(workspace_id, customer_key);
            CREATE INDEX IF NOT EXISTS idx_field_notif_ws
                ON field_notification_logs(workspace_id, complaint_id);

            CREATE TABLE IF NOT EXISTS field_idempotency_keys (
                idem_key TEXT NOT NULL,
                workspace_id TEXT NOT NULL,
                endpoint TEXT NOT NULL,
                response_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (idem_key, workspace_id, endpoint)
            );

            CREATE TABLE IF NOT EXISTS field_custom_options (
                option_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                option_group TEXT NOT NULL,
                option_code TEXT NOT NULL,
                label TEXT NOT NULL,
                color_tone TEXT DEFAULT 'slate',
                sort_order INTEGER NOT NULL DEFAULT 100,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_by TEXT DEFAULT 'Operator',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(workspace_id, option_group, option_code)
            );

            CREATE TABLE IF NOT EXISTS field_sync_events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                entity_type TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                rep_code TEXT DEFAULT '',
                actor_name TEXT DEFAULT 'System',
                payload_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS field_login_failures (
                lock_key TEXT PRIMARY KEY,
                fail_count INTEGER NOT NULL DEFAULT 0,
                locked_until TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            );
            """
        )

        alter_statements = (
            "ALTER TABLE field_sessions ADD COLUMN user_code TEXT DEFAULT ''",
            "ALTER TABLE field_workspaces ADD COLUMN company_gstin TEXT DEFAULT ''",
            "ALTER TABLE field_workspaces ADD COLUMN company_address TEXT DEFAULT ''",
            "ALTER TABLE field_workspaces ADD COLUMN company_phone TEXT DEFAULT ''",
            "ALTER TABLE field_workspaces ADD COLUMN company_upi_vpa TEXT DEFAULT ''",
            "ALTER TABLE field_workspaces ADD COLUMN work_start_hour INTEGER NOT NULL DEFAULT 9",
            "ALTER TABLE field_workspaces ADD COLUMN work_end_hour INTEGER NOT NULL DEFAULT 19",
            "ALTER TABLE field_workspaces ADD COLUMN work_days TEXT DEFAULT '0,1,2,3,4,5'",
            "ALTER TABLE field_workspaces ADD COLUMN tz_offset_min INTEGER NOT NULL DEFAULT 330",
            "ALTER TABLE field_workspaces ADD COLUMN notify_telegram INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE field_workspaces ADD COLUMN invoice_prefix TEXT DEFAULT 'CRM'",
            "ALTER TABLE field_workspaces ADD COLUMN invoice_terms TEXT DEFAULT '1. Subject to local jurisdiction. 2. Spare parts carry OEM warranty.'",
            "ALTER TABLE field_attendance_pings ADD COLUMN speed_kmh REAL NOT NULL DEFAULT 0.0",
            "ALTER TABLE field_attendance_pings ADD COLUMN verification_status TEXT NOT NULL DEFAULT 'VERIFIED_GPS'",
            "ALTER TABLE field_reps ADD COLUMN phone TEXT DEFAULT ''",
            "ALTER TABLE field_reps ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1",
            "ALTER TABLE field_reps ADD COLUMN pin_salt TEXT DEFAULT ''",
            "ALTER TABLE field_reps ADD COLUMN pin_hash TEXT DEFAULT ''",
            "ALTER TABLE field_service_products ADD COLUMN site_address TEXT DEFAULT ''",
            "ALTER TABLE field_service_products ADD COLUMN amc_value_inr TEXT NOT NULL DEFAULT '0.00'",
            "ALTER TABLE field_service_products ADD COLUMN pm_frequency TEXT NOT NULL DEFAULT 'NONE'",
            "ALTER TABLE field_service_products ADD COLUMN next_pm_date TEXT DEFAULT ''",
            "ALTER TABLE field_service_products ADD COLUMN last_pm_date TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN archived_at TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN tracking_token TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN root_cause TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN signature_data TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN closure_otp TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN csat_score INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE field_complaints ADD COLUMN csat_comment TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN quote_approved_at TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN quote_approved_by TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN books_voucher_id TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN books_voucher_no TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN books_receipt_id TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN books_receipt_no TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN sla_paused_at TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN sla_paused_minutes INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE field_complaints ADD COLUMN customer_lat REAL",
            "ALTER TABLE field_complaints ADD COLUMN customer_lng REAL",
            "ALTER TABLE field_complaints ADD COLUMN checkin_at TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN checkout_at TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN checkin_ping_id TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN checkout_ping_id TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN merged_into_id TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN customer_gstin TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN customer_state_code TEXT DEFAULT '24'",
            "ALTER TABLE field_complaints ADD COLUMN payment_status TEXT DEFAULT 'UNPAID'",
            "ALTER TABLE field_complaints ADD COLUMN payment_mode TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN paid_amount_inr TEXT DEFAULT '0.00'",
            "ALTER TABLE field_complaints ADD COLUMN payment_ref TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN stock_deducted INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE field_complaints ADD COLUMN billing_type TEXT NOT NULL DEFAULT 'PAID_REPAIR'",
            "ALTER TABLE field_complaints ADD COLUMN asset_id TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN scheduled_start_at TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN scheduled_duration_min INTEGER NOT NULL DEFAULT 60",
            "ALTER TABLE field_complaints ADD COLUMN checklist_json TEXT DEFAULT '[]'",
            "ALTER TABLE field_complaints ADD COLUMN signed_by_name TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN version INTEGER NOT NULL DEFAULT 1",
            "ALTER TABLE field_complaints ADD COLUMN en_route_at TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN completion_remarks TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN customer_closure_notes TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN service_category TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN device_category TEXT DEFAULT ''",
            "ALTER TABLE field_complaints ADD COLUMN assigned_rep_role TEXT DEFAULT ''",
            "ALTER TABLE field_service_products ADD COLUMN device_category TEXT DEFAULT ''",
            "ALTER TABLE field_team_members ADD COLUMN duty_status TEXT NOT NULL DEFAULT 'OFF_DUTY'",
            "ALTER TABLE field_team_members ADD COLUMN presence_state TEXT NOT NULL DEFAULT 'OFFLINE'",
            "ALTER TABLE field_team_members ADD COLUMN last_lat REAL",
            "ALTER TABLE field_team_members ADD COLUMN last_lng REAL",
            "ALTER TABLE field_team_members ADD COLUMN last_accuracy_m REAL",
            "ALTER TABLE field_team_members ADD COLUMN last_label TEXT DEFAULT ''",
            "ALTER TABLE field_team_members ADD COLUMN last_ping_at TEXT DEFAULT ''",
            "ALTER TABLE field_team_members ADD COLUMN last_seen_at TEXT DEFAULT ''",
            "ALTER TABLE field_team_members ADD COLUMN gps_sharing_enabled INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE field_team_members ADD COLUMN current_complaint_id TEXT DEFAULT ''",
            "ALTER TABLE field_team_members ADD COLUMN current_ticket_no TEXT DEFAULT ''",
            "ALTER TABLE field_team_members ADD COLUMN current_customer_name TEXT DEFAULT ''",
            "ALTER TABLE field_reps ADD COLUMN presence_state TEXT NOT NULL DEFAULT 'OFFLINE'",
            "ALTER TABLE field_reps ADD COLUMN last_seen_at TEXT DEFAULT ''",
            "ALTER TABLE field_reps ADD COLUMN gps_sharing_enabled INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE field_reps ADD COLUMN current_complaint_id TEXT DEFAULT ''",
            "ALTER TABLE field_reps ADD COLUMN current_ticket_no TEXT DEFAULT ''",
            "ALTER TABLE field_reps ADD COLUMN current_customer_name TEXT DEFAULT ''",
        )
        for col_sql in alter_statements:
            try:
                conn.execute(col_sql)
            except sqlite3.OperationalError:
                pass

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_field_complaints_tracking ON field_complaints(tracking_token)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_field_sync_ws_seq ON field_sync_events(workspace_id, seq)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_field_custom_opt_ws ON field_custom_options(workspace_id, option_group, is_active)"
        )
        missing_tokens = conn.execute(
            "SELECT complaint_id FROM field_complaints WHERE COALESCE(tracking_token, '') = ''"
        ).fetchall()
        for row in missing_tokens:
            conn.execute(
                "UPDATE field_complaints SET tracking_token = ? WHERE complaint_id = ?",
                (f"trk_{secrets.token_urlsafe(10)}", row["complaint_id"]),
            )
        conn.commit()


_init_field_db()


def _is_readonly_api_key(raw_key: str, key_info: Any) -> bool:
    meta = get_settings().api_keys.get(raw_key)
    if isinstance(meta, dict) and meta.get("role") == "viewer":
        return True
    if isinstance(key_info, dict) and key_info.get("role") == "viewer":
        return True
    tier = getattr(key_info, "tier", "")
    return "viewer" in str(tier).lower()


async def _resolve_auth(workspace_id: str, api_key: str, write: bool = False) -> Tuple[str, Dict[str, Any]]:
    ws = _validate_workspace_id(workspace_id)
    if ws.startswith("demo_"):
        return ws, {"actor_name": "Demo Operator", "role": "OWNER", "rep_code": ""}
    if not api_key:
        raise HTTPException(
            status_code=401,
            detail="X-Algorise-Key required for production FieldCRM workspaces",
        )

    token_hash = _hash_token(api_key)
    now_iso = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        sess = conn.execute(
            "SELECT * FROM field_sessions WHERE token_hash = ? AND workspace_id = ?",
            (token_hash, ws),
        ).fetchone()
        if sess:
            if str(sess["expires_at"] or "") < now_iso:
                conn.execute("DELETE FROM field_sessions WHERE token_hash = ?", (token_hash,))
                conn.commit()
                raise HTTPException(status_code=401, detail="Workspace session expired; please sign in again")
            role = str(sess["role"] or "OPERATOR").upper()
            if write and role == "VIEWER":
                raise HTTPException(status_code=403, detail="Viewer session cannot mutate FieldCRM records")
            return ws, {
                "actor_name": sess["operator_name"],
                "role": role,
                "rep_code": sess["rep_code"] or "",
                "user_code": sess["user_code"] if "user_code" in sess.keys() else "",
                "token_hash": token_hash,
            }

        row = conn.execute(
            "SELECT operator_name, session_token_hash FROM field_workspaces WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
    if row and row["session_token_hash"] and hmac.compare_digest(row["session_token_hash"], token_hash):
        return ws, {"actor_name": row["operator_name"], "role": "OWNER", "rep_code": ""}

    valid, key_info = await verify_api_key(api_key)
    if not valid:
        raise HTTPException(status_code=401, detail="Invalid X-Algorise-Key or expired workspace session")
    if write and _is_readonly_api_key(api_key, key_info):
        raise HTTPException(status_code=403, detail="Read-only API key cannot mutate FieldCRM records")
    return ws, {"actor_name": "API Operator", "role": "OWNER", "rep_code": ""}


async def _authorize_workspace(workspace_id: str, api_key: str, write: bool = False) -> str:
    ws, _ = await _resolve_auth(workspace_id, api_key, write=write)
    return ws


def _is_tech_role(role: Any) -> bool:
    return str(role or "").upper() in ("TECHNICIAN", "ENGINEER")


def _is_admin_role(role: Any) -> bool:
    return str(role or "").upper() in ("OWNER", "ADMIN")


def _require_non_tech(auth: Dict[str, Any], action: str = "perform this operational action") -> None:
    role = str(auth.get("role") or "").upper()
    if _is_tech_role(role):
        raise HTTPException(status_code=403, detail=f"Technician session cannot {action}")


def _require_admin(auth: Dict[str, Any], action: str = "perform this admin action") -> None:
    role = str(auth.get("role") or "").upper()
    if not _is_admin_role(role):
        raise HTTPException(status_code=403, detail=f"Admin/Owner access required to {action} (current role: {role})")


def _assert_ticket_access(auth: Dict[str, Any], ticket: sqlite3.Row) -> None:
    if not _is_tech_role(auth.get("role")):
        return
    assigned = str(ticket["assigned_rep_code"] or "").strip().upper()
    caller_rep = str(auth.get("rep_code") or "").strip().upper()
    if not caller_rep or assigned != caller_rep:
        raise HTTPException(
            status_code=403,
            detail=f"Engineer {caller_rep or 'UNKNOWN'} can only access tickets assigned to their own code (ticket assigned to {assigned or 'Unassigned'})",
        )


def _revoke_member_sessions(conn: sqlite3.Connection, ws: str, code: str) -> None:
    clean = code.strip().upper()
    if not clean:
        return
    conn.execute(
        "DELETE FROM field_sessions WHERE workspace_id = ? AND (UPPER(COALESCE(rep_code, '')) = ? OR UPPER(COALESCE(user_code, '')) = ?)",
        (ws, clean, clean),
    )


def _check_idempotency(
    conn: sqlite3.Connection,
    idem_key: str,
    ws: str,
    endpoint: str,
) -> Optional[Dict[str, Any]]:
    clean = (idem_key or "").strip()
    if not clean:
        return None
    row = conn.execute(
        "SELECT response_json FROM field_idempotency_keys WHERE idem_key = ? AND workspace_id = ? AND endpoint = ?",
        (clean, ws, endpoint),
    ).fetchone()
    if not row:
        return None
    try:
        return json.loads(row["response_json"])
    except Exception:
        return None


def _save_idempotency(
    conn: sqlite3.Connection,
    idem_key: str,
    ws: str,
    endpoint: str,
    payload: Dict[str, Any],
    now: str,
) -> None:
    clean = (idem_key or "").strip()
    if not clean:
        return
    conn.execute(
        """
        INSERT OR IGNORE INTO field_idempotency_keys (idem_key, workspace_id, endpoint, response_json, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (clean, ws, endpoint, json.dumps(payload, default=str), now),
    )


def _upsert_team_member_tx(
    conn: sqlite3.Connection,
    ws: str,
    user_code: str,
    full_name: str,
    role: str,
    role_title: str = "",
    territory: str = "",
    phone: str = "",
    pin: Optional[str] = None,
    is_active: bool = True,
    now: str = "",
) -> Dict[str, Any]:
    """Insert or update a team user and keep Engineer rows synced into field_reps."""
    clean_code = user_code.strip().upper()
    clean_role = role.strip().upper()
    if clean_role == "OWNER":
        clean_role = "ADMIN"
    if clean_role == "TECHNICIAN":
        clean_role = "ENGINEER"
    if clean_role not in VALID_TEAM_ROLES:
        raise HTTPException(status_code=400, detail=f"role must be one of {VALID_TEAM_ROLES}")
    ts = now or datetime.now(timezone.utc).isoformat()
    rep_link = clean_code if clean_role == "ENGINEER" else ""
    existing = conn.execute(
        "SELECT * FROM field_team_members WHERE workspace_id = ? AND user_code = ?",
        (ws, clean_code),
    ).fetchone()
    pin_salt = (existing["pin_salt"] if existing else "") or ""
    pin_hash = (existing["pin_hash"] if existing else "") or ""
    if pin is not None and pin.strip():
        pin_salt = secrets.token_bytes(16).hex()
        pin_hash = _hash_pin(pin.strip(), pin_salt)
    default_title = {
        "ADMIN": "Admin & Operations Head",
        "OFFICE": "Office Desk & Billing Coordinator",
        "ENGINEER": "Field Service Engineer",
    }[clean_role]
    eff_title = role_title.strip() or (existing["role_title"] if existing else "") or default_title
    eff_terr = territory.strip() or (existing["territory"] if existing else "") or ("All Zones" if clean_role != "ENGINEER" else "Surat Zone")
    active_int = 1 if is_active else 0

    if existing:
        mid = existing["member_id"]
        old_role = str(existing["role"] or "").upper()
        conn.execute(
            """
            UPDATE field_team_members
            SET full_name=?, role=?, role_title=?, territory=?, phone=?, rep_code=?, pin_salt=?, pin_hash=?, is_active=?, updated_at=?
            WHERE member_id=?
            """,
            (full_name.strip(), clean_role, eff_title, eff_terr, phone.strip(), rep_link, pin_salt, pin_hash, active_int, ts, mid),
        )
        if old_role != clean_role or not active_int:
            _revoke_member_sessions(conn, ws, clean_code)
    else:
        mid = f"USR-{uuid.uuid4().hex[:8].upper()}"
        conn.execute(
            """
            INSERT INTO field_team_members
            (member_id, workspace_id, user_code, full_name, role, role_title, territory, phone, rep_code, pin_salt, pin_hash, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (mid, ws, clean_code, full_name.strip(), clean_role, eff_title, eff_terr, phone.strip(), rep_link, pin_salt, pin_hash, active_int, ts, ts),
        )

    if clean_role == "ENGINEER":
        rep_row = conn.execute(
            "SELECT rep_id FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
            (ws, clean_code),
        ).fetchone()
        if rep_row:
            conn.execute(
                "UPDATE field_reps SET full_name=?, role_title=?, territory=?, phone=?, is_active=?, pin_salt=?, pin_hash=? WHERE rep_id=?",
                (full_name.strip(), eff_title, eff_terr, phone.strip(), active_int, pin_salt, pin_hash, rep_row["rep_id"]),
            )
        else:
            conn.execute(
                """
                INSERT INTO field_reps
                (rep_id, workspace_id, rep_code, full_name, role_title, territory, phone, duty_status, is_active, pin_salt, pin_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'ON_DUTY', ?, ?, ?, ?)
                """,
                (f"rep_{uuid.uuid4().hex[:10]}", ws, clean_code, full_name.strip(), eff_title, eff_terr, phone.strip(), active_int, pin_salt, pin_hash, ts),
            )
    row = conn.execute("SELECT * FROM field_team_members WHERE member_id = ?", (mid,)).fetchone()
    return {k: v for k, v in dict(row).items() if k not in ("pin_salt", "pin_hash")}


def _deduct_items_from_hrms_stock(
    ws: str,
    ticket_no: str,
    items: List[sqlite3.Row],
) -> Dict[str, List[Dict[str, Any]]]:
    """Deduct SKU-linked spare parts from PeopleOS Godown inventory atomically."""
    deducted: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    sku_items = [it for it in items if str(it["sku"] or "").strip()]
    if not sku_items:
        return {"deducted": deducted, "skipped": skipped}
    try:
        import engine.hrms_routes as hr

        hrms_db = Path(hr.HRMS_DB_PATH)
        if not hrms_db.exists():
            return {"deducted": deducted, "skipped": [{"sku": str(it["sku"]), "reason": "HRMS DB absent"} for it in sku_items]}
        target_ws = "demo_process_house" if ws.startswith("demo_") else ws
        now = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(str(hrms_db), timeout=10.0) as hconn:
            hconn.row_factory = sqlite3.Row
            hconn.execute("BEGIN IMMEDIATE;")
            for it in sku_items:
                sku = str(it["sku"] or "").strip().upper()
                req_qty = _dec2(it["qty"])
                stock_row = hconn.execute(
                    "SELECT * FROM hrms_stock_items WHERE workspace_id = ? AND sku = ?",
                    (target_ws, sku),
                ).fetchone()
                if not stock_row and ws.startswith("demo_"):
                    stock_row = hconn.execute(
                        "SELECT * FROM hrms_stock_items WHERE sku = ? LIMIT 1",
                        (sku,),
                    ).fetchone()
                if not stock_row:
                    skipped.append({"sku": sku, "reason": "SKU not in PeopleOS godown"})
                    continue
                cur_qty = _dec2(stock_row["current_qty"])
                if cur_qty < req_qty:
                    skipped.append({"sku": sku, "reason": f"Low stock ({cur_qty} < {req_qty})"})
                    continue
                new_qty = (cur_qty - req_qty).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
                hconn.execute(
                    "UPDATE hrms_stock_items SET current_qty = ?, updated_at = ? WHERE item_id = ?",
                    (str(new_qty), now, stock_row["item_id"]),
                )
                mv_id = f"MV-{uuid.uuid4().hex[:8].upper()}"
                hconn.execute(
                    """
                    INSERT INTO hrms_stock_movements
                    (mv_id, workspace_id, item_id, sku, item_name, mv_type, qty, party_or_dept, ref_doc, balance_after, created_at)
                    VALUES (?, ?, ?, ?, ?, 'OUTWARD_GATEPASS', ?, 'FieldCRM Service', ?, ?, ?)
                    """,
                    (mv_id, stock_row["workspace_id"], stock_row["item_id"], sku, stock_row["item_name"], str(req_qty), ticket_no, str(new_qty), now),
                )
                deducted.append({"sku": sku, "qty": str(req_qty), "balance_after": str(new_qty), "mv_id": mv_id})
            hconn.commit()
    except Exception as exc:
        logger.warning("hrms_stock_deduct_skipped", error=str(exc))
    return {"deducted": deducted, "skipped": skipped}


def _ensure_field_workspace(conn: sqlite3.Connection, workspace_id: str) -> None:
    if not workspace_id.startswith("demo_"):
        return
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()

    has_reps = conn.execute(
        "SELECT 1 FROM field_reps WHERE workspace_id = ? LIMIT 1",
        (workspace_id,),
    ).fetchone()
    if not has_reps:
        reps = [
            ("REP-01", "Aarav Shah", "Senior Field Engineer", "Surat Ring Road & Textile Belt", "+919825011101", "ON_DUTY", 21.1862, 72.8388, "Ring Road Millennium Market"),
            ("REP-02", "Neha Kulkarni", "Service Specialist", "Mumbai South / BKC", "+919821122202", "ON_DUTY", 19.0653, 72.8682, "BKC Commercial Enclave"),
            ("REP-03", "Vikram Joshi", "Regional Field Executive", "Ahmedabad C.G. Road", "+919825433303", "ON_DUTY", 23.0285, 72.5594, "Navrangpura Hub"),
            ("REP-04", "Priya Nair", "Installation Engineer", "Pune Baner Corridor", "+919820744404", "OFF_DUTY", 18.5590, 73.7868, "Baner High Street"),
        ]
        for code, name, role, terr, phone, duty, lat, lng, lbl in reps:
            rep_id = f"rep_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """
                INSERT INTO field_reps
                (rep_id, workspace_id, rep_code, full_name, role_title, territory, phone, duty_status, is_active, last_lat, last_lng, last_accuracy_m, last_label, last_ping_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, 10.0, ?, ?, ?)
                """,
                (rep_id, workspace_id, code, name, role, terr, phone, duty, lat, lng, lbl, now, now),
            )
            if duty == "ON_DUTY":
                conn.execute(
                    """
                    INSERT INTO field_attendance_pings
                    (ping_id, workspace_id, rep_id, rep_code, rep_name, event_type, lat, lng, accuracy_m, location_label, notes, distance_from_prev_km, created_at)
                    VALUES (?, ?, ?, ?, ?, 'PUNCH_IN', ?, ?, 10.0, ?, 'Morning shift GPS verification', 0.0, ?)
                    """,
                    (f"PNG-{uuid.uuid4().hex[:8].upper()}", workspace_id, rep_id, code, name, lat, lng, lbl, now),
                )

    has_leads = conn.execute(
        "SELECT 1 FROM field_leads WHERE workspace_id = ? LIMIT 1",
        (workspace_id,),
    ).fetchone()
    if not has_leads:
        leads = [
            ("Navrang Weaving & Dyeing Pvt Ltd", "Textile Manufacturing", "Surat", "240000.00", "REP-01", "Aarav Shah", "PROPOSAL_SENT", "Send BooksOS + GPS fleet demo pricing"),
            ("Western Pharma Distributors", "Pharma Wholesale", "Mumbai", "480000.00", "REP-02", "Neha Kulkarni", "VISIT_SCHEDULED", "On-site distributor demo Thursday 11:30 AM"),
            ("Kothari Precision Exports", "Engineering OEM", "Ahmedabad", "165000.00", "REP-03", "Vikram Joshi", "QUALIFIED", "Evaluate 15-rep field expense tracking"),
            ("Sahyadri Agro Traders", "Agri Supply", "Pune", "95000.00", "REP-04", "Priya Nair", "NEW", "Discovery call with proprietor"),
            ("Patel Silk House", "Textile Retail", "Surat", "125000.00", "REP-01", "Aarav Shah", "WON", "Activated annual enterprise deployment"),
        ]
        for co, sec, city, val, rc, rn, stg, act in leads:
            conn.execute(
                """
                INSERT INTO field_leads
                (lead_id, workspace_id, company_or_name, sector, city, estimated_value_inr, assigned_rep_code, assigned_rep_name, stage, next_action, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (f"LD-{uuid.uuid4().hex[:8].upper()}", workspace_id, co, sec, city, val, rc, rn, stg, act, now, now),
            )

    has_complaints = conn.execute(
        "SELECT 1 FROM field_complaints WHERE workspace_id = ? LIMIT 1",
        (workspace_id,),
    ).fetchone()
    today_iso = (now_dt + timedelta(minutes=330)).date().isoformat()
    tomorrow_iso = ((now_dt + timedelta(minutes=330)).date() + timedelta(days=1)).isoformat()

    has_assets = conn.execute(
        "SELECT 1 FROM field_service_products WHERE workspace_id = ? LIMIT 1",
        (workspace_id,),
    ).fetchone()
    seeded_asset_ids: Dict[str, str] = {}
    if not has_assets:
        soon_exp = (now_dt + timedelta(days=14)).date().isoformat()
        assets = [
            ("Patel Diagnostics Center", "+919825011220", "HP LaserJet Pro MFP M428fdw", "HP M428fdw", "SN-HP-99421", "ACTIVE_AMC", soon_exp, "Ring Road Medical Hub", "8500.00", "Comprehensive toner & fuser AMC — renewal due soon", "QUARTERLY", today_iso),
            ("Zenith Diagnostic Labs", "+919820411988", "Server Rack 2kVA UPS", "APC Smart-UPS 2200", "SN-AP-77210", "ACTIVE_AMC", "2027-03-31", "Andheri East MIDC", "14000.00", "Quarterly battery check contract", "QUARTERLY", tomorrow_iso),
            ("Apollo Care Pharmacy", "+919821177882", "Biometric Face Kiosk Pro", "Algorise Sentinel K2", "SN-ZK-44102", "IN_WARRANTY", "2027-12-12", "Bandra West Link Road", "0.00", "1-year factory installation warranty", "ANNUAL", tomorrow_iso),
        ]
        for cname, phone, pname, model, ser, amc, exp, addr, val, notes, pm_freq, next_pm in assets:
            aid = f"AST-{uuid.uuid4().hex[:8].upper()}"
            seeded_asset_ids[ser] = aid
            conn.execute(
                """
                INSERT INTO field_service_products
                (asset_id, workspace_id, customer_name, customer_phone, product_name, brand_model, serial_no, amc_status, expiry_date, site_address, amc_value_inr, notes, pm_frequency, next_pm_date, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (aid, workspace_id, cname, phone, pname, model, ser, amc, exp, addr, val, notes, pm_freq, next_pm, now, now),
            )

    if not has_complaints:
        due_24h = (now_dt + timedelta(hours=24)).isoformat()
        due_6h = (now_dt + timedelta(hours=6)).isoformat()
        due_overdue = (now_dt - timedelta(hours=2)).isoformat()
        sample_complaints = [
            ("TKT-1001", "Patel Diagnostics Center", "+919825011220", "Ring Road Medical Hub, Wing B", "Surat", "HP LaserJet Pro MFP M428fdw", "SN-HP-99421", "Fuser assembly heating error E50.2", "IN_SERVICE", "HIGH", "REP-01", "Aarav Shah", "3450.00", "Service Bench #2", "Today 16:00", due_6h, "OEM fuser sleeve assigned", 21.1862, 72.8388, "ACTIVE_AMC", f"{today_iso}T16:00", 60, "PARTIAL", "UPI", "1500.00", "UTR-41982210"),
            ("TKT-1002", "Navrang Textiles Mill", "+919825144099", "Pandesara GIDC Plot 42", "Surat", "Zebra ZT411 Barcode Printer", "SN-ZB-77812", "Thermal printhead calibration & ribbon sensor fault", "VISIT", "CRITICAL", "REP-01", "Aarav Shah", "1800.00", "Field Van GJ-05", "Today 14:00", due_overdue, "Engineer en route to mill gate", 21.1510, 72.8280, "PAID_REPAIR", f"{today_iso}T14:00", 90, "UNPAID", "", "0.00", ""),
            ("TKT-1003", "Mehta Eye Hospital", "+919820122334", "Nariman Point Chamber 4", "Mumbai", "Hikvision 16-Ch NVR", "SN-HK-33104", "RAID HDD degradation alarm on channel group B", "QUOTATION_GIVEN", "HIGH", "REP-02", "Neha Kulkarni", "9200.00", "4TB Surveillance Drive Quote", "Awaiting Approval", due_24h, "Shared itemized GST quote on WhatsApp", 18.9255, 72.8242, "PAID_REPAIR", "", 60, "UNPAID", "", "0.00", ""),
            ("TKT-1004", "Kothari Jewels Pvt Ltd", "+919825311900", "C.G. Road Showroom", "Ahmedabad", "Epson L3250 EcoTank", "SN-EP-55210", "Main logic board sent to Ahmedabad OEM hub", "OUTSIDE_REPAIR", "NORMAL", "REP-03", "Vikram Joshi", "4100.00", "BlueDart AWB #7784201", "Tomorrow 11:00", due_24h, "Dispatched to OEM authorized depot", 23.0285, 72.5594, "PAID_REPAIR", f"{tomorrow_iso}T11:00", 60, "UNPAID", "", "0.00", ""),
            ("TKT-1005", "Desai Surgical Stores", "+919879511420", "Ghod Dod Road", "Surat", "Godex EZ120 Labeler", "SN-GD-10428", "No power after voltage surge", "PENDING", "HIGH", "REP-01", "Aarav Shah", "0.00", "", "Unscheduled", due_6h, "Pending technician slot allocation", 21.1745, 72.8012, "PAID_REPAIR", "", 60, "UNPAID", "", "0.00", ""),
            ("TKT-1006", "Surat Diamond Co-op", "+919825099812", "Mahidharpura Hira Bazar", "Surat", "Dell OptiPlex 7010 Server", "SN-DL-66201", "Awaiting SMPS 500W PSU backorder part", "PENDING", "CRITICAL", "REP-03", "Vikram Joshi", "3900.00", "OEM Part Backorder", "Tomorrow 14:00", due_overdue, "Escalated to Gujarat distributor", 21.1980, 72.8350, "PAID_REPAIR", f"{tomorrow_iso}T14:00", 90, "UNPAID", "", "0.00", ""),
            ("TKT-1007", "Apollo Care Pharmacy", "+919821177882", "Bandra West Link Road", "Mumbai", "Biometric Face Kiosk Pro", "SN-ZK-44102", "New branch entry gate biometric deployment", "NEW_INSTALLATION", "NORMAL", "REP-02", "Neha Kulkarni", "18500.00", "Site Cable Ready", "Today 11:00", due_24h, "CAT6 PoE switch verified", 19.0607, 72.8362, "IN_WARRANTY", f"{today_iso}T11:00", 120, "PARTIAL", "NEFT", "10000.00", "NEFT-882910"),
            ("TKT-1008", "Mahalaxmi Realty Group", "+919819055610", "BKC Tower B, Floor 9", "Mumbai", "Lenovo ThinkPad X1 Carbon", "SN-LN-90231", "Cloud ERP VPN & Tally Port 9000 sync", "TROUBLESHOOT_ONLINE", "NORMAL", "REP-02", "Neha Kulkarni", "500.00", "AnyDesk ID 482-910-334", "Today 15:00", due_6h, "Scheduled remote screen share", 19.0653, 72.8682, "PAID_REPAIR", f"{today_iso}T15:00", 60, "UNPAID", "", "0.00", ""),
            ("TKT-1009", "Saurashtra Agro Exports", "+919825488710", "C.G. Road, Block 4", "Ahmedabad", "Tally Server Workstation", "SN-AS-30911", "SSD thermal throttling during GST audit", "OFFLINE_TROUBLESHOOT", "NORMAL", "REP-03", "Vikram Joshi", "2200.00", "Workshop Bay 1", "Today 12:00", due_24h, "Running memtest and NVMe health check", 23.0258, 72.5873, "PAID_REPAIR", f"{today_iso}T12:00", 60, "UNPAID", "", "0.00", ""),
            ("TKT-1010", "Aurelia Boutique Studio", "+919825811230", "Piplod Main Road", "Surat", "POS Thermal Receipt Printer", "SN-TV-71204", "Ready after cutter gear lubrication & test", "DELIVERY", "NORMAL", "REP-01", "Aarav Shah", "950.00", "Local Rider: Suresh", "Today 18:00", due_6h, "QC passed 50-receipt stress test", 21.1588, 72.7712, "PAID_REPAIR", f"{today_iso}T18:00", 60, "UNPAID", "", "0.00", ""),
            ("TKT-1011", "Vardhman Diamond Polishing", "+919879144512", "Varachha Mini Bazar", "Surat", "Industrial UPS Inverter 5kVA", "SN-LU-20411", "Defective inverter unit pickup from factory", "PICKUP", "HIGH", "REP-01", "Aarav Shah", "0.00", "Van GJ-05-CRM-11", "Tomorrow 09:30", due_24h, "Customer confirmed gate pass", 21.2130, 72.8615, "PAID_REPAIR", f"{tomorrow_iso}T09:30", 60, "UNPAID", "", "0.00", ""),
            ("TKT-1012", "Harmony Dental Clinic", "+919820733901", "Baner High Street", "Pune", "Wi-Fi 6 Mesh Gateway", "SN-TP-88012", "DOA router swapped under advance replacement", "REPLACEMENT", "HIGH", "REP-04", "Priya Nair", "0.00", "Swap Serial SN-TP-88999", "Today 13:00", due_24h, "OEM DOA approval attached", 18.5590, 73.7868, "IN_WARRANTY", f"{today_iso}T13:00", 60, "UNPAID", "", "0.00", ""),
            ("TKT-1013", "Shanti Textiles & Sarees", "+919825066318", "Textile Market Wing A", "Surat", "CCTV 8-Ch Dome Kit", "SN-CP-19044", "Annual preventive health check completed", "RESOLVED", "LOW", "REP-01", "Aarav Shah", "2500.00", "Signed Job Sheet", "Completed", due_24h, "All 8 cameras cleaned, IR verified", 21.1890, 72.8421, "PAID_REPAIR", "", 60, "PAID", "UPI", "2500.00", "UTR-31890441"),
            ("TKT-1014", "Global Logistics Hub", "+919898211044", "Hazira Port Road", "Surat", "Barcode Handheld Scanner", "SN-HN-55010", "Duplicate ticket raised by branch clerk", "CANCELED", "LOW", "REP-03", "Vikram Joshi", "0.00", "", "Closed", due_24h, "Merged with master AMC ticket", 21.1120, 72.6480, "PAID_REPAIR", "", 60, "UNPAID", "", "0.00", ""),
            ("TKT-1015", "Zenith Diagnostic Labs", "+919820411988", "Andheri East MIDC", "Mumbai", "Server Rack 2kVA UPS", "SN-AP-77210", "Quarterly AMC battery load test inspection", "SERVICE_PRODUCT", "NORMAL", "REP-02", "Neha Kulkarni", "0.00", "AMC #AMC-2026-09", "Today 17:00", due_24h, "Annual Maintenance Contract active", 19.1136, 72.8697, "ACTIVE_AMC", f"{today_iso}T17:00", 60, "UNPAID", "", "0.00", ""),
            ("TKT-1016", "Navjivan Printing Press", "+919825200410", "Udhna Road No 7", "Surat", "Canon ImageRUNNER 2625", "SN-CN-40188", "Drum unit streak and feeder clutch slip", "VISIT", "HIGH", "ENG-01", "Shivam", "1650.00", "On-site Van", "Today 11:30", due_6h, "Assigned to Shivam for field visit", 21.1708, 72.8452, "PAID_REPAIR", f"{today_iso}T11:30", 60, "UNPAID", "", "0.00", ""),
            ("TKT-1017", "Omkar Agro Mills", "+919879044112", "GIDC Sachin Sector B", "Surat", "Microtek 3.5kVA Online UPS", "SN-MT-88201", "Battery backup drop & charger fan noise", "VISIT", "CRITICAL", "ENG-02", "Hardik", "2400.00", "Field Kit #2", "Today 12:30", due_6h, "Assigned to Hardik for priority check-in", 21.0892, 72.8814, "PAID_REPAIR", f"{today_iso}T12:30", 60, "UNPAID", "", "0.00", ""),
        ]
        for row in sample_complaints:
            tno, cname, phone, addr, city, prod, ser, issue, stg, prio, rc, rn, qamt, vend, sched, sla, notes, clat, clng, btype, sstart, sdur, pst, pmode, pamt, pref = row
            cid = f"CMP-{uuid.uuid4().hex[:8].upper()}"
            tok = f"trk_{secrets.token_urlsafe(10)}"
            res_at = now if stg in TERMINAL_COMPLAINT_STATUSES else ""
            paused_at = now if stg in PAUSED_COMPLAINT_STATUSES else ""
            linked_aid = seeded_asset_ids.get(ser, "")
            conn.execute(
                """
                INSERT INTO field_complaints
                (complaint_id, workspace_id, ticket_no, customer_name, customer_phone, customer_address, city,
                 product_name, serial_no, issue_summary, status, priority, assigned_rep_code, assigned_rep_name,
                 quotation_amount_inr, vendor_or_courier, scheduled_at, sla_due_at, resolution_notes,
                 created_at, updated_at, resolved_at, tracking_token, sla_paused_at, customer_lat, customer_lng,
                 billing_type, asset_id, scheduled_start_at, scheduled_duration_min,
                 payment_status, payment_mode, paid_amount_inr, payment_ref)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (cid, workspace_id, tno, cname, phone, addr, city, prod, ser, issue, stg, prio, rc, rn, qamt, vend, sched, sla, notes, now, now, res_at, tok, paused_at, clat, clng, btype, linked_aid, sstart, sdur, pst, pmode, pamt, pref),
            )
            conn.execute(
                """
                INSERT INTO field_complaint_history
                (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
                VALUES (?, ?, ?, '', ?, ?, ?, ?)
                """,
                (f"HIS-{uuid.uuid4().hex[:8].upper()}", workspace_id, cid, stg, rn or "System", notes or "Initial ticket logged", now),
            )

    has_pb = conn.execute(
        "SELECT 1 FROM field_pricebook_items WHERE workspace_id = ? LIMIT 1",
        (workspace_id,),
    ).fetchone()
    if not has_pb:
        pb_seed = [
            ("SP-FUSER-M428", "HP M428 Fuser Assembly Kit", "Spares", "PART", "Nos", "2850.00", "18.00", "844399"),
            ("SP-HDD-4TB", "4TB Surveillance HDD SATA", "CCTV", "PART", "Nos", "7800.00", "18.00", "847170"),
            ("SP-PSU-500W", "500W OEM Server SMPS", "IT Spares", "PART", "Nos", "3300.00", "18.00", "850440"),
            ("SP-BATT-12V", "12V 26Ah SMF UPS Battery", "Power", "PART", "Nos", "2400.00", "28.00", "850720"),
            ("SVC-VISIT-STD", "On-Site Engineer Visit & Diagnostics", "Labor", "SERVICE", "Job", "500.00", "18.00", "998713"),
            ("SVC-PM-QUART", "Preventive Maintenance & Load Check", "AMC Visit", "SERVICE", "Visit", "850.00", "18.00", "998713"),
        ]
        for sku, iname, cat, itype, unit, rate, gst, hsn in pb_seed:
            conn.execute(
                """
                INSERT INTO field_pricebook_items
                (pricebook_id, workspace_id, sku, item_name, category, item_type, unit, unit_rate_inr, gst_pct, hsn_sac, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (f"PB-{uuid.uuid4().hex[:8].upper()}", workspace_id, sku, iname, cat, itype, unit, rate, gst, hsn, now, now),
            )

    # Idempotent upgrade backfill for pre-existing demo databases (e.g. Render /var/data)
    has_slotted = conn.execute(
        "SELECT 1 FROM field_complaints WHERE workspace_id = ? AND COALESCE(scheduled_start_at, '') != '' LIMIT 1",
        (workspace_id,),
    ).fetchone()
    if not has_slotted:
        demo_slots = {
            "TKT-1001": (f"{today_iso}T16:00", 60, "ACTIVE_AMC", "PARTIAL", "UPI", "1500.00", "UTR-41982210"),
            "TKT-1002": (f"{today_iso}T14:00", 90, "PAID_REPAIR", None, None, None, None),
            "TKT-1003": (f"{today_iso}T13:00", 60, "PAID_REPAIR", None, None, None, None),
            "TKT-1004": (f"{tomorrow_iso}T11:00", 60, "PAID_REPAIR", None, None, None, None),
            "TKT-1007": (f"{today_iso}T10:30", 120, "IN_WARRANTY", "PARTIAL", "NEFT", "10000.00", "NEFT-882910"),
            "TKT-1008": (f"{today_iso}T15:00", 60, "PAID_REPAIR", None, None, None, None),
            "TKT-1009": (f"{today_iso}T12:00", 60, "PAID_REPAIR", None, None, None, None),
            "TKT-1010": (f"{today_iso}T18:00", 60, "PAID_REPAIR", None, None, None, None),
            "TKT-1011": (f"{tomorrow_iso}T09:30", 60, "PAID_REPAIR", None, None, None, None),
            "TKT-1012": (f"{today_iso}T13:00", 60, "IN_WARRANTY", None, None, None, None),
            "TKT-1013": ("", 60, "PAID_REPAIR", "PAID", "UPI", "2500.00", "UTR-31890441"),
            "TKT-1015": (f"{today_iso}T17:00", 60, "ACTIVE_AMC", None, None, None, None),
        }
        for tno, (sstart, sdur, btype, pst, pmode, pamt, pref) in demo_slots.items():
            if sstart:
                conn.execute(
                    "UPDATE field_complaints SET scheduled_start_at = ?, scheduled_duration_min = ?, billing_type = ? WHERE workspace_id = ? AND ticket_no = ? AND COALESCE(scheduled_start_at, '') = ''",
                    (sstart, sdur, btype, workspace_id, tno),
                )
            else:
                conn.execute(
                    "UPDATE field_complaints SET billing_type = ? WHERE workspace_id = ? AND ticket_no = ?",
                    (btype, workspace_id, tno),
                )
            if pst is not None:
                conn.execute(
                    "UPDATE field_complaints SET payment_status = ?, payment_mode = ?, paid_amount_inr = ?, payment_ref = ? WHERE workspace_id = ? AND ticket_no = ? AND COALESCE(paid_amount_inr, '0.00') IN ('', '0', '0.00')",
                    (pst, pmode or "", pamt or "0.00", pref or "", workspace_id, tno),
                )

    conn.execute(
        "UPDATE field_service_products SET pm_frequency = 'QUARTERLY', next_pm_date = ? WHERE workspace_id = ? AND amc_status = 'ACTIVE_AMC' AND COALESCE(pm_frequency, 'NONE') = 'NONE'",
        (today_iso, workspace_id),
    )
    conn.execute(
        "UPDATE field_service_products SET pm_frequency = 'ANNUAL', next_pm_date = ? WHERE workspace_id = ? AND amc_status = 'IN_WARRANTY' AND COALESCE(pm_frequency, 'NONE') = 'NONE'",
        (tomorrow_iso, workspace_id),
    )

    has_team = conn.execute(
        "SELECT 1 FROM field_team_members WHERE workspace_id = ? LIMIT 1",
        (workspace_id,),
    ).fetchone()
    if not has_team:
        demo_team = [
            ("ADM-01", "Ritesh Desai", "ADMIN", "Admin & Operations Head", "HQ Surat", "", "AT_DESK", "ON_DUTY", 21.1868, 72.8392, "HQ Ring Road Command Desk"),
            ("OFF-01", "Yash Sharma", "OFFICE", "Office Desk & Billing Coordinator", "HQ Surat", "", "AT_DESK", "ON_DUTY", 21.1865, 72.8390, "Billing & Dispatch Desk"),
            ("ENG-01", "Shivam", "ENGINEER", "Senior Field Service Engineer", "Surat & Textile Belt", "", "ON_JOB", "ON_DUTY", 21.1708, 72.8452, "Udhna Road No 7"),
            ("ENG-02", "Hardik", "ENGINEER", "Field Service Engineer", "Surat West & GIDC", "", "EN_ROUTE", "ON_DUTY", 21.1240, 72.8620, "En Route to GIDC Sachin"),
        ]
        for ucode, fname, rrole, rtitle, terr, ph, pstate, pduty, plat, plng, plbl in demo_team:
            _upsert_team_member_tx(
                conn, workspace_id, ucode, fname, rrole, role_title=rtitle, territory=terr, phone=ph, pin=None, is_active=True, now=now
            )
            conn.execute(
                """
                UPDATE field_team_members
                SET presence_state = ?, duty_status = ?, last_lat = ?, last_lng = ?, last_accuracy_m = 10.0,
                    last_label = ?, last_ping_at = ?, last_seen_at = ?, gps_sharing_enabled = 1
                WHERE workspace_id = ? AND user_code = ?
                """,
                (pstate, pduty, plat, plng, plbl, now, now, workspace_id, ucode),
            )
            if rrole == "ENGINEER":
                conn.execute(
                    """
                    UPDATE field_reps
                    SET presence_state = ?, duty_status = ?, last_lat = ?, last_lng = ?, last_accuracy_m = 10.0,
                        last_label = ?, last_ping_at = ?, last_seen_at = ?, gps_sharing_enabled = 1
                    WHERE workspace_id = ? AND rep_code = ?
                    """,
                    (pstate, pduty, plat, plng, plbl, now, now, workspace_id, ucode),
                )
    else:
        conn.execute(
            """
            UPDATE field_team_members
            SET last_seen_at = CASE WHEN COALESCE(last_seen_at, '') = '' THEN ? ELSE last_seen_at END,
                presence_state = CASE WHEN COALESCE(presence_state, 'OFFLINE') = 'OFFLINE' THEN (CASE WHEN role = 'ENGINEER' THEN 'ON_DUTY' ELSE 'AT_DESK' END) ELSE presence_state END,
                duty_status = CASE WHEN COALESCE(duty_status, 'OFF_DUTY') = 'OFF_DUTY' THEN 'ON_DUTY' ELSE duty_status END,
                last_lat = COALESCE(last_lat, CASE WHEN user_code = 'ADM-01' THEN 21.1868 WHEN user_code = 'OFF-01' THEN 21.1865 WHEN user_code = 'ENG-01' THEN 21.1708 ELSE 21.1240 END),
                last_lng = COALESCE(last_lng, CASE WHEN user_code = 'ADM-01' THEN 72.8392 WHEN user_code = 'OFF-01' THEN 72.8390 WHEN user_code = 'ENG-01' THEN 72.8452 ELSE 72.8620 END),
                last_label = CASE WHEN COALESCE(last_label, '') = '' THEN COALESCE(territory, 'Surat Zone') ELSE last_label END
            WHERE workspace_id = ?
            """,
            (now, workspace_id),
        )

    has_eng_ticket = conn.execute(
        "SELECT 1 FROM field_complaints WHERE workspace_id = ? AND assigned_rep_code IN ('ENG-01', 'ENG-02') LIMIT 1",
        (workspace_id,),
    ).fetchone()
    if not has_eng_ticket:
        due_eng = (now_dt + timedelta(hours=6)).isoformat()
        eng_samples = [
            ("TKT-1016", "Navjivan Printing Press", "+919825200410", "Udhna Road No 7", "Surat", "Canon ImageRUNNER 2625", "SN-CN-40188", "Drum unit streak and feeder clutch slip", "VISIT", "HIGH", "ENG-01", "Shivam", "1650.00", "On-site Van", "Today 11:30", due_eng, "Assigned to Shivam for field visit", 21.1708, 72.8452, "PAID_REPAIR", f"{today_iso}T11:30", 60, "UNPAID", "", "0.00", ""),
            ("TKT-1017", "Omkar Agro Mills", "+919879044112", "GIDC Sachin Sector B", "Surat", "Microtek 3.5kVA Online UPS", "SN-MT-88201", "Battery backup drop & charger fan noise", "VISIT", "CRITICAL", "ENG-02", "Hardik", "2400.00", "Field Kit #2", "Today 12:30", due_eng, "Assigned to Hardik for priority check-in", 21.0892, 72.8814, "PAID_REPAIR", f"{today_iso}T12:30", 60, "UNPAID", "", "0.00", ""),
        ]
        for row in eng_samples:
            tno, cname, phone, addr, city, prod, ser, issue, stg, prio, rc, rn, qamt, vend, sched, sla, notes, clat, clng, btype, sstart, sdur, pst, pmode, pamt, pref = row
            dup_tno = conn.execute("SELECT 1 FROM field_complaints WHERE workspace_id = ? AND ticket_no = ?", (workspace_id, tno)).fetchone()
            if dup_tno:
                continue
            cid = f"CMP-{uuid.uuid4().hex[:8].upper()}"
            tok = f"trk_{secrets.token_urlsafe(10)}"
            conn.execute(
                """
                INSERT INTO field_complaints
                (complaint_id, workspace_id, ticket_no, customer_name, customer_phone, customer_address, city,
                 product_name, serial_no, issue_summary, status, priority, assigned_rep_code, assigned_rep_name,
                 quotation_amount_inr, vendor_or_courier, scheduled_at, sla_due_at, resolution_notes,
                 created_at, updated_at, resolved_at, tracking_token, sla_paused_at, customer_lat, customer_lng,
                 billing_type, asset_id, scheduled_start_at, scheduled_duration_min,
                 payment_status, payment_mode, paid_amount_inr, payment_ref)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, '', ?, ?, ?, '', ?, ?, ?, ?, ?, ?)
                """,
                (cid, workspace_id, tno, cname, phone, addr, city, prod, ser, issue, stg, prio, rc, rn, qamt, vend, sched, sla, notes, now, now, tok, clat, clng, btype, sstart, sdur, pst, pmode, pamt, pref),
            )
            conn.execute(
                """
                INSERT INTO field_complaint_history
                (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
                VALUES (?, ?, ?, '', ?, ?, ?, ?)
                """,
                (f"HIS-{uuid.uuid4().hex[:8].upper()}", workspace_id, cid, stg, rn, notes, now),
            )

    conn.commit()


def _compute_complaint_counts(conn: sqlite3.Connection, workspace_id: str) -> Dict[str, int]:
    rows = conn.execute(
        """
        SELECT status, COUNT(*) AS cnt
        FROM field_complaints
        WHERE workspace_id = ? AND COALESCE(archived_at, '') = ''
        GROUP BY status
        """,
        (workspace_id,),
    ).fetchall()
    counts: Dict[str, int] = {st: 0 for st in VALID_COMPLAINT_STATUSES}
    custom_statuses = conn.execute(
        "SELECT option_code FROM field_custom_options WHERE workspace_id = ? AND option_group = 'COMPLAINT_STATUS' AND is_active = 1",
        (workspace_id,),
    ).fetchall()
    for cr in custom_statuses:
        code = str(cr["option_code"] or "").upper()
        if code:
            counts.setdefault(code, 0)
    total = 0
    for r in rows:
        st = str(r["status"] or "").upper()
        cnt = int(r["cnt"] or 0)
        if st:
            counts[st] = cnt
        total += cnt
    counts["ALL_COMPLAINS"] = total
    return counts


_FIELD_STREAM_SUBSCRIBERS: Dict[str, List[Tuple[asyncio.Queue, Dict[str, Any]]]] = {}


def _emit_field_sync_event(
    conn: sqlite3.Connection,
    workspace_id: str,
    event_type: str,
    entity_type: str,
    entity_id: str,
    rep_code: str = "",
    actor_name: str = "System",
    payload: Optional[Dict[str, Any]] = None,
    created_at: str = "",
) -> Dict[str, Any]:
    ts = created_at or datetime.now(timezone.utc).isoformat()
    pl_json = json.dumps(payload or {}, default=str)
    cur = conn.execute(
        """
        INSERT INTO field_sync_events
        (workspace_id, event_type, entity_type, entity_id, rep_code, actor_name, payload_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (workspace_id, event_type, entity_type, entity_id, (rep_code or "").upper(), actor_name or "System", pl_json, ts),
    )
    seq = int(cur.lastrowid or 0)
    return {
        "seq": seq,
        "workspace_id": workspace_id,
        "event_type": event_type,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "rep_code": (rep_code or "").upper(),
        "actor_name": actor_name or "System",
        "payload": payload or {},
        "created_at": ts,
    }


def _event_visible_to_subscriber(evt: Dict[str, Any], sub_auth: Dict[str, Any]) -> bool:
    if not _is_tech_role(sub_auth.get("role")):
        return True
    etype = str(evt.get("entity_type") or "")
    if etype in ("custom_option", "presence", "team", "pricebook", "service_product", "workspace"):
        return True
    ev_rep = str(evt.get("rep_code") or "").strip().upper()
    sub_rep = str(sub_auth.get("rep_code") or "").strip().upper()
    return bool(sub_rep and ev_rep and ev_rep == sub_rep)


def _broadcast_field_sync_event(workspace_id: str, evt: Dict[str, Any]) -> None:
    subs = _FIELD_STREAM_SUBSCRIBERS.get(workspace_id)
    if not subs:
        return
    for q, sub_auth in list(subs):
        if not _event_visible_to_subscriber(evt, sub_auth):
            continue
        try:
            q.put_nowait(evt)
        except asyncio.QueueFull:
            pass
        except Exception:
            pass


def _get_client_ip(request: Request) -> str:
    fwd = str(request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if fwd:
        return fwd
    return request.client.host if request.client else "unknown"


def _lock_key_for_login(ws: str, req_rep: str, client_ip: str) -> str:
    return f"login:{ws}:{req_rep or 'OWNER'}:{client_ip}"


def _assert_not_login_locked(conn: sqlite3.Connection, lock_key: str, now_dt: datetime) -> None:
    row = conn.execute("SELECT fail_count, locked_until FROM field_login_failures WHERE lock_key = ?", (lock_key,)).fetchone()
    if not row:
        return
    lu = str(row["locked_until"] or "").strip()
    if lu:
        lu_dt = _parse_iso(lu)
        if lu_dt and lu_dt > now_dt:
            rem = max(1, int((lu_dt - now_dt).total_seconds()))
            raise HTTPException(
                status_code=429,
                detail=f"Account temporarily locked after repeated wrong PIN attempts. Retry in {rem}s.",
            )


def _record_login_failure(conn: sqlite3.Connection, lock_key: str, now_dt: datetime, max_attempts: int = 5, lock_minutes: int = 15) -> int:
    row = conn.execute("SELECT fail_count, locked_until FROM field_login_failures WHERE lock_key = ?", (lock_key,)).fetchone()
    now_iso = now_dt.isoformat()
    prev = int(row["fail_count"] or 0) if row else 0
    if row and row["locked_until"]:
        lu_dt = _parse_iso(str(row["locked_until"]))
        if not lu_dt or lu_dt <= now_dt:
            prev = 0
    nxt = prev + 1
    lu_iso = (now_dt + timedelta(minutes=lock_minutes)).isoformat() if nxt >= max_attempts else ""
    conn.execute(
        """
        INSERT INTO field_login_failures (lock_key, fail_count, locked_until, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(lock_key) DO UPDATE SET fail_count = excluded.fail_count, locked_until = excluded.locked_until, updated_at = excluded.updated_at
        """,
        (lock_key, nxt, lu_iso, now_iso),
    )
    conn.commit()
    return nxt


def _clear_login_failures(conn: sqlite3.Connection, lock_key: str) -> None:
    conn.execute("DELETE FROM field_login_failures WHERE lock_key = ?", (lock_key,))


def _parse_expected_version(expected_version: Optional[int], if_match: str = "") -> Optional[int]:
    if expected_version is not None:
        return int(expected_version)
    raw = (if_match or "").strip().strip('"').strip("'")
    if not raw:
        return None
    if raw.startswith("W/"):
        raw = raw[2:].strip().strip('"').strip("'")
    m = re.search(r"(\d+)", raw)
    return int(m.group(1)) if m else None


def _build_team_presence(conn: sqlite3.Connection, workspace_id: str, now_dt: datetime) -> List[Dict[str, Any]]:
    tm_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM field_team_members WHERE workspace_id = ? AND is_active = 1 ORDER BY CASE role WHEN 'ADMIN' THEN 0 WHEN 'OFFICE' THEN 1 ELSE 2 END, user_code ASC",
            (workspace_id,),
        ).fetchall()
    ]
    rep_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM field_reps WHERE workspace_id = ? AND is_active = 1 ORDER BY rep_code ASC",
            (workspace_id,),
        ).fetchall()
    ]
    rep_by_code = {str(r["rep_code"] or "").upper(): r for r in rep_rows}
    seen_codes = set()
    active_tickets: Dict[str, Dict[str, Any]] = {}
    t_rows = conn.execute(
        """
        SELECT complaint_id, ticket_no, customer_name, city, status, assigned_rep_code, checkin_at, checkout_at, en_route_at, updated_at
        FROM field_complaints
        WHERE workspace_id = ? AND COALESCE(archived_at, '') = '' AND status NOT IN ('RESOLVED', 'CANCELED') AND COALESCE(assigned_rep_code, '') != ''
        ORDER BY CASE WHEN COALESCE(checkin_at, '') != '' AND COALESCE(checkout_at, '') = '' THEN 0 WHEN status = 'VISIT' THEN 1 WHEN status = 'IN_SERVICE' THEN 2 ELSE 3 END, updated_at DESC
        """,
        (workspace_id,),
    ).fetchall()
    for tr in t_rows:
        arc = str(tr["assigned_rep_code"] or "").strip().upper()
        if arc and arc not in active_tickets:
            active_tickets[arc] = dict(tr)

    presence_list: List[Dict[str, Any]] = []

    def _entry_from_row(code: str, full_name: str, role: str, role_title: str, territory: str, tm: Optional[Dict[str, Any]], rep: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        seen_at = str((tm or {}).get("last_seen_at") or (rep or {}).get("last_seen_at") or (rep or {}).get("last_ping_at") or (tm or {}).get("last_ping_at") or "")
        seen_dt = _parse_iso(seen_at) if seen_at else None
        age_sec = int(max(0.0, (now_dt - seen_dt).total_seconds())) if seen_dt else None
        duty = str((rep or {}).get("duty_status") or (tm or {}).get("duty_status") or "OFF_DUTY").upper()
        pstate = str((tm or {}).get("presence_state") or (rep or {}).get("presence_state") or "").upper()
        lat = (rep or {}).get("last_lat") if (rep and rep.get("last_lat") is not None) else (tm or {}).get("last_lat")
        lng = (rep or {}).get("last_lng") if (rep and rep.get("last_lng") is not None) else (tm or {}).get("last_lng")
        acc = (rep or {}).get("last_accuracy_m") if (rep and rep.get("last_accuracy_m") is not None) else (tm or {}).get("last_accuracy_m")
        lbl = str((rep or {}).get("last_label") or (tm or {}).get("last_label") or territory or "")
        ping_at = str((rep or {}).get("last_ping_at") or (tm or {}).get("last_ping_at") or seen_at or "")
        t_cur = active_tickets.get(code)
        if t_cur and t_cur.get("checkin_at") and not t_cur.get("checkout_at"):
            stage = "ON_JOB"
        elif t_cur and (t_cur.get("en_route_at") or pstate == "EN_ROUTE"):
            stage = "EN_ROUTE"
        elif pstate and pstate != "OFFLINE":
            stage = pstate
        elif role != "ENGINEER":
            stage = "AT_DESK" if (age_sec is not None and age_sec <= 300) else "OFFLINE"
        else:
            stage = "ON_DUTY" if duty == "ON_DUTY" else "OFF_DUTY"

        freshness = "LIVE" if (age_sec is not None and age_sec <= 120) else ("RECENT" if (age_sec is not None and age_sec <= 1800) else "OFFLINE")
        if workspace_id.startswith("demo_") and freshness == "OFFLINE":
            freshness = "DEMO_LIVE"
            age_sec = 18
        return {
            "user_code": code,
            "rep_code": code if role == "ENGINEER" else "",
            "full_name": full_name,
            "role": role,
            "role_title": role_title,
            "territory": territory,
            "duty_status": duty,
            "presence_state": stage,
            "freshness": freshness,
            "age_sec": age_sec,
            "is_online": freshness in ("LIVE", "RECENT", "DEMO_LIVE") and stage != "OFFLINE",
            "gps_sharing_enabled": bool((tm or {}).get("gps_sharing_enabled") or (rep or {}).get("gps_sharing_enabled") or (lat is not None and lng is not None)),
            "last_lat": lat,
            "last_lng": lng,
            "last_accuracy_m": acc,
            "last_label": lbl,
            "last_ping_at": ping_at,
            "last_seen_at": seen_at,
            "active_complaint_id": str((t_cur or {}).get("complaint_id") or (tm or {}).get("current_complaint_id") or ""),
            "active_ticket_no": str((t_cur or {}).get("ticket_no") or (tm or {}).get("current_ticket_no") or ""),
            "active_customer_name": str((t_cur or {}).get("customer_name") or (tm or {}).get("current_customer_name") or ""),
            "active_city": str((t_cur or {}).get("city") or ""),
        }

    for tm in tm_rows:
        code = str(tm.get("user_code") or "").strip().upper()
        if not code:
            continue
        seen_codes.add(code)
        role = str(tm.get("role") or "OFFICE").upper()
        presence_list.append(_entry_from_row(code, tm["full_name"], role, tm.get("role_title") or "", tm.get("territory") or "", tm, rep_by_code.get(code)))

    for r in rep_rows:
        code = str(r.get("rep_code") or "").strip().upper()
        if not code or code in seen_codes:
            continue
        presence_list.append(_entry_from_row(code, r["full_name"], "ENGINEER", r.get("role_title") or "Field Engineer", r.get("territory") or "", None, r))

    return presence_list


def _next_ticket_no(conn: sqlite3.Connection, workspace_id: str) -> str:
    rows = conn.execute(
        "SELECT ticket_no FROM field_complaints WHERE workspace_id = ?",
        (workspace_id,),
    ).fetchall()
    max_num = 1000
    for r in rows:
        m = re.search(r"(\d+)$", str(r["ticket_no"] or ""))
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"TKT-{max_num + 1}"


def _find_duplicate_complaints(
    conn: sqlite3.Connection,
    workspace_id: str,
    customer_phone: str,
    serial_no: str,
    product_name: str,
    exclude_cid: str = "",
) -> List[Dict[str, Any]]:
    phone_norm = _normalize_phone_digits(customer_phone)
    ser_clean = (serial_no or "").strip().lower()
    prod_clean = (product_name or "").strip().lower()
    if not phone_norm and not ser_clean:
        return []
    rows = conn.execute(
        """
        SELECT complaint_id, ticket_no, customer_name, customer_phone, product_name, serial_no, status, priority, created_at
        FROM field_complaints
        WHERE workspace_id = ?
          AND COALESCE(archived_at, '') = ''
          AND status NOT IN ('RESOLVED', 'CANCELED')
          AND complaint_id != ?
        """,
        (workspace_id, exclude_cid),
    ).fetchall()
    matches: List[Dict[str, Any]] = []
    for r in rows:
        r_ser = str(r["serial_no"] or "").strip().lower()
        r_phone = _normalize_phone_digits(str(r["customer_phone"] or ""))
        r_prod = str(r["product_name"] or "").strip().lower()
        if ser_clean and r_ser and ser_clean == r_ser:
            matches.append(dict(r))
        elif phone_norm and r_phone == phone_norm and prod_clean and r_prod == prod_clean:
            matches.append(dict(r))
    return matches


def _insert_complaint_items(
    conn: sqlite3.Connection,
    workspace_id: str,
    complaint_id: str,
    items: List[FieldComplaintItemPayload],
    now: str,
) -> Decimal:
    total = Decimal("0.00")
    for it in items:
        qty = _dec2(it.qty)
        rate = _dec2(it.unit_rate_inr)
        gst = _dec2(it.gst_pct)
        base = (qty * rate).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        tax = (base * gst / HUNDRED).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        line_total = (base + tax).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        total += line_total
        conn.execute(
            """
            INSERT INTO field_complaint_items
            (item_id, workspace_id, complaint_id, item_name, sku, qty, unit_rate_inr, gst_pct, line_total_inr, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"ITM-{uuid.uuid4().hex[:8].upper()}",
                workspace_id,
                complaint_id,
                it.item_name.strip(),
                it.sku.strip().upper(),
                str(qty),
                str(rate),
                str(gst),
                str(line_total),
                now,
            ),
        )
    return total.quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def _record_gps_ping_tx(
    conn: sqlite3.Connection,
    ws: str,
    rep: sqlite3.Row,
    event_type: str,
    lat: float,
    lng: float,
    accuracy_m: float,
    location_label: str,
    notes: str,
    now: str,
) -> Tuple[str, str, Dict[str, Any]]:
    dist_km = 0.0
    speed_kmh = 0.0
    verif_status = "VERIFIED_GPS"
    if rep["last_lat"] is not None and rep["last_lng"] is not None:
        dist_km = _haversine_km(float(rep["last_lat"]), float(rep["last_lng"]), lat, lng)
        last_ts_raw = str(rep["last_ping_at"] or "").strip()
        if last_ts_raw:
            prev_dt = _parse_iso(last_ts_raw)
            now_dt = _parse_iso(now)
            if prev_dt and now_dt:
                elapsed_h = max((now_dt - prev_dt).total_seconds(), 1.0) / 3600.0
                speed_kmh = round(dist_km / elapsed_h, 1)

    if dist_km > 2.0 and speed_kmh > 140.0:
        verif_status = "IMPOSSIBLE_SPEED_SPOOF"
    elif accuracy_m > 120.0:
        verif_status = "LOW_GPS_ACCURACY"

    new_duty = "OFF_DUTY" if event_type == "PUNCH_OUT" else "ON_DUTY"
    lbl = location_label.strip() or f"{lat:.4f}, {lng:.4f}"
    ping_id = f"PNG-{uuid.uuid4().hex[:8].upper()}"

    conn.execute(
        """
        UPDATE field_reps
        SET duty_status=?, presence_state=?, last_lat=?, last_lng=?, last_accuracy_m=?, last_label=?, last_ping_at=?, last_seen_at=?
        WHERE rep_id=?
        """,
        (new_duty, "OFFLINE" if event_type == "PUNCH_OUT" else "ON_DUTY", lat, lng, accuracy_m, lbl, now, now, rep["rep_id"]),
    )
    conn.execute(
        """
        UPDATE field_team_members
        SET duty_status=?, presence_state=?, last_lat=?, last_lng=?, last_accuracy_m=?, last_label=?, last_ping_at=?, last_seen_at=?, gps_sharing_enabled=1
        WHERE workspace_id=? AND user_code=?
        """,
        (new_duty, "OFFLINE" if event_type == "PUNCH_OUT" else "ON_DUTY", lat, lng, accuracy_m, lbl, now, now, ws, rep["rep_code"]),
    )
    conn.execute(
        """
        INSERT INTO field_attendance_pings
        (ping_id, workspace_id, rep_id, rep_code, rep_name, event_type, lat, lng, accuracy_m, location_label, notes, distance_from_prev_km, speed_kmh, verification_status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ping_id,
            ws,
            rep["rep_id"],
            rep["rep_code"],
            rep["full_name"],
            event_type,
            lat,
            lng,
            accuracy_m,
            lbl,
            notes.strip(),
            dist_km,
            speed_kmh,
            verif_status,
            now,
        ),
    )
    ping_row = conn.execute("SELECT * FROM field_attendance_pings WHERE ping_id = ?", (ping_id,)).fetchone()
    return ping_id, new_duty, dict(ping_row)


def _asset_expiry_bucket(expiry_date: str, today: datetime) -> Optional[int]:
    raw = (expiry_date or "").strip()
    if not raw:
        return None
    try:
        exp_dt = datetime.fromisoformat(raw[:10]).replace(tzinfo=timezone.utc)
        return (exp_dt.date() - today.date()).days
    except Exception:
        return None


def _safe_actor(explicit: Optional[str], auth: Dict[str, Any]) -> str:
    cleaned = (explicit or "").strip()
    if cleaned and cleaned != "Desk Operator":
        return cleaned
    return str(auth.get("actor_name") or cleaned or "Desk Operator").strip()


# ---------------------------------------------------------------------------
# Pydantic Request Schemas
# ---------------------------------------------------------------------------


class FieldTeamMemberPayload(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    user_code: str = Field(..., min_length=2, max_length=24)
    full_name: str = Field(..., min_length=2, max_length=120)
    role: str = Field("OFFICE", max_length=24)
    role_title: str = Field("", max_length=80)
    territory: str = Field("", max_length=100)
    phone: str = Field("", max_length=32)
    pin: Optional[str] = Field(default=None, min_length=4, max_length=16)
    is_active: bool = True


class FieldTeamMemberUpdateRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    full_name: Optional[str] = Field(default=None, max_length=120)
    role: Optional[str] = Field(default=None, max_length=24)
    role_title: Optional[str] = Field(default=None, max_length=80)
    territory: Optional[str] = Field(default=None, max_length=100)
    phone: Optional[str] = Field(default=None, max_length=32)
    pin: Optional[str] = Field(default=None, min_length=4, max_length=16)
    is_active: Optional[bool] = None


class FieldWorkspaceRegisterRequest(BaseModel):
    workspace_id: str = Field(..., min_length=3, max_length=64)
    company_name: str = Field(..., min_length=2, max_length=120)
    operator_name: str = Field(..., min_length=2, max_length=80)
    pin: str = Field(..., min_length=4, max_length=16)
    team_members: Optional[List[FieldTeamMemberPayload]] = None


class FieldWorkspaceLoginRequest(BaseModel):
    workspace_id: str = Field(..., min_length=2, max_length=64)
    pin: str = Field(..., min_length=4, max_length=16)
    operator_name: Optional[str] = Field(default=None, max_length=80)
    rep_code: Optional[str] = Field(default=None, max_length=24)
    staff_code: Optional[str] = Field(default=None, max_length=24)


class FieldChangePinRequest(BaseModel):
    workspace_id: str = Field(..., min_length=2, max_length=64)
    current_pin: str = Field(..., min_length=4, max_length=16)
    new_pin: str = Field(..., min_length=4, max_length=16)
    revoke_other_sessions: bool = False


class FieldAdminResetPinRequest(BaseModel):
    workspace_id: str = Field(..., min_length=2, max_length=64)
    new_pin: str = Field(..., min_length=4, max_length=16)


class FieldWorkspaceSettingsRequest(BaseModel):
    workspace_id: str = Field(..., min_length=2, max_length=64)
    company_name: Optional[str] = Field(default=None, max_length=120)
    company_gstin: Optional[str] = Field(default=None, max_length=20)
    company_address: Optional[str] = Field(default=None, max_length=240)
    company_phone: Optional[str] = Field(default=None, max_length=32)
    company_upi_vpa: Optional[str] = Field(default=None, max_length=80)
    work_start_hour: Optional[int] = Field(default=None, ge=0, le=23)
    work_end_hour: Optional[int] = Field(default=None, ge=1, le=24)
    work_days: Optional[str] = Field(default=None, max_length=32)
    tz_offset_min: Optional[int] = Field(default=None, ge=-720, le=840)
    notify_telegram: Optional[bool] = None
    invoice_prefix: Optional[str] = Field(default=None, max_length=16)
    invoice_terms: Optional[str] = Field(default=None, max_length=400)


class FieldComplaintAttachmentRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    tag: str = Field("BEFORE", max_length=24)
    filename: str = Field("photo.jpg", max_length=120)
    data_url: str = Field(..., min_length=20, max_length=1_500_000)
    actor_name: str = Field("Field Technician", max_length=80)


class FieldRepCreateRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    rep_code: str = Field(..., min_length=2, max_length=24)
    full_name: str = Field(..., min_length=2, max_length=120)
    role_title: str = Field("Field Executive", max_length=80)
    territory: str = Field(..., min_length=2, max_length=100)
    phone: str = Field("", max_length=32)
    pin: Optional[str] = Field(default=None, min_length=4, max_length=16)


class FieldRepUpdateRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    full_name: Optional[str] = Field(default=None, max_length=120)
    role_title: Optional[str] = Field(default=None, max_length=80)
    territory: Optional[str] = Field(default=None, max_length=100)
    phone: Optional[str] = Field(default=None, max_length=32)
    duty_status: Optional[str] = Field(default=None, max_length=16)
    is_active: Optional[bool] = None
    pin: Optional[str] = Field(default=None, min_length=4, max_length=16)


class FieldPingRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    rep_code: str = Field(..., min_length=2, max_length=24)
    event_type: str = Field("GPS_PING", max_length=24)
    lat: float = Field(..., ge=-90.0, le=90.0)
    lng: float = Field(..., ge=-180.0, le=180.0)
    accuracy_m: float = Field(15.0, ge=0.0, le=50000.0)
    location_label: str = Field("", max_length=160)
    notes: str = Field("", max_length=300)


class FieldLeadCreateRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    company_or_name: str = Field(..., min_length=2, max_length=160)
    sector: str = Field("General B2B", max_length=80)
    city: str = Field("Surat", max_length=80)
    estimated_value_inr: float = Field(50000.0, ge=0.0, le=100000000.0)
    assigned_rep_code: str = Field("REP-01", max_length=24)
    next_action: str = Field("Schedule discovery call", max_length=240)


class FieldLeadUpdateRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    stage: Optional[str] = Field(default=None, max_length=32)
    next_action: Optional[str] = Field(default=None, max_length=240)
    company_or_name: Optional[str] = Field(default=None, max_length=160)
    sector: Optional[str] = Field(default=None, max_length=80)
    city: Optional[str] = Field(default=None, max_length=80)
    estimated_value_inr: Optional[float] = Field(default=None, ge=0.0, le=100000000.0)
    assigned_rep_code: Optional[str] = Field(default=None, max_length=24)


class FieldComplaintItemPayload(BaseModel):
    item_name: str = Field(..., min_length=1, max_length=160)
    sku: str = Field("", max_length=40)
    qty: float = Field(1.0, gt=0.0, le=10000.0)
    unit_rate_inr: float = Field(0.0, ge=0.0, le=10000000.0)
    gst_pct: float = Field(18.0, ge=0.0, le=28.0)


class FieldComplaintItemsReplaceRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    items: List[FieldComplaintItemPayload] = Field(default_factory=list, max_length=50)
    sync_quotation: bool = True
    expected_version: Optional[int] = Field(default=None)
    actor_name: str = Field("Desk Operator", max_length=80)


class FieldComplaintCreateRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    customer_name: str = Field(..., min_length=2, max_length=140)
    customer_phone: str = Field("", max_length=32)
    customer_address: str = Field("", max_length=240)
    city: str = Field("Surat", max_length=80)
    product_name: str = Field(..., min_length=2, max_length=140)
    device_category: str = Field("", max_length=64)
    service_category: str = Field("", max_length=64)
    serial_no: str = Field("", max_length=80)
    issue_summary: str = Field(..., min_length=2, max_length=400)
    status: str = Field("PENDING", max_length=40)
    priority: str = Field("NORMAL", max_length=16)
    assigned_rep_code: str = Field("", max_length=24)
    quotation_amount_inr: float = Field(0.0, ge=0.0, le=100000000.0)
    vendor_or_courier: str = Field("", max_length=160)
    scheduled_at: str = Field("", max_length=80)
    sla_hours: Optional[int] = Field(default=None, ge=1, le=720)
    resolution_notes: str = Field("", max_length=400)
    completion_remarks: str = Field("", max_length=600)
    customer_closure_notes: str = Field("", max_length=600)
    root_cause: str = Field("", max_length=40)
    customer_lat: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    customer_lng: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    items: Optional[List[FieldComplaintItemPayload]] = None
    customer_gstin: str = Field("", max_length=20)
    customer_state_code: str = Field("24", max_length=4)
    payment_status: str = Field("UNPAID", max_length=16)
    payment_mode: str = Field("", max_length=32)
    paid_amount_inr: float = Field(0.0, ge=0.0, le=100000000.0)
    payment_ref: str = Field("", max_length=80)
    billing_type: str = Field("", max_length=24)
    asset_id: str = Field("", max_length=64)
    scheduled_start_at: str = Field("", max_length=32)
    scheduled_duration_min: int = Field(60, ge=15, le=480)
    strict_duplicate_check: bool = False
    actor_name: str = Field("Desk Operator", max_length=80)


class FieldComplaintUpdateRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    status: Optional[str] = Field(default=None, max_length=40)
    priority: Optional[str] = Field(default=None, max_length=16)
    assigned_rep_code: Optional[str] = Field(default=None, max_length=24)
    customer_name: Optional[str] = Field(default=None, max_length=140)
    customer_phone: Optional[str] = Field(default=None, max_length=32)
    customer_address: Optional[str] = Field(default=None, max_length=240)
    city: Optional[str] = Field(default=None, max_length=80)
    product_name: Optional[str] = Field(default=None, max_length=140)
    device_category: Optional[str] = Field(default=None, max_length=64)
    service_category: Optional[str] = Field(default=None, max_length=64)
    serial_no: Optional[str] = Field(default=None, max_length=80)
    issue_summary: Optional[str] = Field(default=None, max_length=400)
    quotation_amount_inr: Optional[float] = Field(default=None, ge=0.0, le=100000000.0)
    vendor_or_courier: Optional[str] = Field(default=None, max_length=160)
    scheduled_at: Optional[str] = Field(default=None, max_length=80)
    scheduled_start_at: Optional[str] = Field(default=None, max_length=32)
    scheduled_duration_min: Optional[int] = Field(default=None, ge=15, le=480)
    billing_type: Optional[str] = Field(default=None, max_length=24)
    asset_id: Optional[str] = Field(default=None, max_length=64)
    resolution_notes: Optional[str] = Field(default=None, max_length=400)
    completion_remarks: Optional[str] = Field(default=None, max_length=600)
    customer_closure_notes: Optional[str] = Field(default=None, max_length=600)
    root_cause: Optional[str] = Field(default=None, max_length=40)
    signature_data: Optional[str] = Field(default=None, max_length=250000)
    customer_lat: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    customer_lng: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    customer_gstin: Optional[str] = Field(default=None, max_length=20)
    customer_state_code: Optional[str] = Field(default=None, max_length=4)
    payment_status: Optional[str] = Field(default=None, max_length=16)
    payment_mode: Optional[str] = Field(default=None, max_length=32)
    paid_amount_inr: Optional[float] = Field(default=None, ge=0.0, le=100000000.0)
    payment_ref: Optional[str] = Field(default=None, max_length=80)
    checklist_json: Optional[str] = Field(default=None, max_length=8000)
    signed_by_name: Optional[str] = Field(default=None, max_length=120)
    expected_version: Optional[int] = Field(default=None)
    actor_name: str = Field("Desk Operator", max_length=80)
    history_note: Optional[str] = Field(default=None, max_length=300)


class FieldComplaintVisitEventRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    event_action: str = Field(..., max_length=24)  # EN_ROUTE | CHECK_IN | CHECK_OUT | COMPLETE
    rep_code: str = Field("", max_length=24)
    lat: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    lng: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    accuracy_m: float = Field(15.0, ge=0.0, le=50000.0)
    location_label: str = Field("", max_length=160)
    notes: str = Field("", max_length=300)
    root_cause: Optional[str] = Field(default=None, max_length=40)
    signature_data: Optional[str] = Field(default=None, max_length=250000)
    signed_by_name: Optional[str] = Field(default=None, max_length=120)
    checklist_json: Optional[str] = Field(default=None, max_length=8000)
    closure_otp: str = Field("", max_length=12)
    resolution_notes: Optional[str] = Field(default=None, max_length=400)
    completion_remarks: Optional[str] = Field(default=None, max_length=600)
    customer_closure_notes: Optional[str] = Field(default=None, max_length=600)
    enforce_signoff: bool = False
    expected_version: Optional[int] = Field(default=None)
    payment_status: Optional[str] = Field(default=None, max_length=16)
    payment_mode: Optional[str] = Field(default=None, max_length=32)
    paid_amount_inr: Optional[float] = Field(default=None, ge=0.0, le=100000000.0)
    payment_ref: Optional[str] = Field(default=None, max_length=80)
    deduct_stock: bool = False
    actor_name: str = Field("Field Technician", max_length=80)


class FieldTeamPresetEnrollRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    members: List[FieldTeamMemberPayload] = Field(..., min_length=1, max_length=50)


class FieldPublicOtpRevealRequest(BaseModel):
    phone_last4: str = Field(..., min_length=4, max_length=8)


class FieldWorkspaceRestoreRequest(BaseModel):
    workspace_id: str = Field(..., min_length=2, max_length=64)
    backup: Dict[str, Any] = Field(...)


class FieldComplaintMergeRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    target_complaint_id: str = Field(..., min_length=2, max_length=64)
    note: str = Field("", max_length=240)
    actor_name: str = Field("Desk Operator", max_length=80)


class FieldPushToBooksRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    books_company_id: str = Field("", max_length=64)
    gst_rate: float = Field(18.0, ge=0.0, le=28.0)
    party_gstin: str = Field("", max_length=20)
    party_state_code: str = Field("", max_length=4)
    actor_name: str = Field("Desk Operator", max_length=80)


class FieldPublicQuoteApprovalRequest(BaseModel):
    action: str = Field("APPROVE", max_length=16)  # APPROVE | DECLINE
    customer_name: str = Field("", max_length=120)
    phone_last4: str = Field("", max_length=8)
    note: str = Field("", max_length=300)


class FieldPublicCsatRequest(BaseModel):
    rating: int = Field(..., ge=1, le=5)
    comment: str = Field("", max_length=400)
    phone_last4: str = Field("", max_length=8)


class FieldServiceProductCreateRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    customer_name: str = Field(..., min_length=2, max_length=140)
    customer_phone: str = Field("", max_length=32)
    product_name: str = Field(..., min_length=2, max_length=140)
    device_category: str = Field("", max_length=64)
    brand_model: str = Field("", max_length=100)
    serial_no: str = Field("", max_length=80)
    amc_status: str = Field("IN_WARRANTY", max_length=32)
    expiry_date: str = Field("", max_length=32)
    site_address: str = Field("", max_length=240)
    amc_value_inr: float = Field(0.0, ge=0.0, le=100000000.0)
    pm_frequency: str = Field("NONE", max_length=24)
    next_pm_date: str = Field("", max_length=32)
    notes: str = Field("", max_length=300)


class FieldServiceProductUpdateRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    customer_name: Optional[str] = Field(default=None, max_length=140)
    customer_phone: Optional[str] = Field(default=None, max_length=32)
    product_name: Optional[str] = Field(default=None, max_length=140)
    device_category: Optional[str] = Field(default=None, max_length=64)
    brand_model: Optional[str] = Field(default=None, max_length=100)
    serial_no: Optional[str] = Field(default=None, max_length=80)
    amc_status: Optional[str] = Field(default=None, max_length=32)
    expiry_date: Optional[str] = Field(default=None, max_length=32)
    site_address: Optional[str] = Field(default=None, max_length=240)
    amc_value_inr: Optional[float] = Field(default=None, ge=0.0, le=100000000.0)
    pm_frequency: Optional[str] = Field(default=None, max_length=24)
    next_pm_date: Optional[str] = Field(default=None, max_length=32)
    last_pm_date: Optional[str] = Field(default=None, max_length=32)
    notes: Optional[str] = Field(default=None, max_length=300)


class FieldCustomOptionCreateRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    option_group: str = Field(..., max_length=40)
    label: str = Field(..., min_length=2, max_length=80)
    option_code: str = Field("", max_length=40)
    color_tone: str = Field("blue", max_length=24)
    sort_order: int = Field(100, ge=0, le=9999)
    actor_name: str = Field("Desk Operator", max_length=80)


class FieldCustomOptionUpdateRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    label: Optional[str] = Field(default=None, max_length=80)
    color_tone: Optional[str] = Field(default=None, max_length=24)
    sort_order: Optional[int] = Field(default=None, ge=0, le=9999)
    is_active: Optional[bool] = None


class FieldPresenceHeartbeatRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    presence_state: str = Field("ONLINE", max_length=24)
    duty_status: Optional[str] = Field(default=None, max_length=24)
    gps_sharing_enabled: Optional[bool] = None
    lat: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    lng: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    accuracy_m: float = Field(20.0, ge=0.0, le=50000.0)
    location_label: str = Field("", max_length=160)
    current_complaint_id: Optional[str] = Field(default=None, max_length=64)


class FieldSwitchUserRequest(BaseModel):
    workspace_id: str = Field(..., min_length=2, max_length=64)
    staff_code: str = Field("", max_length=24)
    pin: str = Field(..., min_length=4, max_length=16)


class FieldPricebookItemRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    sku: str = Field(..., min_length=2, max_length=40)
    item_name: str = Field(..., min_length=2, max_length=160)
    category: str = Field("Spares", max_length=64)
    item_type: str = Field("PART", max_length=16)  # PART | SERVICE
    unit: str = Field("Nos", max_length=20)
    unit_rate_inr: float = Field(0.0, ge=0.0, le=10000000.0)
    gst_pct: float = Field(18.0, ge=0.0, le=28.0)
    hsn_sac: str = Field("847330", max_length=16)


class FieldCustomerUpsertRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    customer_key: str = Field("", max_length=120)
    customer_name: str = Field(..., min_length=2, max_length=140)
    customer_phone: str = Field("", max_length=32)
    customer_email: str = Field("", max_length=120)
    customer_address: str = Field("", max_length=240)
    city: str = Field("Surat", max_length=80)
    customer_gstin: str = Field("", max_length=20)
    customer_state_code: str = Field("24", max_length=4)
    notes: str = Field("", max_length=400)


class FieldComplaintBulkActionRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    complaint_ids: List[str] = Field(..., min_length=1, max_length=100)
    assigned_rep_code: Optional[str] = Field(default=None, max_length=24)
    status: Optional[str] = Field(default=None, max_length=32)
    priority: Optional[str] = Field(default=None, max_length=16)
    scheduled_start_at: Optional[str] = Field(default=None, max_length=32)
    actor_name: str = Field("Desk Operator", max_length=80)


class FieldNotificationSendRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    template_key: str = Field("TICKET_LOGGED", max_length=32)
    channel: str = Field("WHATSAPP_LINK", max_length=24)
    recipient_phone: str = Field("", max_length=32)
    custom_note: str = Field("", max_length=500)
    public_base_url: str = Field("https://algorise-ai.com/crm.html", max_length=200)
    actor_name: str = Field("Desk Operator", max_length=80)


class FieldGeneratePmRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    assigned_rep_code: str = Field("", max_length=24)
    actor_name: str = Field("AMC Scheduler", max_length=80)


class FieldComplaintBulkRow(BaseModel):
    customer_name: str = Field(..., min_length=2, max_length=140)
    customer_phone: str = Field("", max_length=32)
    customer_address: str = Field("", max_length=240)
    city: str = Field("Surat", max_length=80)
    product_name: str = Field("General Device", min_length=1, max_length=140)
    serial_no: str = Field("", max_length=80)
    issue_summary: str = Field("Imported service ticket", min_length=1, max_length=400)
    status: str = Field("PENDING", max_length=32)
    priority: str = Field("NORMAL", max_length=16)
    assigned_rep_code: str = Field("", max_length=24)
    quotation_amount_inr: float = Field(0.0, ge=0.0, le=100000000.0)


class FieldComplaintBulkImportRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    actor_name: str = Field("Desk Operator", max_length=80)
    items: List[FieldComplaintBulkRow] = Field(..., min_length=1, max_length=200)


# ---------------------------------------------------------------------------
# Workspace Auth, Multi-User Session & Backup Endpoints
# ---------------------------------------------------------------------------


@router.post("/workspace/register")
async def register_field_workspace(req: FieldWorkspaceRegisterRequest) -> Dict[str, Any]:
    ws = _validate_workspace_id(req.workspace_id)
    if ws.lower().startswith("demo_"):
        raise HTTPException(
            status_code=400,
            detail="Production workspace IDs must not start with 'demo_'",
        )
    salt_hex = secrets.token_bytes(16).hex()
    pin_hash = _hash_pin(req.pin.strip(), salt_hex)
    session_token = f"fld_{secrets.token_urlsafe(24)}"
    token_hash = _hash_token(session_token)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    exp = (now_dt + timedelta(days=SESSION_TTL_DAYS)).isoformat()

    with _connect() as conn:
        exists = conn.execute(
            "SELECT 1 FROM field_workspaces WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
        if exists:
            raise HTTPException(status_code=409, detail=f"Workspace '{ws}' already exists; sign in instead")
        conn.execute(
            """
            INSERT INTO field_workspaces
            (workspace_id, company_name, operator_name, pin_salt, pin_hash, session_token_hash, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ws, req.company_name.strip(), req.operator_name.strip(), salt_hex, pin_hash, "", now, now),
        )
        conn.execute(
            """
            INSERT INTO field_sessions
            (token_hash, workspace_id, operator_name, role, rep_code, created_at, expires_at)
            VALUES (?, ?, ?, 'OWNER', '', ?, ?)
            """,
            (token_hash, ws, req.operator_name.strip(), now, exp),
        )
        enrolled_team: List[Dict[str, Any]] = []
        if req.team_members:
            for tm in req.team_members:
                enrolled_team.append(
                    _upsert_team_member_tx(
                        conn,
                        ws,
                        tm.user_code,
                        tm.full_name,
                        tm.role,
                        role_title=tm.role_title,
                        territory=tm.territory,
                        phone=tm.phone,
                        pin=tm.pin,
                        is_active=tm.is_active,
                        now=now,
                    )
                )
        conn.commit()
    return {
        "registered": True,
        "workspace_id": ws,
        "company_name": req.company_name.strip(),
        "operator_name": req.operator_name.strip(),
        "role": "OWNER",
        "rep_code": "",
        "session_key": session_token,
        "team_members": enrolled_team,
    }


@router.get("/workspace/directory")
async def get_workspace_staff_directory(
    workspace_id: str = Query(..., max_length=64),
) -> Dict[str, Any]:
    """Return non-PII staff cards for professional mobile/desktop role selection."""
    ws = _validate_workspace_id(workspace_id)
    now_dt = datetime.now(timezone.utc)
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        ws_row = conn.execute(
            "SELECT workspace_id, company_name, operator_name FROM field_workspaces WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
        if not ws_row and not ws.startswith("demo_"):
            raise HTTPException(status_code=404, detail=f"Workspace '{ws}' not found")
        tm_rows = conn.execute(
            """
            SELECT user_code, full_name, role, role_title, territory, duty_status, presence_state, pin_hash, last_seen_at
            FROM field_team_members
            WHERE workspace_id = ? AND is_active = 1
            ORDER BY CASE role WHEN 'ADMIN' THEN 0 WHEN 'OFFICE' THEN 1 ELSE 2 END, user_code ASC
            """,
            (ws,),
        ).fetchall()
        rep_rows = conn.execute(
            "SELECT rep_code, full_name, role_title, territory, duty_status, presence_state, pin_hash, last_seen_at FROM field_reps WHERE workspace_id = ? AND is_active = 1 ORDER BY rep_code ASC",
            (ws,),
        ).fetchall()

    is_demo = ws.startswith("demo_")
    staff: List[Dict[str, Any]] = []
    seen = set()
    for r in tm_rows:
        code = str(r["user_code"] or "").strip().upper()
        if not code:
            continue
        seen.add(code)
        staff.append({
            "staff_code": code,
            "full_name": r["full_name"],
            "role": str(r["role"] or "OFFICE").upper(),
            "role_title": r["role_title"] or "",
            "territory": r["territory"] or "",
            "duty_status": str(r["duty_status"] or "OFF_DUTY").upper(),
            "presence_state": str(r["presence_state"] or "OFFLINE").upper(),
            "has_pin": True if is_demo else bool(r["pin_hash"]),
        })
    for r in rep_rows:
        code = str(r["rep_code"] or "").strip().upper()
        if not code or code in seen:
            continue
        staff.append({
            "staff_code": code,
            "full_name": r["full_name"],
            "role": "ENGINEER",
            "role_title": r["role_title"] or "Field Service Engineer",
            "territory": r["territory"] or "",
            "duty_status": str(r["duty_status"] or "OFF_DUTY").upper(),
            "presence_state": str(r["presence_state"] or "OFFLINE").upper(),
            "has_pin": True if is_demo else bool(r["pin_hash"]),
        })
    return {
        "workspace_id": ws,
        "company_name": ws_row["company_name"] if ws_row else "Algorise FieldCRM Demo",
        "owner_name": ws_row["operator_name"] if ws_row else "Ritesh Desai",
        "is_demo": is_demo,
        "requires_pin": not is_demo,
        "server_time": now_dt.isoformat(),
        "staff": staff,
    }


@router.post("/workspace/login")
async def login_field_workspace(
    req: FieldWorkspaceLoginRequest,
    request: Request,
) -> Dict[str, Any]:
    ws = _validate_workspace_id(req.workspace_id)
    req_rep = (req.staff_code or req.rep_code or "").strip().upper()
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    if ws.lower().startswith("demo_"):
        demo_role = "OWNER"
        demo_op = (req.operator_name or "Ritesh Desai").strip()
        demo_rep = req_rep
        if req_rep:
            with _connect() as conn:
                _ensure_field_workspace(conn, ws)
                tm = conn.execute(
                    "SELECT full_name, role, rep_code FROM field_team_members WHERE workspace_id = ? AND user_code = ?",
                    (ws, req_rep),
                ).fetchone()
                if tm:
                    t_role = str(tm["role"] or "OFFICE").upper()
                    demo_role = "TECHNICIAN" if t_role == "ENGINEER" else t_role
                    demo_op = (req.operator_name or tm["full_name"]).strip()
                    demo_rep = tm["rep_code"] or (req_rep if demo_role == "TECHNICIAN" else "")
                    conn.execute(
                        "UPDATE field_team_members SET last_seen_at = ?, presence_state = ? WHERE workspace_id = ? AND user_code = ?",
                        (now, "AT_DESK" if demo_role != "TECHNICIAN" else "ON_DUTY", ws, req_rep),
                    )
                    conn.commit()
        return {
            "authenticated": True,
            "workspace_id": ws,
            "company_name": "Algorise FieldCRM Demo",
            "operator_name": demo_op,
            "role": demo_role,
            "user_code": req_rep,
            "rep_code": demo_rep,
            "session_key": "",
        }

    client_host = _get_client_ip(request)
    allowed, limit_info = await rate_limiter.check_rate_limit(
        f"field_login:{ws}:{client_host}",
        limit=15,
        window=60,
    )
    if not allowed:
        retry = limit_info.get("retry_after", 60)
        raise HTTPException(
            status_code=429,
            detail=f"Too many login attempts for workspace '{ws}'. Retry in {retry}s.",
        )

    exp = (now_dt + timedelta(days=SESSION_TTL_DAYS)).isoformat()
    session_token = f"fld_{secrets.token_urlsafe(24)}"
    token_hash = _hash_token(session_token)
    pin_val = req.pin.strip()
    lock_key = _lock_key_for_login(ws, req_rep, client_host)
    pending_evt: Optional[Dict[str, Any]] = None

    with _connect() as conn:
        _assert_not_login_locked(conn, lock_key, now_dt)
        row = conn.execute(
            "SELECT * FROM field_workspaces WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Workspace '{ws}' not found")

        role = "OWNER"
        rep_code_logged = ""
        user_code_logged = ""
        op_name = str(row["operator_name"] or "Owner").strip()
        auth_ok = False

        if req_rep:
            tm = conn.execute(
                "SELECT * FROM field_team_members WHERE workspace_id = ? AND user_code = ?",
                (ws, req_rep),
            ).fetchone()
            if tm:
                if not int(tm["is_active"] if tm["is_active"] is not None else 1):
                    raise HTTPException(status_code=403, detail=f"Staff account {req_rep} is disabled")
                t_role = str(tm["role"] or "OFFICE").upper()
                resolved_role = "TECHNICIAN" if t_role == "ENGINEER" else t_role
                if not (tm["pin_hash"] and tm["pin_salt"]):
                    _record_login_failure(conn, lock_key, now_dt)
                    raise HTTPException(
                        status_code=403,
                        detail=f"Personal 4+ digit PIN not set for {req_rep}. Ask Admin to set their PIN in Team Access.",
                    )
                if not hmac.compare_digest(_hash_pin(pin_val, tm["pin_salt"]), tm["pin_hash"]):
                    fails = _record_login_failure(conn, lock_key, now_dt)
                    if fails >= 5:
                        raise HTTPException(
                            status_code=429,
                            detail="Too many wrong PIN attempts — account locked for 15 minutes.",
                        )
                    rem_tries = max(0, 5 - fails)
                    raise HTTPException(
                        status_code=401,
                        detail=f"Invalid PIN for {req_rep}" + (f" ({rem_tries} attempt(s) left before 15m lock)" if fails >= 2 and rem_tries > 0 else ""),
                    )
                auth_ok = True
                role = resolved_role
                user_code_logged = req_rep
                rep_code_logged = (tm["rep_code"] or (req_rep if resolved_role == "TECHNICIAN" else "")).upper()
                op_name = str(tm["full_name"] or req_rep).strip()
            else:
                rep = conn.execute(
                    "SELECT * FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
                    (ws, req_rep),
                ).fetchone()
                if not rep or not int(rep["is_active"] if rep["is_active"] is not None else 1):
                    raise HTTPException(status_code=401, detail=f"Active staff/technician {req_rep} not found")
                if not (rep["pin_hash"] and rep["pin_salt"]):
                    _record_login_failure(conn, lock_key, now_dt)
                    raise HTTPException(
                        status_code=403,
                        detail=f"Personal 4+ digit PIN not set for {req_rep}. Ask Admin to set their PIN in Team Access.",
                    )
                if not hmac.compare_digest(_hash_pin(pin_val, rep["pin_salt"]), rep["pin_hash"]):
                    fails = _record_login_failure(conn, lock_key, now_dt)
                    if fails >= 5:
                        raise HTTPException(
                            status_code=429,
                            detail="Too many wrong PIN attempts — account locked for 15 minutes.",
                        )
                    raise HTTPException(status_code=401, detail=f"Invalid PIN for {req_rep}")
                auth_ok = True
                role = "TECHNICIAN"
                user_code_logged = req_rep
                rep_code_logged = req_rep
                op_name = str(rep["full_name"] or req_rep).strip()

        if not auth_ok:
            candidate_hash = _hash_pin(pin_val, row["pin_salt"])
            if not hmac.compare_digest(candidate_hash, row["pin_hash"]):
                fails = _record_login_failure(conn, lock_key, now_dt)
                if fails >= 5:
                    raise HTTPException(
                        status_code=429,
                        detail="Too many wrong PIN attempts — account locked for 15 minutes.",
                    )
                rem_tries = max(0, 5 - fails)
                raise HTTPException(
                    status_code=401,
                    detail="Invalid workspace PIN" + (f" ({rem_tries} attempt(s) left before 15m lock)" if fails >= 2 and rem_tries > 0 else ""),
                )

        _clear_login_failures(conn, lock_key)
        conn.execute("DELETE FROM field_sessions WHERE workspace_id = ? AND expires_at < ?", (ws, now))
        conn.execute(
            """
            INSERT INTO field_sessions
            (token_hash, workspace_id, operator_name, role, rep_code, user_code, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (token_hash, ws, op_name, role, rep_code_logged, user_code_logged, now, exp),
        )
        conn.execute(
            "UPDATE field_workspaces SET updated_at = ? WHERE workspace_id = ?",
            (now, ws),
        )
        presence_code = user_code_logged or rep_code_logged
        if presence_code:
            p_st = "ON_DUTY" if role == "TECHNICIAN" else "AT_DESK"
            conn.execute(
                "UPDATE field_team_members SET last_seen_at = ?, presence_state = CASE WHEN COALESCE(presence_state, 'OFFLINE') = 'OFFLINE' THEN ? ELSE presence_state END WHERE workspace_id = ? AND user_code = ?",
                (now, p_st, ws, presence_code),
            )
            if rep_code_logged:
                conn.execute(
                    "UPDATE field_reps SET last_seen_at = ?, presence_state = CASE WHEN COALESCE(presence_state, 'OFFLINE') = 'OFFLINE' THEN 'ON_DUTY' ELSE presence_state END WHERE workspace_id = ? AND rep_code = ?",
                    (now, ws, rep_code_logged),
                )
            pending_evt = _emit_field_sync_event(
                conn, ws, "presence.updated", "presence", presence_code,
                rep_code=rep_code_logged, actor_name=op_name,
                payload={"user_code": presence_code, "presence_state": p_st, "last_seen_at": now},
                created_at=now,
            )
        conn.commit()
    if pending_evt:
        _broadcast_field_sync_event(ws, pending_evt)
    return {
        "authenticated": True,
        "workspace_id": ws,
        "company_name": row["company_name"],
        "operator_name": op_name,
        "role": role,
        "user_code": user_code_logged,
        "rep_code": rep_code_logged,
        "session_key": session_token,
    }


@router.post("/workspace/switch-user")
async def switch_workspace_user(
    req: FieldSwitchUserRequest,
    request: Request,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Authenticate target staff member cleanly and revoke previous session token if valid."""
    old_ws = _validate_workspace_id(req.workspace_id)
    login_req = FieldWorkspaceLoginRequest(
        workspace_id=req.workspace_id,
        pin=req.pin,
        staff_code=req.staff_code or "",
        rep_code=req.staff_code or "",
    )
    result = await login_field_workspace(login_req, request)
    if not old_ws.startswith("demo_") and x_algorise_key:
        old_hash = _hash_token(x_algorise_key)
        with _connect() as conn:
            conn.execute(
                "DELETE FROM field_sessions WHERE workspace_id = ? AND token_hash = ?",
                (old_ws, old_hash),
            )
            conn.commit()
    return result


@router.get("/workspace/sessions")
async def list_workspace_sessions(
    workspace_id: str = Query(..., max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key)
    _require_admin(auth, "inspect active mobile and desktop sessions")
    now_iso = datetime.now(timezone.utc).isoformat()
    caller_hash = str(auth.get("token_hash") or "")
    with _connect() as conn:
        conn.execute("DELETE FROM field_sessions WHERE workspace_id = ? AND expires_at < ?", (ws, now_iso))
        rows = conn.execute(
            "SELECT token_hash, operator_name, role, rep_code, user_code, created_at, expires_at FROM field_sessions WHERE workspace_id = ? ORDER BY created_at DESC",
            (ws,),
        ).fetchall()
        conn.commit()
    sessions = [
        {
            "session_id": str(r["token_hash"])[:12],
            "operator_name": r["operator_name"],
            "role": r["role"],
            "rep_code": r["rep_code"] or "",
            "user_code": r["user_code"] or "",
            "created_at": r["created_at"],
            "expires_at": r["expires_at"],
            "is_current": bool(caller_hash and r["token_hash"] == caller_hash),
        }
        for r in rows
    ]
    return {"workspace_id": ws, "sessions": sessions}


@router.delete("/workspace/sessions/{session_id}")
async def revoke_workspace_session(
    session_id: str,
    workspace_id: str = Query(..., max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key, write=True)
    _require_admin(auth, "revoke active device sessions")
    sid = session_id.strip()
    caller_hash = str(auth.get("token_hash") or "")
    with _connect() as conn:
        if sid.upper() == "ALL_OTHERS":
            cur = conn.execute(
                "DELETE FROM field_sessions WHERE workspace_id = ? AND token_hash != ?",
                (ws, caller_hash),
            )
            revoked = cur.rowcount
        else:
            if len(sid) < 8 or not re.match(r"^[0-9a-fA-F]+$", sid):
                raise HTTPException(status_code=400, detail="Invalid session_id prefix")
            cur = conn.execute(
                "DELETE FROM field_sessions WHERE workspace_id = ? AND token_hash LIKE ?",
                (ws, f"{sid.lower()}%"),
            )
            revoked = cur.rowcount
        conn.commit()
    return {"revoked": revoked, "workspace_id": ws}


@router.post("/workspace/logout")
async def logout_field_workspace(
    workspace_id: str = Query(..., max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = _validate_workspace_id(workspace_id)
    now = datetime.now(timezone.utc).isoformat()
    pending_evt: Optional[Dict[str, Any]] = None
    if not ws.startswith("demo_") and x_algorise_key:
        tok_hash = _hash_token(x_algorise_key)
        with _connect() as conn:
            sess = conn.execute(
                "SELECT operator_name, rep_code, user_code FROM field_sessions WHERE workspace_id = ? AND token_hash = ?",
                (ws, tok_hash),
            ).fetchone()
            conn.execute(
                "DELETE FROM field_sessions WHERE workspace_id = ? AND token_hash = ?",
                (ws, tok_hash),
            )
            conn.execute(
                "UPDATE field_workspaces SET session_token_hash = '', updated_at = ? WHERE workspace_id = ? AND session_token_hash = ?",
                (now, ws, tok_hash),
            )
            if sess:
                ucode = str(sess["user_code"] or sess["rep_code"] or "").strip().upper()
                if ucode:
                    conn.execute(
                        "UPDATE field_team_members SET presence_state = 'OFFLINE', last_seen_at = ? WHERE workspace_id = ? AND user_code = ?",
                        (now, ws, ucode),
                    )
                    conn.execute(
                        "UPDATE field_reps SET presence_state = 'OFFLINE', last_seen_at = ? WHERE workspace_id = ? AND rep_code = ?",
                        (now, ws, ucode),
                    )
                    pending_evt = _emit_field_sync_event(
                        conn, ws, "presence.updated", "presence", ucode,
                        rep_code=str(sess["rep_code"] or ""), actor_name=str(sess["operator_name"] or "User"),
                        payload={"user_code": ucode, "presence_state": "OFFLINE", "last_seen_at": now},
                        created_at=now,
                    )
            conn.commit()
    if pending_evt:
        _broadcast_field_sync_event(ws, pending_evt)
    return {"logged_out": True, "workspace_id": ws}


@router.post("/workspace/change-pin")
async def change_workspace_pin(
    req: FieldChangePinRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    if ws.startswith("demo_"):
        raise HTTPException(status_code=400, detail="Cannot change PIN on shared demo sandbox")
    _require_admin(auth, "rotate workspace master PIN")
    caller_hash = _hash_token(x_algorise_key)
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM field_workspaces WHERE workspace_id = ?", (ws,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Workspace not found")
        if not hmac.compare_digest(_hash_pin(req.current_pin.strip(), row["pin_salt"]), row["pin_hash"]):
            raise HTTPException(status_code=401, detail="Current PIN does not match")
        new_salt = secrets.token_bytes(16).hex()
        new_hash = _hash_pin(req.new_pin.strip(), new_salt)
        conn.execute(
            "UPDATE field_workspaces SET pin_salt = ?, pin_hash = ?, updated_at = ? WHERE workspace_id = ?",
            (new_salt, new_hash, now, ws),
        )
        if req.revoke_other_sessions:
            conn.execute(
                "DELETE FROM field_sessions WHERE workspace_id = ? AND token_hash != ?",
                (ws, caller_hash),
            )
        conn.commit()
    return {"updated": True, "workspace_id": ws, "revoked_other_sessions": req.revoke_other_sessions}


@router.post("/admin/workspace/reset-pin")
async def admin_reset_field_workspace_pin(
    req: FieldAdminResetPinRequest,
    x_admin_key: str = Header("", alias="X-Admin-Key"),
) -> Dict[str, Any]:
    verify_admin_key(x_admin_key, get_settings().admin_secret)
    ws = _validate_workspace_id(req.workspace_id)
    now = datetime.now(timezone.utc).isoformat()
    new_salt = secrets.token_bytes(16).hex()
    new_hash = _hash_pin(req.new_pin.strip(), new_salt)
    with _connect() as conn:
        row = conn.execute("SELECT 1 FROM field_workspaces WHERE workspace_id = ?", (ws,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Workspace '{ws}' not found")
        conn.execute(
            "UPDATE field_workspaces SET pin_salt = ?, pin_hash = ?, session_token_hash = '', updated_at = ? WHERE workspace_id = ?",
            (new_salt, new_hash, now, ws),
        )
        conn.execute("DELETE FROM field_sessions WHERE workspace_id = ?", (ws,))
        conn.commit()
    return {"reset": True, "workspace_id": ws}


@router.patch("/workspace/settings")
async def update_workspace_settings(
    req: FieldWorkspaceSettingsRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_admin(auth, "modify company branding and settings")
    if ws.startswith("demo_"):
        raise HTTPException(status_code=400, detail="Register a live workspace to save custom company branding")
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM field_workspaces WHERE workspace_id = ?", (ws,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Workspace not found")
        w_start = int(req.work_start_hour) if req.work_start_hour is not None else int(row["work_start_hour"] if row["work_start_hour"] is not None else 9)
        w_end = int(req.work_end_hour) if req.work_end_hour is not None else int(row["work_end_hour"] if row["work_end_hour"] is not None else 19)
        if w_end <= w_start:
            raise HTTPException(status_code=400, detail="work_end_hour must be greater than work_start_hour")
        conn.execute(
            """
            UPDATE field_workspaces
            SET company_name=?, company_gstin=?, company_address=?, company_phone=?, company_upi_vpa=?,
                work_start_hour=?, work_end_hour=?, work_days=?, tz_offset_min=?, notify_telegram=?,
                invoice_prefix=?, invoice_terms=?, updated_at=?
            WHERE workspace_id=?
            """,
            (
                req.company_name.strip() if req.company_name is not None else row["company_name"],
                req.company_gstin.strip().upper() if req.company_gstin is not None else (row["company_gstin"] or ""),
                req.company_address.strip() if req.company_address is not None else (row["company_address"] or ""),
                req.company_phone.strip() if req.company_phone is not None else (row["company_phone"] or ""),
                req.company_upi_vpa.strip() if req.company_upi_vpa is not None else (row["company_upi_vpa"] or ""),
                w_start,
                w_end,
                req.work_days.strip() if req.work_days is not None else (row["work_days"] or "0,1,2,3,4,5"),
                int(req.tz_offset_min) if req.tz_offset_min is not None else int(row["tz_offset_min"] if row["tz_offset_min"] is not None else 330),
                (1 if req.notify_telegram else 0) if req.notify_telegram is not None else int(row["notify_telegram"] or 0),
                (req.invoice_prefix.strip().upper() or "CRM") if req.invoice_prefix is not None else (row["invoice_prefix"] or "CRM"),
                req.invoice_terms.strip() if req.invoice_terms is not None else (row["invoice_terms"] or ""),
                now,
                ws,
            ),
        )
        conn.commit()
        updated = conn.execute(
            """
            SELECT workspace_id, company_name, operator_name, company_gstin, company_address, company_phone, company_upi_vpa,
                   work_start_hour, work_end_hour, work_days, tz_offset_min, notify_telegram, invoice_prefix, invoice_terms
            FROM field_workspaces WHERE workspace_id = ?
            """,
            (ws,),
        ).fetchone()
    return {"updated": True, "workspace": dict(updated)}


@router.get("/workspace/backup")
async def export_workspace_backup(
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key)
    _require_admin(auth, "export full workspace backup data")
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        ws_row = conn.execute(
            """
            SELECT workspace_id, company_name, operator_name, company_gstin, company_address, company_phone, company_upi_vpa,
                   work_start_hour, work_end_hour, work_days, tz_offset_min, notify_telegram, invoice_prefix, invoice_terms, created_at, updated_at
            FROM field_workspaces WHERE workspace_id = ?
            """,
            (ws,),
        ).fetchone()
        reps = [
            {k: v for k, v in dict(r).items() if k not in ("pin_salt", "pin_hash")}
            for r in conn.execute("SELECT * FROM field_reps WHERE workspace_id = ?", (ws,)).fetchall()
        ]
        complaints = [
            dict(r) for r in conn.execute("SELECT * FROM field_complaints WHERE workspace_id = ?", (ws,)).fetchall()
        ]
        items = [
            dict(r) for r in conn.execute("SELECT * FROM field_complaint_items WHERE workspace_id = ?", (ws,)).fetchall()
        ]
        history = [
            dict(r) for r in conn.execute("SELECT * FROM field_complaint_history WHERE workspace_id = ?", (ws,)).fetchall()
        ]
        attachments = [
            dict(r) for r in conn.execute("SELECT * FROM field_complaint_attachments WHERE workspace_id = ?", (ws,)).fetchall()
        ]
        products = [
            dict(r) for r in conn.execute("SELECT * FROM field_service_products WHERE workspace_id = ?", (ws,)).fetchall()
        ]
        leads = [
            dict(r) for r in conn.execute("SELECT * FROM field_leads WHERE workspace_id = ?", (ws,)).fetchall()
        ]
        pings = [
            dict(r) for r in conn.execute("SELECT * FROM field_attendance_pings WHERE workspace_id = ?", (ws,)).fetchall()
        ]
        pricebook = [
            dict(r) for r in conn.execute("SELECT * FROM field_pricebook_items WHERE workspace_id = ?", (ws,)).fetchall()
        ]
        customers = [
            dict(r) for r in conn.execute("SELECT * FROM field_customers WHERE workspace_id = ?", (ws,)).fetchall()
        ]
        notifications = [
            dict(r) for r in conn.execute("SELECT * FROM field_notification_logs WHERE workspace_id = ?", (ws,)).fetchall()
        ]
        team_members = [
            {k: v for k, v in dict(r).items() if k not in ("pin_salt", "pin_hash")}
            for r in conn.execute("SELECT * FROM field_team_members WHERE workspace_id = ?", (ws,)).fetchall()
        ]
        custom_options = [
            dict(r) for r in conn.execute("SELECT * FROM field_custom_options WHERE workspace_id = ?", (ws,)).fetchall()
        ]
    return {
        "schema_version": "field_crm_backup_v3",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "workspace_id": ws,
        "workspace": dict(ws_row) if ws_row else {"workspace_id": ws, "company_name": ws},
        "reps": reps,
        "team_members": team_members,
        "complaints": complaints,
        "complaint_items": items,
        "complaint_history": history,
        "complaint_attachments": attachments,
        "service_products": products,
        "leads": leads,
        "attendance_pings": pings,
        "pricebook_items": pricebook,
        "customers": customers,
        "notification_logs": notifications,
        "custom_options": custom_options,
    }


@router.post("/workspace/restore")
async def restore_workspace_backup(
    req: FieldWorkspaceRestoreRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Restore a FieldCRM JSON backup snapshot transactionally (Admin only)."""
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_admin(auth, "restore workspace JSON backup snapshots")
    bkp = req.backup or {}
    if not isinstance(bkp, dict) or not str(bkp.get("schema_version") or "").startswith("field_crm_backup_"):
        raise HTTPException(status_code=400, detail="Invalid FieldCRM JSON backup file (missing schema_version)")
    now = datetime.now(timezone.utc).isoformat()
    restored_counts: Dict[str, int] = {}

    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        conn.execute("BEGIN IMMEDIATE;")
        ws_meta = bkp.get("workspace")
        if isinstance(ws_meta, dict) and not ws.startswith("demo_"):
            conn.execute(
                """
                UPDATE field_workspaces
                SET company_name = COALESCE(NULLIF(?, ''), company_name),
                    company_gstin = ?, company_address = ?, company_phone = ?, company_upi_vpa = ?,
                    work_start_hour = ?, work_end_hour = ?, work_days = ?, tz_offset_min = ?,
                    notify_telegram = ?, invoice_prefix = ?, invoice_terms = ?, updated_at = ?
                WHERE workspace_id = ?
                """,
                (
                    str(ws_meta.get("company_name") or "").strip(),
                    str(ws_meta.get("company_gstin") or ""),
                    str(ws_meta.get("company_address") or ""),
                    str(ws_meta.get("company_phone") or ""),
                    str(ws_meta.get("company_upi_vpa") or ""),
                    int(ws_meta.get("work_start_hour") or 9),
                    int(ws_meta.get("work_end_hour") or 19),
                    str(ws_meta.get("work_days") or "0,1,2,3,4,5"),
                    int(ws_meta.get("tz_offset_min") or 330),
                    int(ws_meta.get("notify_telegram") or 0),
                    str(ws_meta.get("invoice_prefix") or "CRM"),
                    str(ws_meta.get("invoice_terms") or ""),
                    now,
                    ws,
                ),
            )

        for tm in bkp.get("team_members") or []:
            if isinstance(tm, dict) and tm.get("user_code") and tm.get("full_name"):
                _upsert_team_member_tx(
                    conn,
                    ws,
                    str(tm["user_code"]),
                    str(tm["full_name"]),
                    str(tm.get("role") or "OFFICE"),
                    role_title=str(tm.get("role_title") or ""),
                    territory=str(tm.get("territory") or ""),
                    phone=str(tm.get("phone") or ""),
                    pin=None,
                    is_active=bool(tm.get("is_active", True)),
                    now=now,
                )
        restored_counts["team_members"] = len(bkp.get("team_members") or [])

        for c in bkp.get("complaints") or []:
            if not isinstance(c, dict) or not c.get("complaint_id") or not c.get("ticket_no"):
                continue
            conn.execute(
                """
                INSERT OR REPLACE INTO field_complaints
                (complaint_id, workspace_id, ticket_no, customer_name, customer_phone, customer_address, city,
                 product_name, serial_no, issue_summary, status, priority, assigned_rep_code, assigned_rep_name,
                 quotation_amount_inr, vendor_or_courier, scheduled_at, sla_due_at, resolution_notes,
                 created_at, updated_at, resolved_at, archived_at, tracking_token, root_cause, signature_data,
                 closure_otp, csat_score, csat_comment, quote_approved_at, quote_approved_by,
                 books_voucher_id, books_voucher_no, books_receipt_id, books_receipt_no,
                 sla_paused_at, sla_paused_minutes, customer_lat, customer_lng, checkin_at, checkout_at,
                 checkin_ping_id, checkout_ping_id, merged_into_id, customer_gstin, customer_state_code,
                 payment_status, payment_mode, paid_amount_inr, payment_ref, stock_deducted, billing_type,
                 asset_id, scheduled_start_at, scheduled_duration_min, checklist_json, signed_by_name)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(c["complaint_id"]), ws, str(c["ticket_no"]), str(c.get("customer_name") or "Customer"),
                    str(c.get("customer_phone") or ""), str(c.get("customer_address") or ""), str(c.get("city") or "Surat"),
                    str(c.get("product_name") or "Device"), str(c.get("serial_no") or ""), str(c.get("issue_summary") or ""),
                    str(c.get("status") or "PENDING"), str(c.get("priority") or "NORMAL"),
                    str(c.get("assigned_rep_code") or ""), str(c.get("assigned_rep_name") or ""),
                    str(c.get("quotation_amount_inr") or "0.00"), str(c.get("vendor_or_courier") or ""),
                    str(c.get("scheduled_at") or ""), str(c.get("sla_due_at") or ""), str(c.get("resolution_notes") or ""),
                    str(c.get("created_at") or now), str(c.get("updated_at") or now), str(c.get("resolved_at") or ""),
                    str(c.get("archived_at") or ""), str(c.get("tracking_token") or f"trk_{secrets.token_urlsafe(10)}"),
                    str(c.get("root_cause") or ""), str(c.get("signature_data") or ""), str(c.get("closure_otp") or ""),
                    int(c.get("csat_score") or 0), str(c.get("csat_comment") or ""), str(c.get("quote_approved_at") or ""),
                    str(c.get("quote_approved_by") or ""), str(c.get("books_voucher_id") or ""), str(c.get("books_voucher_no") or ""),
                    str(c.get("books_receipt_id") or ""), str(c.get("books_receipt_no") or ""), str(c.get("sla_paused_at") or ""),
                    int(c.get("sla_paused_minutes") or 0), c.get("customer_lat"), c.get("customer_lng"),
                    str(c.get("checkin_at") or ""), str(c.get("checkout_at") or ""), str(c.get("checkin_ping_id") or ""),
                    str(c.get("checkout_ping_id") or ""), str(c.get("merged_into_id") or ""),
                    str(c.get("customer_gstin") or ""), str(c.get("customer_state_code") or "24"),
                    str(c.get("payment_status") or "UNPAID"), str(c.get("payment_mode") or ""),
                    str(c.get("paid_amount_inr") or "0.00"), str(c.get("payment_ref") or ""), int(c.get("stock_deducted") or 0),
                    str(c.get("billing_type") or "PAID_REPAIR"), str(c.get("asset_id") or ""),
                    str(c.get("scheduled_start_at") or ""), int(c.get("scheduled_duration_min") or 60),
                    str(c.get("checklist_json") or "[]"), str(c.get("signed_by_name") or ""),
                ),
            )
        restored_counts["complaints"] = len(bkp.get("complaints") or [])

        for sp in bkp.get("service_products") or []:
            if isinstance(sp, dict) and sp.get("asset_id"):
                conn.execute(
                    """
                    INSERT OR REPLACE INTO field_service_products
                    (asset_id, workspace_id, customer_name, customer_phone, product_name, brand_model, serial_no,
                     amc_status, expiry_date, site_address, amc_value_inr, notes, pm_frequency, next_pm_date, last_pm_date, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(sp["asset_id"]), ws, str(sp.get("customer_name") or ""), str(sp.get("customer_phone") or ""),
                        str(sp.get("product_name") or ""), str(sp.get("brand_model") or ""), str(sp.get("serial_no") or ""),
                        str(sp.get("amc_status") or "IN_WARRANTY"), str(sp.get("expiry_date") or ""), str(sp.get("site_address") or ""),
                        str(sp.get("amc_value_inr") or "0.00"), str(sp.get("notes") or ""), str(sp.get("pm_frequency") or "NONE"),
                        str(sp.get("next_pm_date") or ""), str(sp.get("last_pm_date") or ""),
                        str(sp.get("created_at") or now), str(sp.get("updated_at") or now),
                    ),
                )
        restored_counts["service_products"] = len(bkp.get("service_products") or [])

        for pb in bkp.get("pricebook_items") or []:
            if isinstance(pb, dict) and pb.get("pricebook_id") and pb.get("sku"):
                conn.execute(
                    """
                    INSERT OR REPLACE INTO field_pricebook_items
                    (pricebook_id, workspace_id, sku, item_name, category, item_type, unit, unit_rate_inr, gst_pct, hsn_sac, is_active, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(pb["pricebook_id"]), ws, str(pb["sku"]), str(pb.get("item_name") or pb["sku"]),
                        str(pb.get("category") or "Spares"), str(pb.get("item_type") or "PART"), str(pb.get("unit") or "Nos"),
                        str(pb.get("unit_rate_inr") or "0.00"), str(pb.get("gst_pct") or "18.00"), str(pb.get("hsn_sac") or "847330"),
                        int(pb.get("is_active", 1)), str(pb.get("created_at") or now), str(pb.get("updated_at") or now),
                    ),
                )
        restored_counts["pricebook_items"] = len(bkp.get("pricebook_items") or [])

        for cu in bkp.get("customers") or []:
            if isinstance(cu, dict) and cu.get("customer_id") and cu.get("customer_key"):
                conn.execute(
                    """
                    INSERT OR REPLACE INTO field_customers
                    (customer_id, workspace_id, customer_key, customer_name, customer_phone, customer_email,
                     customer_address, city, customer_gstin, customer_state_code, notes, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(cu["customer_id"]), ws, str(cu["customer_key"]), str(cu.get("customer_name") or ""),
                        str(cu.get("customer_phone") or ""), str(cu.get("customer_email") or ""), str(cu.get("customer_address") or ""),
                        str(cu.get("city") or ""), str(cu.get("customer_gstin") or ""), str(cu.get("customer_state_code") or "24"),
                        str(cu.get("notes") or ""), str(cu.get("created_at") or now), str(cu.get("updated_at") or now),
                    ),
                )
        restored_counts["customers"] = len(bkp.get("customers") or [])

        for it in bkp.get("complaint_items") or []:
            if isinstance(it, dict) and it.get("item_id") and it.get("complaint_id"):
                conn.execute(
                    """
                    INSERT OR REPLACE INTO field_complaint_items
                    (item_id, workspace_id, complaint_id, item_name, sku, qty, unit_rate_inr, gst_pct, line_total_inr, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(it["item_id"]), ws, str(it["complaint_id"]), str(it.get("item_name") or "Item"),
                        str(it.get("sku") or ""), str(it.get("qty") or "1.00"), str(it.get("unit_rate_inr") or "0.00"),
                        str(it.get("gst_pct") or "18.00"), str(it.get("line_total_inr") or "0.00"), str(it.get("created_at") or now),
                    ),
                )
        for att in bkp.get("complaint_attachments") or []:
            if isinstance(att, dict) and att.get("attachment_id") and IMAGE_DATA_URL_RE.match(str(att.get("data_url") or "")):
                conn.execute(
                    """
                    INSERT OR REPLACE INTO field_complaint_attachments
                    (attachment_id, workspace_id, complaint_id, tag, filename, data_url, uploaded_by, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(att["attachment_id"]), ws, str(att["complaint_id"]), str(att.get("tag") or "BEFORE"),
                        str(att.get("filename") or "photo.jpg"), str(att["data_url"]), str(att.get("uploaded_by") or "Restore"),
                        str(att.get("created_at") or now),
                    ),
                )
        for opt in bkp.get("custom_options") or []:
            if isinstance(opt, dict) and opt.get("option_group") and opt.get("option_code"):
                grp = str(opt["option_group"]).strip().upper()
                if grp not in VALID_CUSTOM_OPTION_GROUPS:
                    continue
                conn.execute(
                    """
                    INSERT OR REPLACE INTO field_custom_options
                    (option_id, workspace_id, option_group, option_code, label, color_tone, sort_order, is_active, created_by, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(opt.get("option_id") or f"OPT-{uuid.uuid4().hex[:8].upper()}"),
                        ws,
                        grp,
                        _normalize_option_code(str(opt["option_code"])),
                        str(opt.get("label") or opt["option_code"]),
                        str(opt.get("color_tone") or "blue"),
                        int(opt.get("sort_order") or 100),
                        int(opt.get("is_active", 1)),
                        str(opt.get("created_by") or "Restore"),
                        str(opt.get("created_at") or now),
                        str(opt.get("updated_at") or now),
                    ),
                )
        restored_counts["custom_options"] = len(bkp.get("custom_options") or [])
        conn.commit()
    return {"restored": True, "workspace_id": ws, "counts": restored_counts}


# ---------------------------------------------------------------------------
# Unified Overview & Parts Catalog Endpoints
# ---------------------------------------------------------------------------


@router.get("/overview")
async def get_field_overview(
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key)
    is_tech = _is_tech_role(auth.get("role"))
    caller_rep = str(auth.get("rep_code") or "").strip().upper()
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        ws_row = conn.execute(
            """
            SELECT workspace_id, company_name, operator_name, company_gstin, company_address, company_phone, company_upi_vpa,
                   work_start_hour, work_end_hour, work_days, tz_offset_min, notify_telegram, invoice_prefix, invoice_terms
            FROM field_workspaces WHERE workspace_id = ?
            """,
            (ws,),
        ).fetchone()
        reps = [
            {k: v for k, v in dict(r).items() if k not in ("pin_salt", "pin_hash")}
            for r in conn.execute(
                "SELECT * FROM field_reps WHERE workspace_id = ? ORDER BY rep_code ASC",
                (ws,),
            ).fetchall()
        ]
        if is_tech and caller_rep:
            pings = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM field_attendance_pings WHERE workspace_id = ? AND rep_code = ? ORDER BY created_at DESC LIMIT 50",
                    (ws, caller_rep),
                ).fetchall()
            ]
            ping_totals = conn.execute(
                """
                SELECT
                    COUNT(*) AS cnt,
                    COALESCE(SUM(distance_from_prev_km), 0.0) AS total_km,
                    COALESCE(SUM(CASE WHEN COALESCE(verification_status, 'VERIFIED_GPS') = 'VERIFIED_GPS' THEN distance_from_prev_km ELSE 0.0 END), 0.0) AS verified_km,
                    COALESCE(SUM(CASE WHEN verification_status = 'IMPOSSIBLE_SPEED_SPOOF' THEN 1 ELSE 0 END), 0) AS spoof_cnt
                FROM field_attendance_pings WHERE workspace_id = ? AND rep_code = ?
                """,
                (ws, caller_rep),
            ).fetchone()
            leads = []
            complaints = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT * FROM field_complaints
                    WHERE workspace_id = ? AND assigned_rep_code = ? AND COALESCE(archived_at, '') = ''
                    ORDER BY updated_at DESC
                    """,
                    (ws, caller_rep),
                ).fetchall()
            ]
        else:
            pings = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM field_attendance_pings WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 50",
                    (ws,),
                ).fetchall()
            ]
            ping_totals = conn.execute(
                """
                SELECT
                    COUNT(*) AS cnt,
                    COALESCE(SUM(distance_from_prev_km), 0.0) AS total_km,
                    COALESCE(SUM(CASE WHEN COALESCE(verification_status, 'VERIFIED_GPS') = 'VERIFIED_GPS' THEN distance_from_prev_km ELSE 0.0 END), 0.0) AS verified_km,
                    COALESCE(SUM(CASE WHEN verification_status = 'IMPOSSIBLE_SPEED_SPOOF' THEN 1 ELSE 0 END), 0) AS spoof_cnt
                FROM field_attendance_pings WHERE workspace_id = ?
                """,
                (ws,),
            ).fetchone()
            leads = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM field_leads WHERE workspace_id = ? ORDER BY updated_at DESC",
                    (ws,),
                ).fetchall()
            ]
            complaints = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT * FROM field_complaints
                    WHERE workspace_id = ? AND COALESCE(archived_at, '') = ''
                    ORDER BY updated_at DESC
                    """,
                    (ws,),
                ).fetchall()
            ]
        item_counts = {
            r["complaint_id"]: int(r["cnt"] or 0)
            for r in conn.execute(
                "SELECT complaint_id, COUNT(*) AS cnt FROM field_complaint_items WHERE workspace_id = ? GROUP BY complaint_id",
                (ws,),
            ).fetchall()
        }
        for c in complaints:
            c["items_count"] = item_counts.get(c["complaint_id"], 0)
            c["has_signature"] = bool(c.get("signature_data"))
            c["signature_data"] = ""
            c["otp_active"] = bool(c.get("closure_otp"))
            if is_tech:
                c["closure_otp"] = ""

        service_products = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM field_service_products WHERE workspace_id = ? ORDER BY updated_at DESC",
                (ws,),
            ).fetchall()
        ]
        all_team_rows = conn.execute(
            "SELECT * FROM field_team_members WHERE workspace_id = ? ORDER BY CASE role WHEN 'ADMIN' THEN 0 WHEN 'OFFICE' THEN 1 ELSE 2 END, user_code ASC",
            (ws,),
        ).fetchall()
        role_by_code = {
            str(r["user_code"] or "").strip().upper(): str(r["role_title"] or r["role"] or "").strip()
            for r in all_team_rows
        }
        for c in complaints:
            arc = str(c.get("assigned_rep_code") or "").strip().upper()
            if not str(c.get("assigned_rep_role") or "").strip() and arc:
                c["assigned_rep_role"] = role_by_code.get(arc) or "Field Service Engineer"
        team_members = [] if is_tech else [
            {
                **{k: v for k, v in dict(r).items() if k not in ("pin_salt", "pin_hash")},
                "has_pin": bool(r["pin_hash"]),
            }
            for r in all_team_rows
        ]
        custom_options = _get_ws_custom_options(conn, ws)
        now_dt = datetime.now(timezone.utc)
        team_presence = _build_team_presence(conn, ws, now_dt)
        sync_seq_row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM field_sync_events WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
        sync_seq = int(sync_seq_row["max_seq"] or 0) if sync_seq_row else 0
        if is_tech and caller_rep:
            complaint_counts = {st: 0 for st in VALID_COMPLAINT_STATUSES}
            for opt in custom_options:
                if opt.get("option_group") == "COMPLAINT_STATUS":
                    complaint_counts.setdefault(str(opt["option_code"]).upper(), 0)
            for c in complaints:
                st_key = str(c.get("status") or "").upper()
                if st_key:
                    complaint_counts[st_key] = complaint_counts.get(st_key, 0) + 1
            complaint_counts["ALL_COMPLAINS"] = len(complaints)
        else:
            complaint_counts = _compute_complaint_counts(conn, ws)
    now_iso = now_dt.isoformat()
    today_local = (now_dt + timedelta(minutes=int((ws_row["tz_offset_min"] if ws_row else 330) or 330))).date().isoformat()
    expiring_assets: List[Dict[str, Any]] = []
    pm_due_count = 0
    active_amc_count = 0
    for sp in service_products:
        days_left = _asset_expiry_bucket(str(sp.get("expiry_date") or ""), now_dt)
        sp["days_to_expiry"] = days_left
        if days_left is not None and days_left <= 30:
            expiring_assets.append(sp)
        if str(sp.get("amc_status") or "").upper() in ("ACTIVE_AMC", "IN_WARRANTY"):
            active_amc_count += 1
        npm = str(sp.get("next_pm_date") or "").strip()[:10]
        if str(sp.get("amc_status") or "").upper() == "ACTIVE_AMC" and str(sp.get("pm_frequency") or "NONE").upper() != "NONE" and npm and npm <= today_local:
            pm_due_count += 1

    on_duty = sum(1 for r in reps if r["duty_status"] == "ON_DUTY")
    pipeline_val = sum((Decimal(l["estimated_value_inr"]) for l in leads if l["stage"] not in ("LOST",)), Decimal("0.00"))
    weighted_val = sum(
        (Decimal(l["estimated_value_inr"]) * STAGE_WEIGHTS.get(str(l["stage"] or "").upper(), Decimal("0.15")) for l in leads),
        Decimal("0.00"),
    )
    won_val = sum((Decimal(l["estimated_value_inr"]) for l in leads if l["stage"] == "WON"), Decimal("0.00"))
    total_km = round(float(ping_totals["total_km"] or 0.0), 2)
    verified_km = round(float(ping_totals["verified_km"] or 0.0), 2)
    spoof_flags = int(ping_totals["spoof_cnt"] or 0)
    ping_count = int(ping_totals["cnt"] or 0)
    ta_da_inr = (Decimal(str(verified_km)) * TA_DA_RATE_INR_PER_KM).quantize(TWOPLACES, rounding=ROUND_HALF_UP)

    open_complaints = sum(1 for c in complaints if c["status"] not in TERMINAL_COMPLAINT_STATUSES)
    unassigned_open = sum(1 for c in complaints if c["status"] not in TERMINAL_COMPLAINT_STATUSES and not str(c.get("assigned_rep_code") or "").strip())
    sla_at_risk = sum(
        1
        for c in complaints
        if c["status"] not in TERMINAL_COMPLAINT_STATUSES
        and c["status"] not in PAUSED_COMPLAINT_STATUSES
        and c.get("sla_due_at")
        and c["sla_due_at"] < now_iso
    )
    quotation_pipeline = sum(
        (Decimal(str(c.get("quotation_amount_inr") or "0")) for c in complaints if c["status"] not in TERMINAL_COMPLAINT_STATUSES),
        Decimal("0.00"),
    )
    billed_total = sum(
        (_dec2(c.get("quotation_amount_inr")) for c in complaints if c["status"] != "CANCELED"),
        Decimal("0.00"),
    )
    collected_total = sum(
        (_dec2(c.get("paid_amount_inr")) for c in complaints if c["status"] != "CANCELED"),
        Decimal("0.00"),
    )
    receivables_due = max(Decimal("0.00"), billed_total - collected_total).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    csat_scores = [int(c["csat_score"]) for c in complaints if int(c.get("csat_score") or 0) > 0]
    csat_avg = round(sum(csat_scores) / len(csat_scores), 2) if csat_scores else 0.0

    ws_meta = (
        dict(ws_row)
        if ws_row
        else {
            "workspace_id": ws,
            "company_name": "Algorise FieldCRM Demo" if ws.startswith("demo_") else ws,
            "operator_name": "Ritesh Desai" if ws.startswith("demo_") else "Operator",
            "work_start_hour": 9,
            "work_end_hour": 19,
            "work_days": "0,1,2,3,4,5",
            "tz_offset_min": 330,
            "invoice_prefix": "CRM",
            "invoice_terms": "1. Subject to local jurisdiction. 2. Spare parts carry OEM warranty.",
        }
    )
    ws_meta["is_demo"] = ws.startswith("demo_")

    return {
        "workspace_id": ws,
        "workspace": ws_meta,
        "kpis": {
            "total_reps": len(reps),
            "on_duty_reps": on_duty,
            "gps_pings_logged": ping_count,
            "total_tracked_km": total_km,
            "verified_km": verified_km,
            "flagged_spoof_count": spoof_flags,
            "ta_da_allowance_inr": str(ta_da_inr),
            "active_deals": sum(1 for l in leads if l["stage"] not in ("WON", "LOST")),
            "pipeline_value_inr": str(pipeline_val.quantize(TWOPLACES, rounding=ROUND_HALF_UP)),
            "weighted_forecast_inr": str(weighted_val.quantize(TWOPLACES, rounding=ROUND_HALF_UP)),
            "won_value_inr": str(won_val.quantize(TWOPLACES, rounding=ROUND_HALF_UP)),
            "total_complaints": complaint_counts["ALL_COMPLAINS"],
            "open_complaints": open_complaints,
            "unassigned_open_count": unassigned_open,
            "resolved_complaints": complaint_counts["RESOLVED"],
            "sla_at_risk_count": sla_at_risk,
            "quotation_pipeline_inr": str(quotation_pipeline.quantize(TWOPLACES, rounding=ROUND_HALF_UP)),
            "billed_total_inr": "0.00" if is_tech else str(billed_total.quantize(TWOPLACES, rounding=ROUND_HALF_UP)),
            "collected_total_inr": str(collected_total.quantize(TWOPLACES, rounding=ROUND_HALF_UP)),
            "receivables_due_inr": "0.00" if is_tech else str(receivables_due),
            "expiring_amc_count": len(expiring_assets),
            "active_amc_count": active_amc_count,
            "pm_due_count": pm_due_count,
            "csat_avg": csat_avg,
        },
        "complaint_counts": complaint_counts,
        "complaints": complaints,
        "service_products": service_products,
        "expiring_assets": expiring_assets,
        "reps": reps,
        "team_members": team_members,
        "team_presence": team_presence,
        "custom_options": custom_options,
        "sync_seq": sync_seq,
        "recent_pings": pings,
        "leads": leads,
    }


# ---------------------------------------------------------------------------
# Custom Field Taxonomy, Live Team Presence & Real-Time SSE/Delta Sync
# ---------------------------------------------------------------------------


@router.get("/custom-options")
async def list_custom_options(
    workspace_id: str = Query("demo_field_team", max_length=64),
    option_group: str = Query("", max_length=40),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    grp = option_group.strip().upper()
    if grp and grp not in VALID_CUSTOM_OPTION_GROUPS:
        raise HTTPException(status_code=400, detail=f"option_group must be one of {VALID_CUSTOM_OPTION_GROUPS}")
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        options = _get_ws_custom_options(conn, ws, grp)
    return {"workspace_id": ws, "option_group": grp, "custom_options": options}


@router.post("/custom-options")
async def create_custom_option(
    req: FieldCustomOptionCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "create custom CRM types and dropdown options")
    grp = req.option_group.strip().upper()
    if grp not in VALID_CUSTOM_OPTION_GROUPS:
        raise HTTPException(status_code=400, detail=f"option_group must be one of {VALID_CUSTOM_OPTION_GROUPS}")
    lbl = req.label.strip()
    if len(lbl) < 2:
        raise HTTPException(status_code=400, detail="Custom label must be at least 2 characters")
    code = _normalize_option_code(req.option_code or lbl)
    if len(code) < 2:
        raise HTTPException(status_code=400, detail="Custom option code must have at least 2 alphanumeric characters")
    tone = (req.color_tone or "blue").strip().lower()
    if tone not in ("slate", "blue", "emerald", "amber", "rose", "indigo", "cyan", "teal", "violet"):
        tone = "blue"
    actor = _safe_actor(req.actor_name, auth)
    now = datetime.now(timezone.utc).isoformat()
    oid = f"OPT-{uuid.uuid4().hex[:8].upper()}"

    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        existing = conn.execute(
            "SELECT * FROM field_custom_options WHERE workspace_id = ? AND option_group = ? AND option_code = ?",
            (ws, grp, code),
        ).fetchone()
        if existing:
            oid = str(existing["option_id"])
            conn.execute(
                """
                UPDATE field_custom_options
                SET label = ?, color_tone = ?, sort_order = ?, is_active = 1, updated_at = ?
                WHERE option_id = ?
                """,
                (lbl, tone, int(req.sort_order or 100), now, oid),
            )
        else:
            conn.execute(
                """
                INSERT INTO field_custom_options
                (option_id, workspace_id, option_group, option_code, label, color_tone, sort_order, is_active, created_by, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                """,
                (oid, ws, grp, code, lbl, tone, int(req.sort_order or 100), actor, now, now),
            )
        row = dict(conn.execute("SELECT * FROM field_custom_options WHERE option_id = ?", (oid,)).fetchone())
        evt = _emit_field_sync_event(
            conn, ws, "custom_option.upserted", "custom_option", oid,
            actor_name=actor, payload={"option": row}, created_at=now,
        )
        all_opts = _get_ws_custom_options(conn, ws)
        conn.commit()
    _broadcast_field_sync_event(ws, evt)
    return {"created": True, "option": row, "custom_options": all_opts, "sync_seq": evt["seq"]}


@router.patch("/custom-options/{option_id}")
async def update_custom_option(
    option_id: str,
    req: FieldCustomOptionUpdateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "modify custom CRM options")
    oid = option_id.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_custom_options WHERE option_id = ? AND workspace_id = ?",
            (oid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Custom option not found")
        lbl = req.label.strip() if req.label is not None else str(cur["label"])
        if len(lbl) < 2:
            raise HTTPException(status_code=400, detail="Custom label must be at least 2 characters")
        tone = req.color_tone.strip().lower() if req.color_tone is not None else str(cur["color_tone"] or "blue")
        sort_ord = int(req.sort_order) if req.sort_order is not None else int(cur["sort_order"] or 100)
        act_int = (1 if req.is_active else 0) if req.is_active is not None else int(cur["is_active"] if cur["is_active"] is not None else 1)
        conn.execute(
            "UPDATE field_custom_options SET label = ?, color_tone = ?, sort_order = ?, is_active = ?, updated_at = ? WHERE option_id = ?",
            (lbl, tone, sort_ord, act_int, now, oid),
        )
        row = dict(conn.execute("SELECT * FROM field_custom_options WHERE option_id = ?", (oid,)).fetchone())
        evt = _emit_field_sync_event(
            conn, ws, "custom_option.upserted", "custom_option", oid,
            actor_name=str(auth.get("actor_name") or "Operator"), payload={"option": row}, created_at=now,
        )
        conn.commit()
    _broadcast_field_sync_event(ws, evt)
    return {"updated": True, "option": row, "sync_seq": evt["seq"]}


@router.delete("/custom-options/{option_id}")
async def delete_custom_option(
    option_id: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "remove custom CRM options")
    oid = option_id.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_custom_options WHERE option_id = ? AND workspace_id = ?",
            (oid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Custom option not found")
        conn.execute("UPDATE field_custom_options SET is_active = 0, updated_at = ? WHERE option_id = ?", (now, oid))
        evt = _emit_field_sync_event(
            conn, ws, "custom_option.deleted", "custom_option", oid,
            actor_name=str(auth.get("actor_name") or "Operator"), payload={"option_id": oid}, created_at=now,
        )
        conn.commit()
    _broadcast_field_sync_event(ws, evt)
    return {"deleted": True, "option_id": oid, "sync_seq": evt["seq"]}


@router.post("/presence/heartbeat")
async def update_member_presence_heartbeat(
    req: FieldPresenceHeartbeatRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Update live duty stage, optional mobile GPS dot (with TA/DA jitter guard), and broadcast across users."""
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    caller_code = str(auth.get("user_code") or auth.get("rep_code") or "").strip().upper()
    if not caller_code:
        role_up = str(auth.get("role") or "OWNER").upper()
        caller_code = "ADM-01" if role_up in ("OWNER", "ADMIN") else ("OFF-01" if role_up == "OFFICE" else "")
    pstate = req.presence_state.strip().upper()
    if pstate not in VALID_PRESENCE_STATES:
        raise HTTPException(status_code=400, detail=f"presence_state must be one of {VALID_PRESENCE_STATES}")

    ta_da_ping_logged = False
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        if not caller_code:
            presence = _build_team_presence(conn, ws, now_dt)
            return {"updated": False, "team_presence": presence}
        tm = conn.execute(
            "SELECT * FROM field_team_members WHERE workspace_id = ? AND user_code = ?",
            (ws, caller_code),
        ).fetchone()
        rep = conn.execute(
            "SELECT * FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
            (ws, caller_code),
        ).fetchone()
        cur_cid = (
            req.current_complaint_id.strip().upper()
            if req.current_complaint_id is not None
            else str((tm["current_complaint_id"] if tm else "") or "")
        )
        cur_tno = ""
        cur_cust = ""
        if cur_cid:
            crow = conn.execute(
                "SELECT ticket_no, customer_name FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
                (cur_cid, ws),
            ).fetchone()
            if crow:
                cur_tno = str(crow["ticket_no"] or "")
                cur_cust = str(crow["customer_name"] or "")
        duty_val = str((tm["duty_status"] if tm else (rep["duty_status"] if rep else "ON_DUTY")) or "ON_DUTY").upper()
        if req.duty_status is not None and req.duty_status.strip().upper() in ("ON_DUTY", "OFF_DUTY"):
            duty_val = req.duty_status.strip().upper()
        elif pstate == "OFFLINE":
            duty_val = "OFF_DUTY"
        elif pstate in ("ON_DUTY", "EN_ROUTE", "ON_JOB"):
            duty_val = "ON_DUTY"

        has_coords = req.lat is not None and req.lng is not None and req.accuracy_m <= 250.0
        lbl = req.location_label.strip() or (f"{req.lat:.4f}, {req.lng:.4f}" if has_coords else "")
        gps_flag = (1 if req.gps_sharing_enabled else 0) if req.gps_sharing_enabled is not None else (1 if has_coords else int((tm["gps_sharing_enabled"] if tm else 0) or 0))

        # Stationary GPS jitter guard: live map dot always updates, TA/DA billing ping only on >= 150m displacement with acc <= 65m
        if has_coords and rep and duty_val == "ON_DUTY" and req.accuracy_m <= 65.0:
            prev_lat = rep["last_lat"]
            prev_lng = rep["last_lng"]
            disp = _haversine_km(float(prev_lat), float(prev_lng), float(req.lat), float(req.lng)) if (prev_lat is not None and prev_lng is not None) else 0.0
            if prev_lat is None or disp >= 0.15:
                _record_gps_ping_tx(
                    conn, ws, rep, "GPS_PING", float(req.lat), float(req.lng),
                    float(req.accuracy_m), lbl, "Auto live route ping", now,
                )
                ta_da_ping_logged = True

        if tm:
            conn.execute(
                """
                UPDATE field_team_members
                SET presence_state = ?, duty_status = ?, last_seen_at = ?, gps_sharing_enabled = ?,
                    last_lat = COALESCE(?, last_lat), last_lng = COALESCE(?, last_lng),
                    last_accuracy_m = COALESCE(?, last_accuracy_m),
                    last_label = CASE WHEN ? != '' THEN ? ELSE last_label END,
                    last_ping_at = CASE WHEN ? THEN ? ELSE last_ping_at END,
                    current_complaint_id = ?, current_ticket_no = ?, current_customer_name = ?, updated_at = ?
                WHERE member_id = ?
                """,
                (
                    pstate, duty_val, now, gps_flag,
                    req.lat if has_coords else None, req.lng if has_coords else None,
                    req.accuracy_m if has_coords else None,
                    lbl, lbl,
                    1 if has_coords else 0, now,
                    cur_cid, cur_tno, cur_cust, now, tm["member_id"],
                ),
            )
        if rep:
            conn.execute(
                """
                UPDATE field_reps
                SET presence_state = ?, duty_status = ?, last_seen_at = ?, gps_sharing_enabled = ?,
                    last_lat = COALESCE(?, last_lat), last_lng = COALESCE(?, last_lng),
                    last_accuracy_m = COALESCE(?, last_accuracy_m),
                    last_label = CASE WHEN ? != '' THEN ? ELSE last_label END,
                    last_ping_at = CASE WHEN ? THEN ? ELSE last_ping_at END,
                    current_complaint_id = ?, current_ticket_no = ?, current_customer_name = ?
                WHERE rep_id = ?
                """,
                (
                    pstate, duty_val, now, gps_flag,
                    req.lat if has_coords else None, req.lng if has_coords else None,
                    req.accuracy_m if has_coords else None,
                    lbl, lbl,
                    1 if has_coords else 0, now,
                    cur_cid, cur_tno, cur_cust, rep["rep_id"],
                ),
            )

        presence = _build_team_presence(conn, ws, now_dt)
        evt = _emit_field_sync_event(
            conn, ws, "presence.updated", "presence", caller_code,
            rep_code=caller_code if str(auth.get("role") or "").upper() in ("TECHNICIAN", "ENGINEER") else "",
            actor_name=str(auth.get("actor_name") or caller_code),
            payload={"user_code": caller_code, "presence_state": pstate, "duty_status": duty_val, "team_presence": presence},
            created_at=now,
        )
        conn.commit()
    _broadcast_field_sync_event(ws, evt)
    return {
        "updated": True,
        "user_code": caller_code,
        "presence_state": pstate,
        "ta_da_ping_logged": ta_da_ping_logged,
        "team_presence": presence,
        "sync_seq": evt["seq"],
    }


@router.get("/delta")
async def get_field_sync_delta(
    workspace_id: str = Query("demo_field_team", max_length=64),
    since_seq: int = Query(0, ge=0),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Incremental live sync feed for 5s mobile fallback polling & reconnect catch-up."""
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key)
    now_dt = datetime.now(timezone.utc)
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        rows = conn.execute(
            "SELECT * FROM field_sync_events WHERE workspace_id = ? AND seq > ? ORDER BY seq ASC LIMIT 120",
            (ws, since_seq),
        ).fetchall()
        max_row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS m FROM field_sync_events WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
        latest_seq = int(max_row["m"] or 0) if max_row else since_seq
        team_presence = _build_team_presence(conn, ws, now_dt)
        counts = _compute_complaint_counts(conn, ws)

    events: List[Dict[str, Any]] = []
    for r in rows:
        try:
            pl = json.loads(r["payload_json"] or "{}")
        except Exception:
            pl = {}
        ev_obj = {
            "seq": int(r["seq"]),
            "workspace_id": ws,
            "event_type": r["event_type"],
            "entity_type": r["entity_type"],
            "entity_id": r["entity_id"],
            "rep_code": r["rep_code"] or "",
            "actor_name": r["actor_name"] or "System",
            "payload": pl,
            "created_at": r["created_at"],
        }
        if _event_visible_to_subscriber(ev_obj, auth):
            events.append(ev_obj)
    return {
        "workspace_id": ws,
        "since_seq": since_seq,
        "latest_seq": latest_seq,
        "events": events,
        "team_presence": team_presence,
        "complaint_counts": counts,
    }


@router.get("/stream")
async def stream_field_workspace_events(
    request: Request,
    workspace_id: str = Query("demo_field_team", max_length=64),
    last_seq: int = Query(0, ge=0),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
    last_event_id: str = Header("", alias="Last-Event-ID"),
) -> StreamingResponse:
    """Real-time SSE event stream authenticated via X-Algorise-Key header (no token in URL)."""
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key)
    effective_last_seq = last_seq
    if not effective_last_seq and last_event_id.strip().isdigit():
        effective_last_seq = int(last_event_id.strip())

    queue: asyncio.Queue = asyncio.Queue(maxsize=100)
    sub_entry = (queue, auth)
    _FIELD_STREAM_SUBSCRIBERS.setdefault(ws, []).append(sub_entry)

    async def event_generator() -> AsyncIterator[str]:
        nonlocal effective_last_seq
        try:
            with _connect() as conn:
                _ensure_field_workspace(conn, ws)
                missed_rows = conn.execute(
                    "SELECT * FROM field_sync_events WHERE workspace_id = ? AND seq > ? ORDER BY seq ASC LIMIT 60",
                    (ws, effective_last_seq),
                ).fetchall()
            for r in missed_rows:
                try:
                    pl = json.loads(r["payload_json"] or "{}")
                except Exception:
                    pl = {}
                ev_obj = {
                    "seq": int(r["seq"]),
                    "workspace_id": ws,
                    "event_type": r["event_type"],
                    "entity_type": r["entity_type"],
                    "entity_id": r["entity_id"],
                    "rep_code": r["rep_code"] or "",
                    "actor_name": r["actor_name"] or "System",
                    "payload": pl,
                    "created_at": r["created_at"],
                }
                if _event_visible_to_subscriber(ev_obj, auth):
                    effective_last_seq = max(effective_last_seq, ev_obj["seq"])
                    yield f"id: {ev_obj['seq']}\nevent: {ev_obj['event_type']}\ndata: {json.dumps(ev_obj, default=str)}\n\n"
            yield f"event: connected\ndata: {json.dumps({'workspace_id': ws, 'latest_seq': effective_last_seq})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    evt = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"id: {evt['seq']}\nevent: {evt['event_type']}\ndata: {json.dumps(evt, default=str)}\n\n"
                except asyncio.TimeoutError:
                    yield f": keepalive {datetime.now(timezone.utc).isoformat()}\n\n"
        finally:
            subs = _FIELD_STREAM_SUBSCRIBERS.get(ws)
            if subs and sub_entry in subs:
                subs.remove(sub_entry)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/team")
async def list_team_members(
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """List Admin, Office, and Engineer staff accounts for this workspace."""
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key)
    _require_non_tech(auth, "view team directory")
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        rows = [
            {
                **{k: v for k, v in dict(r).items() if k not in ("pin_salt", "pin_hash")},
                "has_pin": bool(r["pin_hash"]),
            }
            for r in conn.execute(
                "SELECT * FROM field_team_members WHERE workspace_id = ? ORDER BY CASE role WHEN 'ADMIN' THEN 0 WHEN 'OFFICE' THEN 1 ELSE 2 END, user_code ASC",
                (ws,),
            ).fetchall()
        ]
    return {"workspace_id": ws, "team_members": rows}


@router.post("/team")
async def upsert_team_member(
    req: FieldTeamMemberPayload,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Enroll or update an Admin, Office desk coordinator, or Engineer account (Admin only)."""
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_admin(auth, "create or update team accounts")
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        member = _upsert_team_member_tx(
            conn,
            ws,
            req.user_code,
            req.full_name,
            req.role,
            role_title=req.role_title,
            territory=req.territory,
            phone=req.phone,
            pin=req.pin,
            is_active=req.is_active,
            now=now,
        )
        conn.commit()
    member["has_pin"] = bool(req.pin) or bool(member.get("has_pin"))
    return {"saved": True, "member": member}


@router.post("/team/enroll-preset")
async def enroll_team_preset(
    req: FieldTeamPresetEnrollRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Atomically enroll or update a batch of Admin/Office/Engineer members (Admin only)."""
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_admin(auth, "batch enroll team accounts")
    now = datetime.now(timezone.utc).isoformat()
    saved: List[Dict[str, Any]] = []
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        conn.execute("BEGIN IMMEDIATE;")
        for m in req.members:
            res = _upsert_team_member_tx(
                conn,
                ws,
                m.user_code,
                m.full_name,
                m.role,
                role_title=m.role_title,
                territory=m.territory,
                phone=m.phone,
                pin=m.pin,
                is_active=m.is_active,
                now=now,
            )
            saved.append(res)
        evt = _emit_field_sync_event(
            conn, ws, "team.updated", "team", ws,
            actor_name=str(auth.get("actor_name") or "Admin"), payload={"enrolled_count": len(saved)}, created_at=now,
        )
        conn.commit()
    _broadcast_field_sync_event(ws, evt)
    return {"saved": True, "enrolled_count": len(saved), "team_members": saved}


@router.patch("/team/{user_code}")
async def update_team_member(
    user_code: str,
    req: FieldTeamMemberUpdateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_admin(auth, "modify team member roles or PINs")
    code = user_code.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_team_members WHERE workspace_id = ? AND user_code = ?",
            (ws, code),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail=f"Team member {code} not found")
        next_active = req.is_active if req.is_active is not None else bool(cur["is_active"])
        member = _upsert_team_member_tx(
            conn,
            ws,
            code,
            req.full_name if req.full_name is not None else cur["full_name"],
            req.role if req.role is not None else cur["role"],
            role_title=req.role_title if req.role_title is not None else (cur["role_title"] or ""),
            territory=req.territory if req.territory is not None else (cur["territory"] or ""),
            phone=req.phone if req.phone is not None else (cur["phone"] or ""),
            pin=req.pin,
            is_active=next_active,
            now=now,
        )
        if req.pin is not None or not next_active:
            _revoke_member_sessions(conn, ws, code)
        evt = _emit_field_sync_event(
            conn, ws, "team.updated", "team", code,
            actor_name=str(auth.get("actor_name") or "Admin"), payload={"user_code": code, "member": member}, created_at=now,
        )
        conn.commit()
    _broadcast_field_sync_event(ws, evt)
    return {"updated": True, "member": member}


@router.delete("/team/{user_code}")
async def delete_team_member(
    user_code: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key, write=True)
    _require_admin(auth, "remove team member accounts")
    code = user_code.strip().upper()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT member_id, rep_code FROM field_team_members WHERE workspace_id = ? AND user_code = ?",
            (ws, code),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail=f"Team member {code} not found")
        conn.execute("DELETE FROM field_team_members WHERE member_id = ?", (cur["member_id"],))
        if cur["rep_code"]:
            conn.execute("UPDATE field_reps SET is_active = 0 WHERE workspace_id = ? AND rep_code = ?", (ws, cur["rep_code"]))
        _revoke_member_sessions(conn, ws, code)
        evt = _emit_field_sync_event(
            conn, ws, "team.updated", "team", code,
            actor_name=str(auth.get("actor_name") or "Admin"), payload={"user_code": code, "deleted": True},
        )
        conn.commit()
    _broadcast_field_sync_event(ws, evt)
    return {"deleted": True, "user_code": code}


@router.get("/parts-catalog")
async def list_parts_catalog(
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Fetch combined Workspace Pricebook + PeopleOS godown spare parts for quick invoice/quote entry."""
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    parts: List[Dict[str, Any]] = []
    seen_skus = set()
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        pb_rows = conn.execute(
            "SELECT * FROM field_pricebook_items WHERE workspace_id = ? AND is_active = 1 ORDER BY item_type DESC, item_name ASC",
            (ws,),
        ).fetchall()
        for r in pb_rows:
            sku = str(r["sku"] or "").strip().upper()
            seen_skus.add(sku)
            parts.append(
                {
                    "pricebook_id": r["pricebook_id"],
                    "sku": sku,
                    "item_name": r["item_name"],
                    "category": r["category"],
                    "item_type": r["item_type"],
                    "unit": r["unit"],
                    "available_qty": "999" if r["item_type"] == "SERVICE" else "In Catalog",
                    "unit_rate_inr": r["unit_rate_inr"],
                    "gst_pct": r["gst_pct"],
                    "hsn_sac": r["hsn_sac"],
                    "source": "Workspace Pricebook",
                }
            )
    try:
        import engine.hrms_routes as hr

        hrms_db = Path(hr.HRMS_DB_PATH)
        if hrms_db.exists():
            with sqlite3.connect(str(hrms_db), timeout=5.0) as hconn:
                hconn.row_factory = sqlite3.Row
                target_ws = "demo_process_house" if ws.startswith("demo_") else ws
                rows = hconn.execute(
                    "SELECT sku, item_name, category, unit, current_qty, unit_cost_inr, godown FROM hrms_stock_items WHERE workspace_id = ? ORDER BY item_name ASC",
                    (target_ws,),
                ).fetchall()
                if not rows and ws.startswith("demo_"):
                    rows = hconn.execute(
                        "SELECT sku, item_name, category, unit, current_qty, unit_cost_inr, godown FROM hrms_stock_items ORDER BY item_name ASC LIMIT 25"
                    ).fetchall()
                for r in rows:
                    sku = str(r["sku"] or "").strip().upper()
                    if sku in seen_skus:
                        for existing in parts:
                            if existing["sku"] == sku:
                                existing["available_qty"] = r["current_qty"]
                                existing["source"] = "Pricebook + PeopleOS"
                        continue
                    seen_skus.add(sku)
                    parts.append(
                        {
                            "sku": sku,
                            "item_name": r["item_name"],
                            "category": r["category"],
                            "item_type": "PART",
                            "unit": r["unit"],
                            "available_qty": r["current_qty"],
                            "unit_rate_inr": r["unit_cost_inr"],
                            "gst_pct": "18.00",
                            "hsn_sac": "847330",
                            "source": "PeopleOS Godown",
                        }
                    )
    except Exception:
        pass

    if not parts:
        parts = [
            {"sku": "SP-FUSER-M428", "item_name": "HP M428 Fuser Assembly Kit", "category": "Spares", "item_type": "PART", "unit": "Nos", "available_qty": "6.00", "unit_rate_inr": "2850.00", "gst_pct": "18.00", "hsn_sac": "844399", "source": "Service Bench"},
            {"sku": "SP-HDD-4TB", "item_name": "4TB Surveillance HDD SATA", "category": "CCTV", "item_type": "PART", "unit": "Nos", "available_qty": "4.00", "unit_rate_inr": "7800.00", "gst_pct": "18.00", "hsn_sac": "847170", "source": "Service Bench"},
            {"sku": "SP-PSU-500W", "item_name": "500W OEM Server SMPS", "category": "IT Spares", "item_type": "PART", "unit": "Nos", "available_qty": "5.00", "unit_rate_inr": "3300.00", "gst_pct": "18.00", "hsn_sac": "850440", "source": "Service Bench"},
            {"sku": "SVC-VISIT-STD", "item_name": "On-Site Engineer Visit & Diagnostics", "category": "Labor", "item_type": "SERVICE", "unit": "Job", "available_qty": "999", "unit_rate_inr": "500.00", "gst_pct": "18.00", "hsn_sac": "998713", "source": "Service Tariff"},
        ]
    return {"workspace_id": ws, "parts": parts}


@router.get("/pricebook")
async def list_pricebook_items(
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM field_pricebook_items WHERE workspace_id = ? AND is_active = 1 ORDER BY item_type DESC, item_name ASC",
                (ws,),
            ).fetchall()
        ]
    return {"workspace_id": ws, "items": rows}


@router.post("/pricebook")
async def upsert_pricebook_item(
    req: FieldPricebookItemRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "manage service pricebook catalog")
    sku = req.sku.strip().upper()
    itype = req.item_type.strip().upper()
    if itype not in ("PART", "SERVICE"):
        raise HTTPException(status_code=400, detail="item_type must be PART or SERVICE")
    now = datetime.now(timezone.utc).isoformat()
    rate_str = str(_dec2(req.unit_rate_inr))
    gst_str = str(_dec2(req.gst_pct))
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        existing = conn.execute(
            "SELECT pricebook_id FROM field_pricebook_items WHERE workspace_id = ? AND sku = ?",
            (ws, sku),
        ).fetchone()
        if existing:
            pid = existing["pricebook_id"]
            conn.execute(
                """
                UPDATE field_pricebook_items
                SET item_name=?, category=?, item_type=?, unit=?, unit_rate_inr=?, gst_pct=?, hsn_sac=?, is_active=1, updated_at=?
                WHERE pricebook_id=?
                """,
                (req.item_name.strip(), req.category.strip(), itype, req.unit.strip() or "Nos", rate_str, gst_str, req.hsn_sac.strip(), now, pid),
            )
        else:
            pid = f"PB-{uuid.uuid4().hex[:8].upper()}"
            conn.execute(
                """
                INSERT INTO field_pricebook_items
                (pricebook_id, workspace_id, sku, item_name, category, item_type, unit, unit_rate_inr, gst_pct, hsn_sac, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (pid, ws, sku, req.item_name.strip(), req.category.strip(), itype, req.unit.strip() or "Nos", rate_str, gst_str, req.hsn_sac.strip(), now, now),
            )
        conn.commit()
        row = dict(conn.execute("SELECT * FROM field_pricebook_items WHERE pricebook_id = ?", (pid,)).fetchone())
    return {"saved": True, "item": row}


@router.delete("/pricebook/{pricebook_id}")
async def delete_pricebook_item(
    pricebook_id: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "delete pricebook catalog items")
    pid = pricebook_id.strip().upper()
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM field_pricebook_items WHERE pricebook_id = ? AND workspace_id = ?",
            (pid, ws),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Pricebook item not found")
        conn.commit()
    return {"deleted": True, "pricebook_id": pid}


@router.get("/customers")
async def list_unified_customers(
    workspace_id: str = Query("demo_field_team", max_length=64),
    q: str = Query("", max_length=100),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Unified Customer 360 directory aggregating complaints, assets, billed/paid totals, and master profile."""
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key)
    _require_non_tech(auth, "access Customer 360 financial directory")
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        masters = conn.execute(
            "SELECT * FROM field_customers WHERE workspace_id = ?",
            (ws,),
        ).fetchall()
        cmps = conn.execute(
            "SELECT * FROM field_complaints WHERE workspace_id = ? AND COALESCE(archived_at, '') = '' ORDER BY updated_at DESC",
            (ws,),
        ).fetchall()
        assets = conn.execute(
            "SELECT * FROM field_service_products WHERE workspace_id = ?",
            (ws,),
        ).fetchall()

    directory: Dict[str, Dict[str, Any]] = {}
    for m in masters:
        key = m["customer_key"]
        directory[key] = {
            "customer_key": key,
            "customer_name": m["customer_name"],
            "customer_phone": m["customer_phone"] or "",
            "customer_email": m["customer_email"] or "",
            "customer_address": m["customer_address"] or "",
            "city": m["city"] or "",
            "customer_gstin": m["customer_gstin"] or "",
            "customer_state_code": m["customer_state_code"] or "24",
            "notes": m["notes"] or "",
            "total_tickets": 0,
            "open_tickets": 0,
            "assets_count": 0,
            "billed_inr": Decimal("0.00"),
            "paid_inr": Decimal("0.00"),
            "latest_ticket_no": "",
            "latest_updated_at": m["updated_at"],
        }

    for c in cmps:
        phone_key = _normalize_phone_digits(str(c["customer_phone"] or ""))
        name_key = str(c["customer_name"] or "").strip().lower()
        key = f"ph:{phone_key}" if len(phone_key) >= 8 else f"nm:{name_key}"
        entry = directory.setdefault(
            key,
            {
                "customer_key": key,
                "customer_name": c["customer_name"],
                "customer_phone": c["customer_phone"] or "",
                "customer_email": "",
                "customer_address": c["customer_address"] or "",
                "city": c["city"] or "",
                "customer_gstin": c["customer_gstin"] or "",
                "customer_state_code": c["customer_state_code"] or "24",
                "notes": "",
                "total_tickets": 0,
                "open_tickets": 0,
                "assets_count": 0,
                "billed_inr": Decimal("0.00"),
                "paid_inr": Decimal("0.00"),
                "latest_ticket_no": c["ticket_no"],
                "latest_updated_at": c["updated_at"],
            },
        )
        if not entry.get("latest_ticket_no"):
            entry["latest_ticket_no"] = c["ticket_no"]
        entry["total_tickets"] += 1
        if c["status"] not in TERMINAL_COMPLAINT_STATUSES:
            entry["open_tickets"] += 1
        if not entry["customer_gstin"] and c["customer_gstin"]:
            entry["customer_gstin"] = c["customer_gstin"]
        if str(c["status"] or "") != "CANCELED":
            entry["billed_inr"] += _dec2(c["quotation_amount_inr"])
            entry["paid_inr"] += _dec2(c["paid_amount_inr"])

    for a in assets:
        phone_key = _normalize_phone_digits(str(a["customer_phone"] or ""))
        name_key = str(a["customer_name"] or "").strip().lower()
        key = f"ph:{phone_key}" if len(phone_key) >= 8 else f"nm:{name_key}"
        if key not in directory:
            for k, v in directory.items():
                if v["customer_name"].strip().lower() == name_key:
                    key = k
                    break
        entry = directory.setdefault(
            key,
            {
                "customer_key": key,
                "customer_name": a["customer_name"],
                "customer_phone": a["customer_phone"] or "",
                "customer_email": "",
                "customer_address": a["site_address"] or "",
                "city": "",
                "customer_gstin": "",
                "customer_state_code": "24",
                "notes": "",
                "total_tickets": 0,
                "open_tickets": 0,
                "assets_count": 0,
                "billed_inr": Decimal("0.00"),
                "paid_inr": Decimal("0.00"),
                "latest_ticket_no": "",
                "latest_updated_at": a["updated_at"],
            },
        )
        entry["assets_count"] += 1

    search = q.strip().lower()
    out: List[Dict[str, Any]] = []
    for entry in directory.values():
        if search:
            hay = f"{entry['customer_name']} {entry['customer_phone']} {entry['city']} {entry['customer_gstin']}".lower()
            if search not in hay:
                continue
        billed = entry["billed_inr"].quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        paid = entry["paid_inr"].quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        unpaid = max(Decimal("0.00"), billed - paid).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        out.append(
            {
                **{k: v for k, v in entry.items() if k not in ("billed_inr", "paid_inr")},
                "billed_inr": str(billed),
                "paid_inr": str(paid),
                "unpaid_inr": str(unpaid),
            }
        )
    out.sort(key=lambda x: str(x.get("latest_updated_at") or ""), reverse=True)
    return {"workspace_id": ws, "customers": out}


@router.get("/customers/{customer_key}")
async def get_customer_360_detail(
    customer_key: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Deep Customer 360 timeline: profile, all complaints, owned AMC/warranty assets & financials."""
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key)
    _require_non_tech(auth, "view Customer 360 profile & financials")
    all_res = await list_unified_customers(workspace_id=ws, q="", x_algorise_key=x_algorise_key)
    target = next((c for c in all_res["customers"] if c["customer_key"] == customer_key), None)
    if not target:
        raise HTTPException(status_code=404, detail="Customer not found")

    phone_digits = _normalize_phone_digits(target["customer_phone"])
    name_low = target["customer_name"].strip().lower()
    with _connect() as conn:
        cmps = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM field_complaints WHERE workspace_id = ? AND COALESCE(archived_at, '') = '' ORDER BY updated_at DESC",
                (ws,),
            ).fetchall()
            if (len(phone_digits) >= 8 and _normalize_phone_digits(str(r["customer_phone"] or "")) == phone_digits)
            or (str(r["customer_name"] or "").strip().lower() == name_low)
        ]
        assets = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM field_service_products WHERE workspace_id = ? ORDER BY updated_at DESC",
                (ws,),
            ).fetchall()
            if (len(phone_digits) >= 8 and _normalize_phone_digits(str(r["customer_phone"] or "")) == phone_digits)
            or (str(r["customer_name"] or "").strip().lower() == name_low)
        ]
    return {"workspace_id": ws, "customer": target, "complaints": cmps, "assets": assets}


@router.post("/customers")
async def upsert_customer_master(
    req: FieldCustomerUpsertRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "create or update customer master profiles")
    ph_norm = _normalize_phone_digits(req.customer_phone)
    key = req.customer_key.strip() or (f"ph:{ph_norm}" if len(ph_norm) >= 8 else f"nm:{req.customer_name.strip().lower()}")
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        existing = conn.execute(
            "SELECT customer_id FROM field_customers WHERE workspace_id = ? AND customer_key = ?",
            (ws, key),
        ).fetchone()
        if existing:
            cust_id = existing["customer_id"]
            conn.execute(
                """
                UPDATE field_customers
                SET customer_name=?, customer_phone=?, customer_email=?, customer_address=?,
                    city=?, customer_gstin=?, customer_state_code=?, notes=?, updated_at=?
                WHERE customer_id=?
                """,
                (
                    req.customer_name.strip(),
                    req.customer_phone.strip(),
                    req.customer_email.strip(),
                    req.customer_address.strip(),
                    req.city.strip(),
                    req.customer_gstin.strip().upper(),
                    req.customer_state_code.strip() or "24",
                    req.notes.strip(),
                    now,
                    cust_id,
                ),
            )
        else:
            cust_id = f"CUS-{uuid.uuid4().hex[:8].upper()}"
            conn.execute(
                """
                INSERT INTO field_customers
                (customer_id, workspace_id, customer_key, customer_name, customer_phone, customer_email,
                 customer_address, city, customer_gstin, customer_state_code, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cust_id, ws, key, req.customer_name.strip(), req.customer_phone.strip(),
                    req.customer_email.strip(), req.customer_address.strip(), req.city.strip(),
                    req.customer_gstin.strip().upper(), req.customer_state_code.strip() or "24",
                    req.notes.strip(), now, now,
                ),
            )
        conn.commit()
        row = dict(conn.execute("SELECT * FROM field_customers WHERE customer_id = ?", (cust_id,)).fetchone())
    return {"saved": True, "customer": row}


@router.get("/dispatch-board")
async def get_dispatch_board(
    workspace_id: str = Query("demo_field_team", max_length=64),
    date_str: str = Query("", max_length=16),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Technician x Day Time-Slot Dispatch Schedule Board & unassigned backlog."""
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key)
    is_tech = _is_tech_role(auth.get("role"))
    caller_rep = str(auth.get("rep_code") or "").strip().upper()
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        sla_cfg = _get_ws_sla_params(conn, ws)
        target_date = (date_str or "").strip()[:10]
        if not target_date:
            target_date = (datetime.now(timezone.utc) + timedelta(minutes=sla_cfg["tz_offset_min"])).date().isoformat()
        reps = [
            {k: v for k, v in dict(r).items() if k not in ("pin_salt", "pin_hash")}
            for r in conn.execute(
                "SELECT * FROM field_reps WHERE workspace_id = ? AND is_active = 1 ORDER BY rep_code ASC",
                (ws,),
            ).fetchall()
        ]
        cmps = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM field_complaints WHERE workspace_id = ? AND COALESCE(archived_at, '') = '' AND status NOT IN ('RESOLVED', 'CANCELED') ORDER BY priority ASC, created_at ASC",
                (ws,),
            ).fetchall()
        ]

    start_hr = sla_cfg["work_start_hour"]
    end_hr = max(start_hr + 1, sla_cfg["work_end_hour"])
    slots = [f"{h:02d}:00" for h in range(start_hr, end_hr)]
    engineers: List[Dict[str, Any]] = []
    scheduled_ids = set()
    total_conflicts = 0

    for rep in reps:
        rc = rep["rep_code"]
        rep_jobs = [
            c for c in cmps
            if str(c.get("assigned_rep_code") or "").upper() == rc
            and str(c.get("scheduled_start_at") or "").startswith(target_date)
        ]
        rep_jobs.sort(key=lambda c: str(c.get("scheduled_start_at") or ""))
        for j in rep_jobs:
            scheduled_ids.add(j["complaint_id"])
            j["signature_data"] = ""
            if is_tech:
                j["closure_otp"] = ""
                if caller_rep and rc != caller_rep:
                    j["customer_phone"] = ""
                    j["customer_address"] = ""
        load_mins = sum(int(j.get("scheduled_duration_min") or 60) for j in rep_jobs)
        # Overlap check within this engineer's day
        for idx in range(len(rep_jobs) - 1):
            try:
                s1 = datetime.fromisoformat(str(rep_jobs[idx]["scheduled_start_at"])[:16])
                e1 = s1 + timedelta(minutes=int(rep_jobs[idx].get("scheduled_duration_min") or 60))
                s2 = datetime.fromisoformat(str(rep_jobs[idx + 1]["scheduled_start_at"])[:16])
                if s2 < e1:
                    rep_jobs[idx]["slot_conflict"] = True
                    rep_jobs[idx + 1]["slot_conflict"] = True
                    total_conflicts += 1
            except ValueError:
                pass
        day_cap = max(60, (end_hr - start_hr) * 60)
        engineers.append(
            {
                "rep_code": rc,
                "full_name": rep["full_name"],
                "role_title": rep["role_title"],
                "territory": rep["territory"],
                "duty_status": rep["duty_status"],
                "jobs": rep_jobs,
                "load_minutes": load_mins,
                "utilization_pct": min(100, round(load_mins * 100 / day_cap)),
            }
        )

    unassigned_jobs = [] if is_tech else [c for c in cmps if not str(c.get("assigned_rep_code") or "").strip()]
    unscheduled_jobs = [
        c for c in cmps
        if str(c.get("assigned_rep_code") or "").strip()
        and c["complaint_id"] not in scheduled_ids
        and not str(c.get("scheduled_start_at") or "").strip()
        and (not is_tech or str(c.get("assigned_rep_code") or "").upper() == caller_rep)
    ]
    other_day_jobs = [c for c in cmps if str(c.get("scheduled_start_at") or "").strip() and not str(c.get("scheduled_start_at") or "").startswith(target_date)]
    return {
        "workspace_id": ws,
        "date": target_date,
        "work_start_hour": start_hr,
        "work_end_hour": end_hr,
        "slots": slots,
        "engineers": engineers,
        "unassigned_jobs": unassigned_jobs,
        "unscheduled_jobs": unscheduled_jobs,
        "other_day_jobs": other_day_jobs,
        "conflicts_count": total_conflicts,
    }


@router.get("/reps/ta-da-summary")
async def get_reps_ta_da_summary(
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Per-technician travel distance and verified INR 8.50/km TA/DA reimbursement summary."""
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key)
    is_tech = _is_tech_role(auth.get("role"))
    caller_rep = str(auth.get("rep_code") or "").strip().upper()
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        if is_tech and caller_rep:
            reps = conn.execute("SELECT rep_code, full_name, territory, duty_status FROM field_reps WHERE workspace_id = ? AND rep_code = ? ORDER BY rep_code ASC", (ws, caller_rep)).fetchall()
        else:
            reps = conn.execute("SELECT rep_code, full_name, territory, duty_status FROM field_reps WHERE workspace_id = ? ORDER BY rep_code ASC", (ws,)).fetchall()
        pings = conn.execute(
            """
            SELECT rep_code,
                   COUNT(*) AS ping_count,
                   COALESCE(SUM(distance_from_prev_km), 0.0) AS total_km,
                   COALESCE(SUM(CASE WHEN COALESCE(verification_status, 'VERIFIED_GPS') = 'VERIFIED_GPS' THEN distance_from_prev_km ELSE 0.0 END), 0.0) AS verified_km,
                   COALESCE(SUM(CASE WHEN verification_status = 'IMPOSSIBLE_SPEED_SPOOF' THEN 1 ELSE 0 END), 0) AS spoof_count
            FROM field_attendance_pings
            WHERE workspace_id = ?
            GROUP BY rep_code
            """,
            (ws,),
        ).fetchall()
    by_code = {str(p["rep_code"]).upper(): dict(p) for p in pings}
    summary = []
    for r in reps:
        code = str(r["rep_code"]).upper()
        st = by_code.get(code, {})
        v_km = round(float(st.get("verified_km") or 0.0), 2)
        allowance = (Decimal(str(v_km)) * TA_DA_RATE_INR_PER_KM).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        summary.append(
            {
                "rep_code": code,
                "full_name": r["full_name"],
                "territory": r["territory"],
                "duty_status": r["duty_status"],
                "ping_count": int(st.get("ping_count") or 0),
                "total_km": round(float(st.get("total_km") or 0.0), 2),
                "verified_km": v_km,
                "spoof_count": int(st.get("spoof_count") or 0),
                "ta_da_inr": str(allowance),
            }
        )
    return {"workspace_id": ws, "rate_per_km_inr": str(TA_DA_RATE_INR_PER_KM), "rep_ta_da": summary}


# ---------------------------------------------------------------------------
# Service & Complaint Endpoints (14 Operational Statuses + Master Ledger)
# ---------------------------------------------------------------------------


@router.get("/complaints")
async def list_field_complaints(
    workspace_id: str = Query("demo_field_team", max_length=64),
    status: str = Query("", max_length=32),
    priority: str = Query("", max_length=16),
    rep_code: str = Query("", max_length=24),
    q: str = Query("", max_length=100),
    include_archived: bool = Query(False),
    sort: str = Query("updated", max_length=24),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key)
    is_tech = _is_tech_role(auth.get("role"))
    caller_rep = str(auth.get("rep_code") or "").strip().upper()
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        sql = ["SELECT * FROM field_complaints WHERE workspace_id = ?"]
        params: List[Any] = [ws]
        if not include_archived:
            sql.append("AND COALESCE(archived_at, '') = ''")
        st_raw = status.strip().upper()
        if st_raw and st_raw != "ALL_COMPLAINS":
            st = _normalize_complaint_status_ws(conn, ws, st_raw)
            sql.append("AND status = ?")
            params.append(st)
        pr = priority.strip().upper()
        if pr:
            sql.append("AND priority = ?")
            params.append(pr)
        rc = caller_rep if (is_tech and caller_rep) else rep_code.strip().upper()
        if rc:
            sql.append("AND assigned_rep_code = ?")
            params.append(rc)
        search = q.strip().lower()
        if search:
            like = f"%{search}%"
            sql.append(
                "AND (LOWER(ticket_no) LIKE ? OR LOWER(customer_name) LIKE ? OR LOWER(customer_phone) LIKE ? OR LOWER(product_name) LIKE ? OR LOWER(serial_no) LIKE ? OR LOWER(issue_summary) LIKE ?)"
            )
            params.extend([like, like, like, like, like, like])
        sql.append("ORDER BY updated_at DESC")
        rows = [dict(r) for r in conn.execute(" ".join(sql), tuple(params)).fetchall()]
        for r in rows:
            r["has_signature"] = bool(r.get("signature_data"))
            r["signature_data"] = ""
            r["otp_active"] = bool(r.get("closure_otp"))
            if is_tech:
                r["closure_otp"] = ""
        counts = _compute_complaint_counts(conn, ws)

    if sort.strip().lower() == "urgency":
        now_iso = datetime.now(timezone.utc).isoformat()
        rows.sort(
            key=lambda r: (
                1 if r["status"] in TERMINAL_COMPLAINT_STATUSES else 0,
                0 if (r["status"] not in TERMINAL_COMPLAINT_STATUSES and r.get("sla_due_at") and r["sla_due_at"] < now_iso) else 1,
                PRIORITY_RANK.get(str(r.get("priority") or "NORMAL"), 2),
                str(r.get("sla_due_at") or "9999"),
            )
        )
    return {"workspace_id": ws, "complaint_counts": counts, "complaints": rows}


@router.get("/complaints/check-coverage")
async def check_complaint_asset_coverage(
    workspace_id: str = Query("demo_field_team", max_length=64),
    serial_no: str = Query("", max_length=80),
    customer_phone: str = Query("", max_length=32),
    customer_name: str = Query("", max_length=140),
    product_name: str = Query("", max_length=140),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Check if customer device serial/phone matches an Active AMC or Factory Warranty record."""
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    now_dt = datetime.now(timezone.utc)
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        matched = _find_matching_asset(conn, ws, serial_no, customer_phone, customer_name, product_name)
    b_type, summary = _asset_coverage_info(matched, now_dt)
    return {
        "workspace_id": ws,
        "matched": bool(matched),
        "billing_type": b_type,
        "coverage_summary": summary,
        "asset": matched,
    }


@router.post("/complaints/bulk-action")
async def bulk_action_complaints(
    req: FieldComplaintBulkActionRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "execute bulk dispatch updates")
    actor = _safe_actor(req.actor_name, auth)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()

    new_st: Optional[str] = None
    new_prio: Optional[str] = None
    if req.priority:
        cand_pr = req.priority.strip().upper()
        if cand_pr not in VALID_PRIORITIES:
            raise HTTPException(status_code=400, detail=f"priority must be one of {VALID_PRIORITIES}")
        new_prio = cand_pr
    norm_slot = _normalize_schedule_start(req.scheduled_start_at) if req.scheduled_start_at is not None else None

    updated_ids: List[str] = []
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        if req.status:
            new_st = _normalize_complaint_status_ws(conn, ws, req.status)
        sla_cfg = _get_ws_sla_params(conn, ws)
        rep_code_set: Optional[str] = None
        rep_name_set = ""
        rep_role_set = ""
        if req.assigned_rep_code is not None:
            rep_code_set = req.assigned_rep_code.strip().upper()
            if rep_code_set:
                rep = conn.execute(
                    "SELECT full_name, role_title FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
                    (ws, rep_code_set),
                ).fetchone()
                rep_name_set = rep["full_name"] if rep else rep_code_set
                rep_role_set = str((rep["role_title"] if rep else "") or "Field Service Engineer")

        for raw_cid in req.complaint_ids:
            cid = str(raw_cid or "").strip().upper()
            if not cid:
                continue
            cur = conn.execute(
                "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
                (cid, ws),
            ).fetchone()
            if not cur:
                continue
            old_st = str(cur["status"] or "")
            eff_st = new_st or old_st
            eff_pr = new_prio or str(cur["priority"] or "NORMAL")
            eff_rc = rep_code_set if rep_code_set is not None else str(cur["assigned_rep_code"] or "")
            eff_rn = rep_name_set if rep_code_set is not None else str(cur["assigned_rep_name"] or "")
            eff_rr = rep_role_set if rep_code_set is not None else str((cur["assigned_rep_role"] if "assigned_rep_role" in cur.keys() else "") or "")
            eff_slot = norm_slot if norm_slot is not None else str(cur["scheduled_start_at"] or "")
            eff_sched_lbl = _format_schedule_label(eff_slot) if norm_slot else str(cur["scheduled_at"] or "")
            res_at = (cur["resolved_at"] or now) if eff_st in TERMINAL_COMPLAINT_STATUSES else ""
            sla_due, sla_paused_at, paused_min = _apply_sla_transition(cur, old_st, eff_st, now_dt, sla_cfg, new_prio=new_prio)
            conn.execute(
                """
                UPDATE field_complaints
                SET status=?, priority=?, assigned_rep_code=?, assigned_rep_name=?, assigned_rep_role=?,
                    scheduled_start_at=?, scheduled_at=?, sla_due_at=?, sla_paused_at=?, sla_paused_minutes=?,
                    resolved_at=?, version=COALESCE(version, 1)+1, updated_at=?
                WHERE complaint_id=?
                """,
                (eff_st, eff_pr, eff_rc, eff_rn, eff_rr, eff_slot, eff_sched_lbl, sla_due, sla_paused_at, paused_min, res_at, now, cid),
            )
            conn.execute(
                """
                INSERT INTO field_complaint_history
                (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (f"HIS-{uuid.uuid4().hex[:8].upper()}", ws, cid, old_st, eff_st, actor, f"Bulk update ({eff_st}, {eff_rc or 'Unassigned'})", now),
            )
            updated_ids.append(cid)
        evt = _emit_field_sync_event(
            conn, ws, "complaint.bulk_updated", "complaint", ws,
            actor_name=actor, payload={"updated_ids": updated_ids, "status": new_st}, created_at=now,
        )
        conn.commit()
        counts = _compute_complaint_counts(conn, ws)
    _broadcast_field_sync_event(ws, evt)
    return {"updated_count": len(updated_ids), "updated_ids": updated_ids, "complaint_counts": counts, "sync_seq": evt["seq"]}


@router.get("/complaints/duplicates")
async def check_complaint_duplicates(
    workspace_id: str = Query("demo_field_team", max_length=64),
    customer_phone: str = Query("", max_length=32),
    serial_no: str = Query("", max_length=80),
    product_name: str = Query("", max_length=140),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        matches = _find_duplicate_complaints(conn, ws, customer_phone, serial_no, product_name)
    return {"workspace_id": ws, "duplicates": matches}


@router.post("/complaints/bulk-import")
async def bulk_import_complaints(
    req: FieldComplaintBulkImportRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "bulk import CSV complaints")
    actor = _safe_actor(req.actor_name, auth)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    imported: List[str] = []

    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        sla_cfg = _get_ws_sla_params(conn, ws)
        conn.execute("BEGIN IMMEDIATE;")
        rep_rows = conn.execute(
            "SELECT rep_code, full_name FROM field_reps WHERE workspace_id = ?",
            (ws,),
        ).fetchall()
        rep_map = {str(r["rep_code"]).upper(): str(r["full_name"]) for r in rep_rows}

        rows_exist = conn.execute(
            "SELECT ticket_no FROM field_complaints WHERE workspace_id = ?",
            (ws,),
        ).fetchall()
        max_num = 1000
        for r in rows_exist:
            m = re.search(r"(\d+)$", str(r["ticket_no"] or ""))
            if m:
                max_num = max(max_num, int(m.group(1)))

        for idx, item in enumerate(req.items, start=1):
            st = _normalize_complaint_status(item.status)
            prio = item.priority.strip().upper()
            if prio not in VALID_PRIORITIES:
                prio = "NORMAL"
            sla_due = _compute_sla_due_at(prio, now_dt, **sla_cfg)
            cid = f"CMP-{uuid.uuid4().hex[:8].upper()}"
            tno = f"TKT-{max_num + idx}"
            tok = f"trk_{secrets.token_urlsafe(10)}"
            rc = item.assigned_rep_code.strip().upper()
            rn = rep_map.get(rc, rc) if rc else ""
            q_amt = str(Decimal(str(item.quotation_amount_inr)).quantize(TWOPLACES, rounding=ROUND_HALF_UP))
            res_at = now if st in TERMINAL_COMPLAINT_STATUSES else ""
            paused_at = now if st in PAUSED_COMPLAINT_STATUSES else ""

            conn.execute(
                """
                INSERT INTO field_complaints
                (complaint_id, workspace_id, ticket_no, customer_name, customer_phone, customer_address, city,
                 product_name, serial_no, issue_summary, status, priority, assigned_rep_code, assigned_rep_name,
                 quotation_amount_inr, vendor_or_courier, scheduled_at, sla_due_at, resolution_notes,
                 created_at, updated_at, resolved_at, tracking_token, sla_paused_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, 'Imported via CSV', ?, ?, ?, ?, ?)
                """,
                (
                    cid, ws, tno, item.customer_name.strip(), item.customer_phone.strip(),
                    item.customer_address.strip(), item.city.strip(), item.product_name.strip(),
                    item.serial_no.strip(), item.issue_summary.strip(), st, prio, rc, rn,
                    q_amt, sla_due, now, now, res_at, tok, paused_at,
                ),
            )
            conn.execute(
                """
                INSERT INTO field_complaint_history
                (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
                VALUES (?, ?, ?, '', ?, ?, 'Bulk CSV migration import', ?)
                """,
                (f"HIS-{uuid.uuid4().hex[:8].upper()}", ws, cid, st, actor, now),
            )
            imported.append(tno)
        conn.commit()
        counts = _compute_complaint_counts(conn, ws)

    return {"imported_count": len(imported), "ticket_numbers": imported, "complaint_counts": counts}


@router.get("/complaints/{complaint_id}")
async def get_field_complaint_detail(
    complaint_id: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key)
    cid = complaint_id.strip().upper()
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        row = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Complaint not found")
        _assert_ticket_access(auth, row)
        items = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM field_complaint_items WHERE complaint_id = ? AND workspace_id = ? ORDER BY created_at ASC",
                (cid, ws),
            ).fetchall()
        ]
        history = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM field_complaint_history WHERE complaint_id = ? AND workspace_id = ? ORDER BY created_at DESC",
                (cid, ws),
            ).fetchall()
        ]
        attachments = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM field_complaint_attachments WHERE complaint_id = ? AND workspace_id = ? ORDER BY created_at DESC",
                (cid, ws),
            ).fetchall()
        ]
    comp = dict(row)
    if not str(comp.get("assigned_rep_role") or "").strip() and comp.get("assigned_rep_code"):
        with _connect() as conn:
            tm_r = conn.execute(
                "SELECT role_title, role FROM field_team_members WHERE workspace_id = ? AND user_code = ?",
                (ws, str(comp["assigned_rep_code"]).strip().upper()),
            ).fetchone()
            comp["assigned_rep_role"] = (tm_r["role_title"] or tm_r["role"]) if tm_r else "Field Service Engineer"
    comp["otp_active"] = bool(comp.get("closure_otp"))
    if _is_tech_role(auth.get("role")):
        comp["closure_otp"] = ""
    return {"workspace_id": ws, "complaint": comp, "items": items, "attachments": attachments, "history": history}


@router.post("/complaints")
async def create_field_complaint(
    req: FieldComplaintCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
    x_idempotency_key: str = Header("", alias="X-Idempotency-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    actor = _safe_actor(req.actor_name, auth)
    c_name = req.customer_name.strip()
    p_name = req.product_name.strip()
    i_sum = req.issue_summary.strip()
    if len(c_name) < 2 or len(p_name) < 2 or len(i_sum) < 2:
        raise HTTPException(
            status_code=400,
            detail="Customer Name, Product/Model Name, and Fault Summary each require at least 2 characters.",
        )
    if x_idempotency_key:
        with _connect() as conn:
            cached = _check_idempotency(conn, x_idempotency_key, ws, "create_complaint")
            if cached:
                return cached
    prio = req.priority.strip().upper()
    if prio not in VALID_PRIORITIES:
        raise HTTPException(status_code=400, detail=f"priority must be one of {VALID_PRIORITIES}")

    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    cid = f"CMP-{uuid.uuid4().hex[:8].upper()}"
    tok = f"trk_{secrets.token_urlsafe(10)}"
    rc = req.assigned_rep_code.strip().upper()
    norm_start = _normalize_schedule_start(req.scheduled_start_at)
    sched_text = req.scheduled_at.strip() or (_format_schedule_label(norm_start) if norm_start else "")
    q_amt = str(Decimal(str(req.quotation_amount_inr)).quantize(TWOPLACES, rounding=ROUND_HALF_UP))
    pay_st = req.payment_status.strip().upper()
    if pay_st not in VALID_PAYMENT_STATUSES:
        raise HTTPException(status_code=400, detail=f"payment_status must be one of {VALID_PAYMENT_STATUSES}")
    paid_amt = str(_dec2(req.paid_amount_inr))

    pending_evt: Optional[Dict[str, Any]] = None
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        st = _normalize_complaint_status_ws(conn, ws, req.status)
        rc_cause = _validate_root_cause_ws(conn, ws, req.root_cause)
        pay_mode = _validate_payment_mode_ws(conn, ws, req.payment_mode)
        res_at = now if st in TERMINAL_COMPLAINT_STATUSES else ""
        paused_at = now if st in PAUSED_COMPLAINT_STATUSES else ""
        sla_cfg = _get_ws_sla_params(conn, ws)
        sla_due = _compute_sla_due_at(prio, now_dt, req.sla_hours, **sla_cfg)
        dupes = _find_duplicate_complaints(
            conn, ws, req.customer_phone, req.serial_no, p_name
        )
        if dupes and req.strict_duplicate_check:
            raise HTTPException(
                status_code=409,
                detail=f"Open duplicate ticket {dupes[0]['ticket_no']} already exists for this customer/device",
            )

        linked_asset_id = req.asset_id.strip().upper()
        matched_asset = None
        if linked_asset_id:
            arow = conn.execute(
                "SELECT * FROM field_service_products WHERE asset_id = ? AND workspace_id = ?",
                (linked_asset_id, ws),
            ).fetchone()
            matched_asset = dict(arow) if arow else None
        if not matched_asset:
            matched_asset = _find_matching_asset(conn, ws, req.serial_no, req.customer_phone, c_name, p_name)
            if matched_asset:
                linked_asset_id = str(matched_asset["asset_id"])

        req_btype = (req.billing_type or "").strip().upper()
        if req_btype:
            if req_btype not in VALID_BILLING_TYPES:
                raise HTTPException(status_code=400, detail=f"billing_type must be one of {VALID_BILLING_TYPES}")
            b_type = req_btype
        else:
            b_type, _ = _asset_coverage_info(matched_asset, now_dt)

        schedule_conflicts = _find_schedule_conflicts(conn, ws, rc, norm_start, req.scheduled_duration_min)

        rep_name = ""
        rep_role = ""
        if rc:
            rep = conn.execute(
                "SELECT full_name, role_title FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
                (ws, rc),
            ).fetchone()
            tm_r = conn.execute(
                "SELECT full_name, role_title, role FROM field_team_members WHERE workspace_id = ? AND user_code = ?",
                (ws, rc),
            ).fetchone()
            rep_name = (rep["full_name"] if rep else (tm_r["full_name"] if tm_r else rc))
            rep_role = str((tm_r["role_title"] if tm_r else (rep["role_title"] if rep else "")) or "Field Service Engineer")

        for attempt in range(4):
            try:
                conn.execute("BEGIN IMMEDIATE;")
                tno = _next_ticket_no(conn, ws)
                conn.execute(
                    """
                    INSERT INTO field_complaints
                    (complaint_id, workspace_id, ticket_no, customer_name, customer_phone, customer_address, city,
                     product_name, device_category, service_category, serial_no, issue_summary, status, priority,
                     assigned_rep_code, assigned_rep_name, assigned_rep_role, quotation_amount_inr, vendor_or_courier,
                     scheduled_at, sla_due_at, resolution_notes, completion_remarks, customer_closure_notes,
                     created_at, updated_at, resolved_at, tracking_token, root_cause, sla_paused_at, customer_lat, customer_lng,
                     customer_gstin, customer_state_code, payment_status, payment_mode, paid_amount_inr, payment_ref,
                     billing_type, asset_id, scheduled_start_at, scheduled_duration_min, version)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                    """,
                    (
                        cid, ws, tno, c_name, req.customer_phone.strip(),
                        req.customer_address.strip(), req.city.strip(), p_name,
                        req.device_category.strip(), req.service_category.strip(),
                        req.serial_no.strip(), i_sum, st, prio, rc, rep_name, rep_role,
                        q_amt, req.vendor_or_courier.strip(), sched_text, sla_due,
                        req.resolution_notes.strip(), req.completion_remarks.strip(), req.customer_closure_notes.strip(),
                        now, now, res_at, tok, rc_cause, paused_at,
                        req.customer_lat, req.customer_lng,
                        req.customer_gstin.strip().upper(), req.customer_state_code.strip() or "24",
                        pay_st, pay_mode, paid_amt, req.payment_ref.strip(),
                        b_type, linked_asset_id, norm_start, int(req.scheduled_duration_min or 60),
                    ),
                )
                if req.items:
                    items_total = _insert_complaint_items(conn, ws, cid, req.items, now)
                    if Decimal(q_amt) == Decimal("0.00") and items_total > Decimal("0.00"):
                        conn.execute(
                            "UPDATE field_complaints SET quotation_amount_inr = ? WHERE complaint_id = ?",
                            (str(items_total), cid),
                        )
                cov_suffix = f" [{b_type}]" if b_type != "PAID_REPAIR" else ""
                conn.execute(
                    """
                    INSERT INTO field_complaint_history
                    (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
                    VALUES (?, ?, ?, '', ?, ?, ?, ?)
                    """,
                    (
                        f"HIS-{uuid.uuid4().hex[:8].upper()}",
                        ws,
                        cid,
                        st,
                        actor,
                        (req.resolution_notes.strip() or f"Complaint logged under {st}") + cov_suffix,
                        now,
                    ),
                )
                pending_evt = _emit_field_sync_event(
                    conn, ws, "complaint.created", "complaint", cid,
                    rep_code=rc, actor_name=actor, payload={"ticket_no": tno, "status": st, "customer_name": c_name}, created_at=now,
                )
                conn.commit()
                break
            except sqlite3.IntegrityError:
                conn.rollback()
                if attempt == 3:
                    raise HTTPException(status_code=409, detail="Concurrent ticket collision; please retry")

        row = conn.execute("SELECT * FROM field_complaints WHERE complaint_id = ?", (cid,)).fetchone()
        counts = _compute_complaint_counts(conn, ws)
        out = {
            "created": True,
            "complaint": dict(row),
            "complaint_counts": counts,
            "possible_duplicates": dupes,
            "schedule_conflicts": schedule_conflicts,
            "sync_seq": pending_evt["seq"] if pending_evt else 0,
        }
        if x_idempotency_key:
            _save_idempotency(conn, x_idempotency_key, ws, "create_complaint", out, now)
            conn.commit()
    if pending_evt:
        _broadcast_field_sync_event(ws, pending_evt)
    return out


@router.patch("/complaints/{complaint_id}")
async def update_field_complaint(
    complaint_id: str,
    req: FieldComplaintUpdateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
    if_match: str = Header("", alias="If-Match"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    if _is_tech_role(auth.get("role")):
        provided = set(req.model_fields_set) if hasattr(req, "model_fields_set") else set(req.__fields_set__)
        disallowed = provided - TECH_PATCH_ALLOWED_FIELDS
        if disallowed:
            raise HTTPException(
                status_code=403,
                detail=f"Engineer cannot alter Office/Admin ticket fields: {sorted(disallowed)}",
            )
    actor = _safe_actor(req.actor_name, auth)
    cid = complaint_id.strip().upper()
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    exp_ver = _parse_expected_version(req.expected_version, if_match)

    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Complaint not found")
        _assert_ticket_access(auth, cur)
        cur_ver = int(cur["version"] or 1)
        if exp_ver is not None and exp_ver != cur_ver:
            srv_c = dict(cur)
            if _is_tech_role(auth.get("role")):
                srv_c["closure_otp"] = ""
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "VERSION_CONFLICT",
                    "message": f"{cur['ticket_no']} was modified by another user (v{cur_ver}). Review latest changes before saving.",
                    "server_version": cur_ver,
                    "server_updated_at": cur["updated_at"],
                    "server_complaint": srv_c,
                },
            )

        old_status = str(cur["status"] or "")
        new_status = _normalize_complaint_status_ws(conn, ws, req.status) if req.status is not None else old_status

        new_prio = str(cur["priority"] or "NORMAL")
        if req.priority is not None:
            cand_pr = req.priority.strip().upper()
            if cand_pr not in VALID_PRIORITIES:
                raise HTTPException(status_code=400, detail=f"priority must be one of {VALID_PRIORITIES}")
            new_prio = cand_pr

        new_root_cause = str(cur["root_cause"] or "")
        if req.root_cause is not None:
            new_root_cause = _validate_root_cause_ws(conn, ws, req.root_cause)

        rep_code = cur["assigned_rep_code"]
        rep_name = cur["assigned_rep_name"]
        rep_role = cur["assigned_rep_role"] if "assigned_rep_role" in cur.keys() else ""
        if req.assigned_rep_code is not None:
            rep_code = req.assigned_rep_code.strip().upper()
            if rep_code:
                rep = conn.execute(
                    "SELECT full_name, role_title FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
                    (ws, rep_code),
                ).fetchone()
                tm_r = conn.execute(
                    "SELECT full_name, role_title, role FROM field_team_members WHERE workspace_id = ? AND user_code = ?",
                    (ws, rep_code),
                ).fetchone()
                rep_name = rep["full_name"] if rep else (tm_r["full_name"] if tm_r else rep_code)
                rep_role = str((tm_r["role_title"] if tm_r else (rep["role_title"] if rep else "")) or "Field Service Engineer")
            else:
                rep_name = ""
                rep_role = ""

        q_amt = cur["quotation_amount_inr"]
        if req.quotation_amount_inr is not None:
            q_amt = str(Decimal(str(req.quotation_amount_inr)).quantize(TWOPLACES, rounding=ROUND_HALF_UP))

        res_at = cur["resolved_at"]
        if new_status in TERMINAL_COMPLAINT_STATUSES and not res_at:
            res_at = now
        elif new_status not in TERMINAL_COMPLAINT_STATUSES:
            res_at = ""

        sla_cfg = _get_ws_sla_params(conn, ws)
        sla_due_at, sla_paused_at, paused_minutes = _apply_sla_transition(
            cur, old_status, new_status, now_dt, sla_cfg, new_prio=req.priority and new_prio
        )

        norm_start = (
            _normalize_schedule_start(req.scheduled_start_at)
            if req.scheduled_start_at is not None
            else str(cur["scheduled_start_at"] or "")
        )
        sched_dur = (
            int(req.scheduled_duration_min)
            if req.scheduled_duration_min is not None
            else int(cur["scheduled_duration_min"] or 60)
        )
        sched_txt = (
            req.scheduled_at.strip()
            if req.scheduled_at is not None
            else (
                _format_schedule_label(norm_start)
                if (req.scheduled_start_at is not None and norm_start)
                else cur["scheduled_at"]
            )
        )
        b_type = str(cur["billing_type"] or "PAID_REPAIR")
        if req.billing_type is not None:
            cand_bt = req.billing_type.strip().upper()
            if cand_bt not in VALID_BILLING_TYPES:
                raise HTTPException(status_code=400, detail=f"billing_type must be one of {VALID_BILLING_TYPES}")
            b_type = cand_bt
        a_id = req.asset_id.strip().upper() if req.asset_id is not None else str(cur["asset_id"] or "")

        upd = {
            "customer_name": req.customer_name.strip() if req.customer_name is not None else cur["customer_name"],
            "customer_phone": req.customer_phone.strip() if req.customer_phone is not None else cur["customer_phone"],
            "customer_address": req.customer_address.strip() if req.customer_address is not None else cur["customer_address"],
            "city": req.city.strip() if req.city is not None else cur["city"],
            "product_name": req.product_name.strip() if req.product_name is not None else cur["product_name"],
            "device_category": req.device_category.strip() if req.device_category is not None else (cur["device_category"] if "device_category" in cur.keys() else ""),
            "service_category": req.service_category.strip() if req.service_category is not None else (cur["service_category"] if "service_category" in cur.keys() else ""),
            "serial_no": req.serial_no.strip() if req.serial_no is not None else cur["serial_no"],
            "issue_summary": req.issue_summary.strip() if req.issue_summary is not None else cur["issue_summary"],
            "vendor_or_courier": req.vendor_or_courier.strip() if req.vendor_or_courier is not None else cur["vendor_or_courier"],
            "scheduled_at": sched_txt,
            "resolution_notes": req.resolution_notes.strip() if req.resolution_notes is not None else cur["resolution_notes"],
            "completion_remarks": req.completion_remarks.strip() if req.completion_remarks is not None else (cur["completion_remarks"] if "completion_remarks" in cur.keys() else ""),
            "customer_closure_notes": req.customer_closure_notes.strip() if req.customer_closure_notes is not None else (cur["customer_closure_notes"] if "customer_closure_notes" in cur.keys() else ""),
            "signature_data": _validate_image_data_url(req.signature_data, "signature") if req.signature_data is not None else cur["signature_data"],
            "signed_by_name": req.signed_by_name.strip() if req.signed_by_name is not None else (cur["signed_by_name"] if "signed_by_name" in cur.keys() else ""),
            "checklist_json": req.checklist_json if req.checklist_json is not None else (cur["checklist_json"] if "checklist_json" in cur.keys() else "[]"),
            "customer_lat": req.customer_lat if req.customer_lat is not None else cur["customer_lat"],
            "customer_lng": req.customer_lng if req.customer_lng is not None else cur["customer_lng"],
            "customer_gstin": req.customer_gstin.strip().upper() if req.customer_gstin is not None else (cur["customer_gstin"] or ""),
            "customer_state_code": req.customer_state_code.strip() if req.customer_state_code is not None else (cur["customer_state_code"] or "24"),
            "payment_ref": req.payment_ref.strip() if req.payment_ref is not None else (cur["payment_ref"] or ""),
        }
        pay_st = str(cur["payment_status"] or "UNPAID")
        if req.payment_status is not None:
            cand_ps = req.payment_status.strip().upper()
            if cand_ps not in VALID_PAYMENT_STATUSES:
                raise HTTPException(status_code=400, detail=f"payment_status must be one of {VALID_PAYMENT_STATUSES}")
            pay_st = cand_ps
        pay_mode = str(cur["payment_mode"] or "")
        if req.payment_mode is not None:
            pay_mode = _validate_payment_mode_ws(conn, ws, req.payment_mode)
        paid_amt = str(_dec2(req.paid_amount_inr)) if req.paid_amount_inr is not None else (cur["paid_amount_inr"] or "0.00")

        schedule_conflicts = _find_schedule_conflicts(conn, ws, rep_code, norm_start, sched_dur, exclude_cid=cid)

        conn.execute(
            """
            UPDATE field_complaints
            SET customer_name=?, customer_phone=?, customer_address=?, city=?,
                product_name=?, device_category=?, service_category=?, serial_no=?, issue_summary=?, status=?, priority=?,
                assigned_rep_code=?, assigned_rep_name=?, assigned_rep_role=?, quotation_amount_inr=?,
                vendor_or_courier=?, scheduled_at=?, sla_due_at=?, sla_paused_at=?,
                sla_paused_minutes=?, resolution_notes=?, completion_remarks=?, customer_closure_notes=?,
                root_cause=?, signature_data=?, signed_by_name=?, checklist_json=?,
                customer_lat=?, customer_lng=?, customer_gstin=?, customer_state_code=?,
                payment_status=?, payment_mode=?, paid_amount_inr=?, payment_ref=?,
                billing_type=?, asset_id=?, scheduled_start_at=?, scheduled_duration_min=?,
                version=COALESCE(version, 1)+1, updated_at=?, resolved_at=?
            WHERE complaint_id=?
            """,
            (
                upd["customer_name"],
                upd["customer_phone"],
                upd["customer_address"],
                upd["city"],
                upd["product_name"],
                upd["device_category"],
                upd["service_category"],
                upd["serial_no"],
                upd["issue_summary"],
                new_status,
                new_prio,
                rep_code,
                rep_name,
                rep_role,
                q_amt,
                upd["vendor_or_courier"],
                upd["scheduled_at"],
                sla_due_at,
                sla_paused_at,
                paused_minutes,
                upd["resolution_notes"],
                upd["completion_remarks"],
                upd["customer_closure_notes"],
                new_root_cause,
                upd["signature_data"],
                upd["signed_by_name"],
                upd["checklist_json"],
                upd["customer_lat"],
                upd["customer_lng"],
                upd["customer_gstin"],
                upd["customer_state_code"],
                pay_st,
                pay_mode,
                paid_amt,
                upd["payment_ref"],
                b_type,
                a_id,
                norm_start,
                sched_dur,
                now,
                res_at,
                cid,
            ),
        )

        hist_note = (req.history_note or "").strip()
        if not hist_note:
            if new_status != old_status:
                hist_note = f"Moved from {old_status} to {new_status}"
            elif new_prio != cur["priority"]:
                hist_note = f"Priority changed {cur['priority']} -> {new_prio}"
            elif upd["completion_remarks"] != (cur["completion_remarks"] if "completion_remarks" in cur.keys() else ""):
                hist_note = upd["completion_remarks"]
            elif upd["resolution_notes"] != cur["resolution_notes"]:
                hist_note = upd["resolution_notes"]
            else:
                hist_note = "Updated complaint details"
        conn.execute(
            """
            INSERT INTO field_complaint_history
            (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"HIS-{uuid.uuid4().hex[:8].upper()}",
                ws,
                cid,
                old_status,
                new_status,
                actor,
                hist_note,
                now,
            ),
        )
        evt = _emit_field_sync_event(
            conn, ws, "complaint.updated", "complaint", cid,
            rep_code=rep_code, actor_name=actor,
            payload={"ticket_no": cur["ticket_no"], "status": new_status, "version": cur_ver + 1},
            created_at=now,
        )
        conn.commit()
        row = conn.execute("SELECT * FROM field_complaints WHERE complaint_id = ?", (cid,)).fetchone()
        counts = _compute_complaint_counts(conn, ws)
    _broadcast_field_sync_event(ws, evt)
    return {"updated": True, "complaint": dict(row), "complaint_counts": counts, "schedule_conflicts": schedule_conflicts, "sync_seq": evt["seq"]}


@router.delete("/complaints/{complaint_id}")
async def delete_or_archive_complaint(
    complaint_id: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    hard_delete: bool = Query(False),
    actor_name: str = Query("Desk Operator", max_length=80),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "archive or delete complaints")
    if hard_delete:
        _require_admin(auth, "permanently delete complaints")
    actor = _safe_actor(actor_name, auth)
    cid = complaint_id.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Complaint not found")
        if hard_delete:
            conn.execute("DELETE FROM field_complaint_items WHERE complaint_id = ? AND workspace_id = ?", (cid, ws))
            conn.execute("DELETE FROM field_complaint_attachments WHERE complaint_id = ? AND workspace_id = ?", (cid, ws))
            conn.execute("DELETE FROM field_notification_logs WHERE complaint_id = ? AND workspace_id = ?", (cid, ws))
            conn.execute("DELETE FROM field_complaint_history WHERE complaint_id = ? AND workspace_id = ?", (cid, ws))
            conn.execute("DELETE FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?", (cid, ws))
        else:
            conn.execute(
                "UPDATE field_complaints SET archived_at = ?, updated_at = ? WHERE complaint_id = ?",
                (now, now, cid),
            )
            conn.execute(
                """
                INSERT INTO field_complaint_history
                (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'Complaint archived', ?)
                """,
                (f"HIS-{uuid.uuid4().hex[:8].upper()}", ws, cid, cur["status"], cur["status"], actor, now),
            )
        evt = _emit_field_sync_event(
            conn, ws, "complaint.deleted", "complaint", cid,
            rep_code=str(cur["assigned_rep_code"] or ""), actor_name=actor,
            payload={"complaint_id": cid, "hard_delete": hard_delete}, created_at=now,
        )
        conn.commit()
        counts = _compute_complaint_counts(conn, ws)
    _broadcast_field_sync_event(ws, evt)
    return {"deleted": True, "hard_delete": hard_delete, "complaint_id": cid, "complaint_counts": counts, "sync_seq": evt["seq"]}


@router.post("/complaints/{complaint_id}/merge")
async def merge_duplicate_complaint(
    complaint_id: str,
    req: FieldComplaintMergeRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "merge complaints")
    actor = _safe_actor(req.actor_name, auth)
    src_id = complaint_id.strip().upper()
    tgt_key = req.target_complaint_id.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        src = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (src_id, ws),
        ).fetchone()
        tgt = conn.execute(
            "SELECT * FROM field_complaints WHERE (complaint_id = ? OR UPPER(ticket_no) = ?) AND workspace_id = ?",
            (tgt_key, tgt_key, ws),
        ).fetchone()
        if not src or not tgt:
            raise HTTPException(status_code=404, detail="Source or target complaint not found")
        if src["complaint_id"] == tgt["complaint_id"]:
            raise HTTPException(status_code=400, detail="Cannot merge a ticket into itself")
        merge_note = req.note.strip() or f"Merged duplicate into {tgt['ticket_no']}"
        conn.execute(
            """
            UPDATE field_complaints
            SET status = 'CANCELED', merged_into_id = ?, resolved_at = ?, updated_at = ?, resolution_notes = ?
            WHERE complaint_id = ?
            """,
            (tgt["complaint_id"], now, now, merge_note, src_id),
        )
        conn.execute(
            """
            INSERT INTO field_complaint_history
            (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
            VALUES (?, ?, ?, ?, 'CANCELED', ?, ?, ?)
            """,
            (f"HIS-{uuid.uuid4().hex[:8].upper()}", ws, src_id, src["status"], actor, merge_note, now),
        )
        conn.execute(
            """
            INSERT INTO field_complaint_history
            (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"HIS-{uuid.uuid4().hex[:8].upper()}",
                ws,
                tgt["complaint_id"],
                tgt["status"],
                tgt["status"],
                actor,
                f"Absorbed duplicate ticket {src['ticket_no']}",
                now,
            ),
        )
        evt = _emit_field_sync_event(
            conn, ws, "complaint.merged", "complaint", tgt["complaint_id"],
            rep_code=str(tgt["assigned_rep_code"] or ""), actor_name=actor,
            payload={"source_complaint_id": src_id, "target_complaint_id": tgt["complaint_id"]}, created_at=now,
        )
        conn.commit()
        counts = _compute_complaint_counts(conn, ws)
    _broadcast_field_sync_event(ws, evt)
    return {
        "merged": True,
        "source_complaint_id": src_id,
        "target_complaint_id": tgt["complaint_id"],
        "target_ticket_no": tgt["ticket_no"],
        "complaint_counts": counts,
        "sync_seq": evt["seq"],
    }


@router.put("/complaints/{complaint_id}/items")
async def replace_complaint_items(
    complaint_id: str,
    req: FieldComplaintItemsReplaceRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
    if_match: str = Header("", alias="If-Match"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    actor = _safe_actor(req.actor_name, auth)
    cid = complaint_id.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    exp_ver = _parse_expected_version(req.expected_version, if_match)
    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Complaint not found")
        _assert_ticket_access(auth, cur)
        cur_ver = int(cur["version"] or 1)
        if exp_ver is not None and exp_ver != cur_ver:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "VERSION_CONFLICT",
                    "message": f"{cur['ticket_no']} was updated by another user (v{cur_ver}). Refresh before editing parts.",
                    "server_version": cur_ver,
                },
            )
        conn.execute("DELETE FROM field_complaint_items WHERE complaint_id = ? AND workspace_id = ?", (cid, ws))
        total = _insert_complaint_items(conn, ws, cid, req.items, now)
        if req.sync_quotation:
            conn.execute(
                "UPDATE field_complaints SET quotation_amount_inr = ?, version = COALESCE(version, 1) + 1, updated_at = ? WHERE complaint_id = ?",
                (str(total), now, cid),
            )
        else:
            conn.execute(
                "UPDATE field_complaints SET version = COALESCE(version, 1) + 1, updated_at = ? WHERE complaint_id = ?",
                (now, cid),
            )
        conn.execute(
            """
            INSERT INTO field_complaint_history
            (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"HIS-{uuid.uuid4().hex[:8].upper()}",
                ws,
                cid,
                cur["status"],
                cur["status"],
                actor,
                f"Updated {len(req.items)} itemized part/service line(s) totaling INR {total}",
                now,
            ),
        )
        evt = _emit_field_sync_event(
            conn, ws, "complaint.items_updated", "complaint", cid,
            rep_code=str(cur["assigned_rep_code"] or ""), actor_name=actor,
            payload={"ticket_no": cur["ticket_no"], "total_inr": str(total)}, created_at=now,
        )
        conn.commit()
        items = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM field_complaint_items WHERE complaint_id = ? ORDER BY created_at ASC",
                (cid,),
            ).fetchall()
        ]
        comp = dict(conn.execute("SELECT * FROM field_complaints WHERE complaint_id = ?", (cid,)).fetchone())
    _broadcast_field_sync_event(ws, evt)
    return {"updated": True, "total_inr": str(total), "items": items, "complaint": comp, "sync_seq": evt["seq"]}


@router.delete("/complaints/{complaint_id}/items/{item_id}")
async def delete_complaint_item(
    complaint_id: str,
    item_id: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key, write=True)
    cid = complaint_id.strip().upper()
    iid = item_id.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Complaint not found")
        _assert_ticket_access(auth, cur)
        exists = conn.execute(
            "SELECT 1 FROM field_complaint_items WHERE item_id = ? AND complaint_id = ? AND workspace_id = ?",
            (iid, cid, ws),
        ).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="Line item not found")
        conn.execute("DELETE FROM field_complaint_items WHERE item_id = ?", (iid,))
        rem = conn.execute(
            "SELECT line_total_inr FROM field_complaint_items WHERE complaint_id = ?",
            (cid,),
        ).fetchall()
        new_total = sum((_dec2(r["line_total_inr"]) for r in rem), Decimal("0.00")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        conn.execute(
            "UPDATE field_complaints SET quotation_amount_inr = ?, updated_at = ? WHERE complaint_id = ?",
            (str(new_total), now, cid),
        )
        conn.commit()
    return {"deleted": True, "item_id": iid, "total_inr": str(new_total)}


@router.post("/complaints/{complaint_id}/generate-otp")
async def generate_complaint_closure_otp(
    complaint_id: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key, write=True)
    is_tech = _is_tech_role(auth.get("role"))
    cid = complaint_id.strip().upper()
    otp = f"{secrets.randbelow(9000) + 1000}"
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Complaint not found")
        _assert_ticket_access(auth, cur)
        conn.execute(
            "UPDATE field_complaints SET closure_otp = ?, updated_at = ? WHERE complaint_id = ?",
            (otp, now, cid),
        )
        conn.commit()
    return {
        "generated": True,
        "complaint_id": cid,
        "otp_active": True,
        "sent_to_customer": True,
        # Mask 4-digit OTP from Technician/Engineer role so customer must verify sign-off
        "closure_otp": "" if is_tech else otp,
    }


@router.post("/complaints/{complaint_id}/attachments")
async def upload_complaint_attachment(
    complaint_id: str,
    req: FieldComplaintAttachmentRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Attach a Before/After/Serial-Plate photo evidence image (base64 data URL) to a ticket."""
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    actor = _safe_actor(req.actor_name, auth)
    cid = complaint_id.strip().upper()
    tag = req.tag.strip().upper()
    if tag not in VALID_ATTACHMENT_TAGS:
        raise HTTPException(status_code=400, detail=f"tag must be one of {VALID_ATTACHMENT_TAGS}")
    safe_data_url = _validate_image_data_url(req.data_url, "photo attachment")
    if not safe_data_url:
        raise HTTPException(status_code=400, detail="Photo data URL cannot be empty")
    now = datetime.now(timezone.utc).isoformat()
    att_id = f"ATT-{uuid.uuid4().hex[:8].upper()}"
    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Complaint not found")
        _assert_ticket_access(auth, cur)
        conn.execute(
            """
            INSERT INTO field_complaint_attachments
            (attachment_id, workspace_id, complaint_id, tag, filename, data_url, uploaded_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (att_id, ws, cid, tag, req.filename.strip() or "photo.jpg", safe_data_url, actor, now),
        )
        conn.execute(
            """
            INSERT INTO field_complaint_history
            (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"HIS-{uuid.uuid4().hex[:8].upper()}",
                ws,
                cid,
                cur["status"],
                cur["status"],
                actor,
                f"Uploaded {tag} photo ({req.filename.strip() or 'image'})",
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM field_complaint_attachments WHERE attachment_id = ?", (att_id,)).fetchone()
    return {"uploaded": True, "attachment": dict(row)}


@router.delete("/complaints/{complaint_id}/attachments/{attachment_id}")
async def delete_complaint_attachment(
    complaint_id: str,
    attachment_id: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key, write=True)
    cid = complaint_id.strip().upper()
    att_id = attachment_id.strip().upper()
    with _connect() as conn:
        trow = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not trow:
            raise HTTPException(status_code=404, detail="Complaint not found")
        if _is_tech_role(auth.get("role")):
            _assert_ticket_access(auth, trow)
            if str(trow["status"] or "") == "RESOLVED":
                raise HTTPException(status_code=403, detail="Cannot delete photo after ticket is RESOLVED")
        cur = conn.execute(
            "SELECT 1 FROM field_complaint_attachments WHERE attachment_id = ? AND complaint_id = ? AND workspace_id = ?",
            (att_id, cid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Attachment not found")
        conn.execute("DELETE FROM field_complaint_attachments WHERE attachment_id = ?", (att_id,))
        conn.commit()
    return {"deleted": True, "attachment_id": att_id}


@router.post("/complaints/{complaint_id}/rotate-tracking-token")
async def rotate_complaint_tracking_token(
    complaint_id: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Revoke previously shared customer tracking URL and issue a fresh token."""
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "revoke or rotate customer tracking links")
    cid = complaint_id.strip().upper()
    new_tok = f"trk_{secrets.token_urlsafe(10)}"
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT 1 FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Complaint not found")
        conn.execute(
            "UPDATE field_complaints SET tracking_token = ?, updated_at = ? WHERE complaint_id = ?",
            (new_tok, now, cid),
        )
        conn.commit()
    return {"rotated": True, "complaint_id": cid, "tracking_token": new_tok}


@router.post("/complaints/{complaint_id}/deduct-stock")
async def deduct_complaint_parts_stock(
    complaint_id: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Deduct SKU-linked spare parts on this ticket from PeopleOS Godown inventory."""
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key, write=True)
    cid = complaint_id.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Complaint not found")
        _assert_ticket_access(auth, cur)
        if int(cur["stock_deducted"] or 0) == 1:
            raise HTTPException(status_code=409, detail="Godown stock was already deducted for this ticket")
        items_rows = conn.execute(
            "SELECT * FROM field_complaint_items WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchall()
        stock_res = _deduct_items_from_hrms_stock(ws, cur["ticket_no"], items_rows)
        conn.execute(
            "UPDATE field_complaints SET stock_deducted = 1, updated_at = ? WHERE complaint_id = ?",
            (now, cid),
        )
        conn.execute(
            """
            INSERT INTO field_complaint_history
            (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"HIS-{uuid.uuid4().hex[:8].upper()}",
                ws,
                cid,
                cur["status"],
                cur["status"],
                auth.get("actor_name") or "Operator",
                f"Godown outward sync: {len(stock_res['deducted'])} SKU deducted, {len(stock_res['skipped'])} skipped",
                now,
            ),
        )
        conn.commit()
    return {"processed": True, **stock_res}


@router.post("/complaints/{complaint_id}/visit-event")
async def record_complaint_visit_event(
    complaint_id: str,
    req: FieldComplaintVisitEventRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
    x_idempotency_key: str = Header("", alias="X-Idempotency-Key"),
    if_match: str = Header("", alias="If-Match"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    actor = _safe_actor(req.actor_name, auth)
    cid = complaint_id.strip().upper()
    action = req.event_action.strip().upper()
    if action not in VALID_VISIT_ACTIONS:
        raise HTTPException(status_code=400, detail=f"event_action must be one of {VALID_VISIT_ACTIONS}")
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    exp_ver = _parse_expected_version(req.expected_version, if_match)

    with _connect() as conn:
        if x_idempotency_key:
            cached = _check_idempotency(conn, x_idempotency_key, ws, f"visit_event:{cid}:{action}")
            if cached:
                return cached
        cur = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Complaint not found")
        _assert_ticket_access(auth, cur)
        cur_ver = int(cur["version"] or 1)
        if exp_ver is not None and exp_ver != cur_ver:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "VERSION_CONFLICT",
                    "message": f"{cur['ticket_no']} changed while you were offline (v{cur_ver}). Sync latest details before submitting.",
                    "server_version": cur_ver,
                },
            )

        caller_rep = str(auth.get("rep_code") or "").strip().upper()
        rc = caller_rep if (_is_tech_role(auth.get("role")) and caller_rep) else (req.rep_code or cur["assigned_rep_code"] or "").strip().upper()
        ping_id = ""
        ping_obj: Optional[Dict[str, Any]] = None
        geofence_km: Optional[float] = None
        geofence_status = "UNAVAILABLE"
        if req.lat is not None and req.lng is not None and rc:
            rep = conn.execute(
                "SELECT * FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
                (ws, rc),
            ).fetchone()
            if rep:
                lbl = req.location_label.strip() or f"{cur['ticket_no']} ({cur['customer_name']})"
                ping_id, _, ping_obj = _record_gps_ping_tx(
                    conn, ws, rep, "CLIENT_VISIT" if action in ("CHECK_IN", "COMPLETE") else "GPS_PING",
                    req.lat, req.lng, req.accuracy_m, lbl, req.notes or f"{action} {cur['ticket_no']}", now,
                )
            if cur["customer_lat"] is not None and cur["customer_lng"] is not None:
                geofence_km = _haversine_km(float(cur["customer_lat"]), float(cur["customer_lng"]), req.lat, req.lng)
                geofence_status = "ON_SITE_VERIFIED" if geofence_km <= 0.35 else f"OUTSIDE_GEOFENCE ({geofence_km:.2f} km)"

        old_status = str(cur["status"] or "")
        sla_cfg = _get_ws_sla_params(conn, ws)
        stock_res = None
        if action == "EN_ROUTE":
            next_status = "VISIT" if old_status in ("PENDING", "QUOTATION_GIVEN") else old_status
            sla_due, sla_paused_at, paused_min = _apply_sla_transition(cur, old_status, next_status, now_dt, sla_cfg)
            conn.execute(
                "UPDATE field_complaints SET status = ?, en_route_at = ?, sla_due_at = ?, sla_paused_at = ?, sla_paused_minutes = ?, version = COALESCE(version, 1) + 1, updated_at = ? WHERE complaint_id = ?",
                (next_status, now, sla_due, sla_paused_at, paused_min, now, cid),
            )
            if rc:
                conn.execute(
                    "UPDATE field_team_members SET presence_state = 'EN_ROUTE', last_seen_at = ?, current_complaint_id = ?, current_ticket_no = ?, current_customer_name = ? WHERE workspace_id = ? AND user_code = ?",
                    (now, cid, cur["ticket_no"], cur["customer_name"], ws, rc),
                )
                conn.execute(
                    "UPDATE field_reps SET presence_state = 'EN_ROUTE', last_seen_at = ?, current_complaint_id = ?, current_ticket_no = ?, current_customer_name = ? WHERE workspace_id = ? AND rep_code = ?",
                    (now, cid, cur["ticket_no"], cur["customer_name"], ws, rc),
                )
            hist_note = f"Engineer {rc or actor} started travel (En Route)" + (f" [GPS {ping_obj['verification_status']}]" if ping_obj else "")
        elif action == "CHECK_IN":
            next_status = "VISIT" if old_status in ("PENDING", "QUOTATION_GIVEN") else old_status
            sla_due, sla_paused_at, paused_min = _apply_sla_transition(cur, old_status, next_status, now_dt, sla_cfg)
            conn.execute(
                """
                UPDATE field_complaints
                SET status = ?, checkin_at = ?, checkin_ping_id = ?, sla_due_at = ?, sla_paused_at = ?, sla_paused_minutes = ?, version = COALESCE(version, 1) + 1, updated_at = ?
                WHERE complaint_id = ?
                """,
                (next_status, now, ping_id or cur["checkin_ping_id"], sla_due, sla_paused_at, paused_min, now, cid),
            )
            if rc:
                conn.execute(
                    "UPDATE field_team_members SET presence_state = 'ON_JOB', last_seen_at = ?, current_complaint_id = ?, current_ticket_no = ?, current_customer_name = ? WHERE workspace_id = ? AND user_code = ?",
                    (now, cid, cur["ticket_no"], cur["customer_name"], ws, rc),
                )
                conn.execute(
                    "UPDATE field_reps SET presence_state = 'ON_JOB', last_seen_at = ?, current_complaint_id = ?, current_ticket_no = ?, current_customer_name = ? WHERE workspace_id = ? AND rep_code = ?",
                    (now, cid, cur["ticket_no"], cur["customer_name"], ws, rc),
                )
            geo_txt = f" · {geofence_status}" if geofence_km is not None else ""
            hist_note = f"Technician checked in on-site ({rc or actor})" + (f" [GPS {ping_obj['verification_status']}{geo_txt}]" if ping_obj else " [No GPS fix]")
        elif action == "CHECK_OUT":
            next_status = "IN_SERVICE" if old_status == "VISIT" else old_status
            sla_due, sla_paused_at, paused_min = _apply_sla_transition(cur, old_status, next_status, now_dt, sla_cfg)
            chk_json = req.checklist_json if req.checklist_json is not None else (cur["checklist_json"] if "checklist_json" in cur.keys() else "[]")
            res_notes = req.resolution_notes.strip() if req.resolution_notes is not None else cur["resolution_notes"]
            conn.execute(
                """
                UPDATE field_complaints
                SET status = ?, checkout_at = ?, checkout_ping_id = ?, checklist_json = ?, resolution_notes = ?,
                    sla_due_at = ?, sla_paused_at = ?, sla_paused_minutes = ?, version = COALESCE(version, 1) + 1, updated_at = ?
                WHERE complaint_id = ?
                """,
                (next_status, now, ping_id or cur["checkout_ping_id"], chk_json, res_notes, sla_due, sla_paused_at, paused_min, now, cid),
            )
            if rc:
                conn.execute(
                    "UPDATE field_team_members SET presence_state = 'ON_DUTY', last_seen_at = ? WHERE workspace_id = ? AND user_code = ?",
                    (now, ws, rc),
                )
                conn.execute(
                    "UPDATE field_reps SET presence_state = 'ON_DUTY', last_seen_at = ? WHERE workspace_id = ? AND rep_code = ?",
                    (now, ws, rc),
                )
            hist_note = f"Engineer checked out from site ({rc or actor})" + (f" · {res_notes}" if res_notes else "")
        else:
            expected_otp = str(cur["closure_otp"] or "").strip()
            otp_lock_key = f"otp_verify:{ws}:{cid}"
            if expected_otp:
                _assert_not_login_locked(conn, otp_lock_key, now_dt)
                if req.closure_otp.strip() != expected_otp:
                    _record_login_failure(conn, otp_lock_key, now_dt)
                    raise HTTPException(status_code=400, detail="Invalid 4-digit customer closure OTP")
                _clear_login_failures(conn, otp_lock_key)
            next_status = "RESOLVED"
            rc_cause = _validate_root_cause_ws(conn, ws, req.root_cause if req.root_cause is not None else (cur["root_cause"] or ""))
            sig = _validate_image_data_url(req.signature_data, "signature") if req.signature_data is not None else cur["signature_data"]
            s_name = req.signed_by_name.strip() if req.signed_by_name is not None else (cur["signed_by_name"] if "signed_by_name" in cur.keys() else "")
            chk_json = req.checklist_json if req.checklist_json is not None else (cur["checklist_json"] if "checklist_json" in cur.keys() else "[]")
            res_notes = req.resolution_notes.strip() if req.resolution_notes is not None else cur["resolution_notes"]
            comp_rem = req.completion_remarks.strip() if req.completion_remarks is not None else (cur["completion_remarks"] if "completion_remarks" in cur.keys() else "")
            cust_notes = req.customer_closure_notes.strip() if req.customer_closure_notes is not None else (cur["customer_closure_notes"] if "customer_closure_notes" in cur.keys() else "")
            eff_remarks = comp_rem or res_notes
            if req.enforce_signoff:
                if not sig:
                    raise HTTPException(status_code=400, detail="Customer signature on screen is required before completion.")
                if len(s_name) < 2:
                    raise HTTPException(status_code=400, detail="Signed By (customer/receiver name) is required for Challan/Bill sign-off.")
                if len(eff_remarks) < 3:
                    raise HTTPException(status_code=400, detail="Completion Remarks / Work Done note is required.")
            pay_st = str(cur["payment_status"] or "UNPAID")
            if req.payment_status is not None:
                cand_ps = req.payment_status.strip().upper()
                if cand_ps not in VALID_PAYMENT_STATUSES:
                    raise HTTPException(status_code=400, detail=f"payment_status must be one of {VALID_PAYMENT_STATUSES}")
                pay_st = cand_ps
            pay_mode = str(cur["payment_mode"] or "")
            if req.payment_mode is not None:
                pay_mode = _validate_payment_mode_ws(conn, ws, req.payment_mode)
            paid_amt = str(_dec2(req.paid_amount_inr)) if req.paid_amount_inr is not None else (cur["paid_amount_inr"] or "0.00")
            pay_ref = req.payment_ref.strip() if req.payment_ref is not None else (cur["payment_ref"] or "")
            stock_ded = int(cur["stock_deducted"] or 0)
            if req.deduct_stock and stock_ded == 0:
                items_rows = conn.execute(
                    "SELECT * FROM field_complaint_items WHERE complaint_id = ? AND workspace_id = ?",
                    (cid, ws),
                ).fetchall()
                stock_res = _deduct_items_from_hrms_stock(ws, cur["ticket_no"], items_rows)
                stock_ded = 1
            sla_due, sla_paused_at, paused_min = _apply_sla_transition(cur, old_status, next_status, now_dt, sla_cfg)
            conn.execute(
                """
                UPDATE field_complaints
                SET status = 'RESOLVED', checkout_at = ?, checkout_ping_id = ?, resolved_at = ?,
                    sla_due_at = ?, sla_paused_at = ?, sla_paused_minutes = ?,
                    root_cause = ?, signature_data = ?, signed_by_name = ?, checklist_json = ?,
                    resolution_notes = ?, completion_remarks = ?, customer_closure_notes = ?,
                    payment_status = ?, payment_mode = ?, paid_amount_inr = ?,
                    payment_ref = ?, stock_deducted = ?, version = COALESCE(version, 1) + 1, updated_at = ?
                WHERE complaint_id = ?
                """,
                (now, ping_id or cur["checkout_ping_id"], now, sla_due, sla_paused_at, paused_min, rc_cause, sig, s_name, chk_json, res_notes, comp_rem, cust_notes, pay_st, pay_mode, paid_amt, pay_ref, stock_ded, now, cid),
            )
            if rc:
                conn.execute(
                    "UPDATE field_team_members SET presence_state = 'ON_DUTY', last_seen_at = ?, current_complaint_id = '', current_ticket_no = '', current_customer_name = ? WHERE workspace_id = ? AND user_code = ?",
                    (now, "", ws, rc),
                )
                conn.execute(
                    "UPDATE field_reps SET presence_state = 'ON_DUTY', last_seen_at = ?, current_complaint_id = '', current_ticket_no = '', current_customer_name = ? WHERE workspace_id = ? AND rep_code = ?",
                    (now, "", ws, rc),
                )
            hist_note = f"Visit completed & closed by {rc or actor}" + (f" [Paid ₹{paid_amt} {pay_mode}]" if Decimal(paid_amt) > Decimal("0") else "")

        conn.execute(
            """
            INSERT INTO field_complaint_history
            (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (f"HIS-{uuid.uuid4().hex[:8].upper()}", ws, cid, old_status, next_status, actor, hist_note, now),
        )
        evt = _emit_field_sync_event(
            conn, ws, f"complaint.visit_{action.lower()}", "complaint", cid,
            rep_code=rc or str(cur["assigned_rep_code"] or ""), actor_name=actor,
            payload={"ticket_no": cur["ticket_no"], "action": action, "status": next_status}, created_at=now,
        )
        conn.commit()
        comp = dict(conn.execute("SELECT * FROM field_complaints WHERE complaint_id = ?", (cid,)).fetchone())
        if _is_tech_role(auth.get("role")):
            comp["closure_otp"] = ""
        counts = _compute_complaint_counts(conn, ws)
        out = {
            "recorded": True,
            "action": action,
            "gps_captured": bool(ping_obj),
            "geofence_km": geofence_km,
            "geofence_status": geofence_status,
            "ping": ping_obj,
            "complaint": comp,
            "complaint_counts": counts,
            "sync_seq": evt["seq"],
        }
        if action == "COMPLETE" and stock_res is not None:
            out["stock_sync"] = stock_res
        if x_idempotency_key:
            _save_idempotency(conn, x_idempotency_key, ws, f"visit_event:{cid}:{action}", out, now)
            conn.commit()
    _broadcast_field_sync_event(ws, evt)
    return out


@router.post("/complaints/{complaint_id}/push-to-books")
async def push_complaint_to_books_invoice(
    complaint_id: str,
    req: FieldPushToBooksRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Generate an itemized Sales GST voucher inside Algorise BooksOS from a service complaint."""
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "post BooksOS accounting GST invoices")
    actor = _safe_actor(req.actor_name, auth)
    cid = complaint_id.strip().upper()
    now = datetime.now(timezone.utc).isoformat()

    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Complaint not found")
        if cur["books_voucher_id"]:
            raise HTTPException(
                status_code=409,
                detail=f"Invoice {cur['books_voucher_no'] or cur['books_voucher_id']} already posted to BooksOS",
            )
        lock_cur = conn.execute(
            "UPDATE field_complaints SET books_voucher_id = 'PENDING_LOCK', updated_at = ? WHERE complaint_id = ? AND workspace_id = ? AND COALESCE(books_voucher_id, '') = ''",
            (now, cid, ws),
        )
        if lock_cur.rowcount != 1:
            raise HTTPException(status_code=409, detail="BooksOS invoice push already in progress or posted")
        conn.commit()
        line_rows = conn.execute(
            "SELECT * FROM field_complaint_items WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchall()
        ws_row = conn.execute(
            "SELECT company_name FROM field_workspaces WHERE workspace_id = ?",
            (ws,),
        ).fetchone()

    invoice_items: List[Dict[str, Any]] = []
    for r in line_rows:
        rate_val = float(r["unit_rate_inr"] or 0)
        qty_val = float(r["qty"] or 1)
        if rate_val > 0 and qty_val > 0:
            invoice_items.append(
                {
                    "item_name": r["item_name"],
                    "qty": qty_val,
                    "rate": rate_val,
                    "gst_rate": float(r["gst_pct"] or req.gst_rate),
                }
            )
    if not invoice_items:
        q_amt = float(cur["quotation_amount_inr"] or 0)
        if q_amt <= 0:
            raise HTTPException(
                status_code=400,
                detail="Add positive line items or quotation amount before posting a BooksOS GST invoice",
            )
        # Treat single-line quotation amount as GST-inclusive so invoice gross matches quotation
        base_rate = round(q_amt / (1.0 + (req.gst_rate / 100.0)), 4) if req.gst_rate > 0 else q_amt
        invoice_items.append(
            {
                "item_name": f"Service & Repair: {cur['product_name']} ({cur['ticket_no']})",
                "qty": 1,
                "rate": base_rate,
                "gst_rate": req.gst_rate,
            }
        )

    from engine.accounting import accounting_store
    from engine.accounting_commercial import AccountingError, post_itemized_voucher

    target_books_cid = req.books_company_id.strip() or ("demo_company" if ws.startswith("demo_") else ws)
    comp_name = (ws_row["company_name"] if ws_row else ws) or ws
    accounting_store.ensure_company(target_books_cid, name=comp_name)
    v_no = f"CRM-{cur['ticket_no']}"

    eff_gstin = req.party_gstin.strip().upper() or str(cur["customer_gstin"] or "").strip().upper()
    eff_state = req.party_state_code.strip() or str(cur["customer_state_code"] or "").strip() or None
    try:
        res = post_itemized_voucher(
            store=accounting_store,
            company_id=target_books_cid,
            voucher_type="SALES",
            party_name=cur["customer_name"],
            items=invoice_items,
            voucher_no=v_no,
            party_gstin=eff_gstin,
            party_state_code=eff_state,
            narration=f"FieldCRM Service Invoice for {cur['ticket_no']} ({cur['product_name']})",
            actor=actor,
        )
    except AccountingError as exc:
        with _connect() as conn:
            conn.execute(
                "UPDATE field_complaints SET books_voucher_id = '' WHERE complaint_id = ? AND books_voucher_id = 'PENDING_LOCK'",
                (cid,),
            )
            conn.commit()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception:
        with _connect() as conn:
            conn.execute(
                "UPDATE field_complaints SET books_voucher_id = '' WHERE complaint_id = ? AND books_voucher_id = 'PENDING_LOCK'",
                (cid,),
            )
            conn.commit()
        raise

    v_obj = res.get("voucher") or res
    v_id = str(v_obj.get("voucher_id") or "")
    v_num = str(v_obj.get("voucher_no") or v_no)

    receipt_id = ""
    receipt_no = ""
    paid_val = _dec2(cur["paid_amount_inr"] or "0.00")
    pay_st = str(cur["payment_status"] or "UNPAID").upper()
    if pay_st in ("PAID", "PARTIAL") and paid_val > Decimal("0.00"):
        dep_ledger = "Cash" if str(cur["payment_mode"] or "").upper() == "CASH" else "HDFC Bank Current A/c"
        try:
            rcp_res = accounting_store.post_voucher(
                company_id=target_books_cid,
                voucher_type="RECEIPT",
                voucher_date=None,
                entries=[
                    {"ledger_name": dep_ledger, "dr_cr": "DR", "amount": str(paid_val)},
                    {"ledger_name": cur["customer_name"].strip(), "dr_cr": "CR", "amount": str(paid_val), "bill_ref": v_num, "bill_type": "Agst Ref"},
                ],
                voucher_no=f"RCP-{cur['ticket_no']}",
                narration=f"FieldCRM Collection ({cur['payment_mode'] or 'UPI'}) Ref {cur['payment_ref'] or cur['ticket_no']}",
                actor=actor,
            )
            receipt_id = str(rcp_res.get("voucher_id") or "")
            receipt_no = str(rcp_res.get("voucher_no") or f"RCP-{cur['ticket_no']}")
        except AccountingError as exc:
            logger.warning("field_books_receipt_skipped", error=str(exc), ticket_no=cur["ticket_no"])

    hist_msg = f"Posted BooksOS GST Sales Invoice {v_num}" + (f" + Payment Receipt {receipt_no}" if receipt_no else "")
    with _connect() as conn:
        conn.execute(
            "UPDATE field_complaints SET books_voucher_id = ?, books_voucher_no = ?, books_receipt_id = ?, books_receipt_no = ?, version = COALESCE(version, 1) + 1, updated_at = ? WHERE complaint_id = ?",
            (v_id, v_num, receipt_id, receipt_no, now, cid),
        )
        conn.execute(
            """
            INSERT INTO field_complaint_history
            (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"HIS-{uuid.uuid4().hex[:8].upper()}",
                ws,
                cid,
                cur["status"],
                cur["status"],
                actor,
                hist_msg,
                now,
            ),
        )
        evt = _emit_field_sync_event(
            conn, ws, "complaint.invoice_pushed", "complaint", cid,
            rep_code=str(cur["assigned_rep_code"] or ""), actor_name=actor,
            payload={"ticket_no": cur["ticket_no"], "voucher_no": v_num}, created_at=now,
        )
        conn.commit()
    _broadcast_field_sync_event(ws, evt)
    return {
        "pushed": True,
        "books_company_id": target_books_cid,
        "voucher_id": v_id,
        "voucher_no": v_num,
        "receipt_id": receipt_id,
        "receipt_no": receipt_no,
        "gross_total": str(res.get("gross_total") or v_obj.get("total_amount") or ""),
    }


@router.get("/notifications")
async def list_notification_logs(
    workspace_id: str = Query("demo_field_team", max_length=64),
    complaint_id: str = Query("", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key)
    cid = complaint_id.strip().upper()
    with _connect() as conn:
        if cid:
            cur = conn.execute("SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?", (cid, ws)).fetchone()
            if cur:
                _assert_ticket_access(auth, cur)
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM field_notification_logs WHERE workspace_id = ? AND complaint_id = ? ORDER BY created_at DESC LIMIT 50",
                    (ws, cid),
                ).fetchall()
            ]
        else:
            _require_non_tech(auth, "list workspace notification logs")
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM field_notification_logs WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 100",
                    (ws,),
                ).fetchall()
            ]
    return {"workspace_id": ws, "notifications": rows}


@router.post("/complaints/{complaint_id}/notify")
async def send_or_log_complaint_notification(
    complaint_id: str,
    req: FieldNotificationSendRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Build templated customer/engineer alert message, log audit entry, and optionally ping Telegram."""
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    is_tech = _is_tech_role(auth.get("role"))
    actor = _safe_actor(req.actor_name, auth)
    cid = complaint_id.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    tkey = req.template_key.strip().upper()

    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Complaint not found")
        _assert_ticket_access(auth, cur)
        paid_dec = _dec2(cur["paid_amount_inr"])
        if tkey == "PAYMENT_RECEIPT" and paid_dec <= Decimal("0.00"):
            raise HTTPException(status_code=400, detail="Record positive collected payment before sending a Payment Receipt")
        ws_row = conn.execute(
            "SELECT company_name, company_phone, company_upi_vpa, notify_telegram FROM field_workspaces WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
        comp_name = (ws_row["company_name"] if ws_row else "Algorise FieldCRM") or "Algorise FieldCRM"
        raw_base = (req.public_base_url or "https://algorise-ai.com/crm.html").strip().rstrip("/")
        parsed_base = urlsplit(raw_base)
        allowed_hosts = {"algorise-ai.com", "www.algorise-ai.com", "localhost", "127.0.0.1", "app.localtest.me"}
        if parsed_base.scheme and (parsed_base.hostname or "").lower() not in allowed_hosts:
            safe_base = "https://algorise-ai.com/crm.html"
        elif not raw_base.startswith(("http://", "https://", "/")):
            safe_base = "https://algorise-ai.com/crm.html"
        else:
            safe_base = raw_base
        track_url = f"{safe_base}?track={cur['tracking_token']}"
        rep_txt = cur["assigned_rep_name"] or "Assigned Service Engineer"
        amt_txt = cur["quotation_amount_inr"] or "0.00"
        otp_txt = "(Verify on live track link)" if is_tech else (cur["closure_otp"] or "(Pending OTP)")
        phone = req.recipient_phone.strip() or str(cur["customer_phone"] or "")

        templates = {
            "TICKET_LOGGED": f"[{comp_name}] Ticket {cur['ticket_no']} logged for {cur['product_name']}. Status: {cur['status']}. Track live updates: {track_url}",
            "TECH_ASSIGNED": f"[{comp_name}] {rep_txt} assigned to {cur['ticket_no']} ({cur['scheduled_at'] or 'Soon'}). Live track: {track_url}",
            "QUOTE_READY": f"[{comp_name}] Estimate ₹{amt_txt} ready for {cur['ticket_no']} ({cur['product_name']}). Review & approve online: {track_url}",
            "CLOSURE_OTP": (
                f"[{comp_name}] Your service for {cur['ticket_no']} is ready for sign-off. Open {track_url} and enter your last 4 mobile digits to view your Closure OTP."
                if is_tech
                else f"[{comp_name}] Service completion OTP for {cur['ticket_no']} is {otp_txt}. Share ONLY after testing the repair."
            ),
            "PAYMENT_RECEIPT": f"[{comp_name}] Payment ₹{paid_dec} received ({cur['payment_mode'] or 'UPI'}) for {cur['ticket_no']}. Thank you!",
            "CUSTOM": req.custom_note.strip() or f"[{comp_name}] Update on {cur['ticket_no']}: {cur['status']} — {track_url}",
        }
        msg = templates.get(tkey, templates["CUSTOM"])
        if req.custom_note.strip() and tkey != "CUSTOM":
            msg = f"{msg} Note: {req.custom_note.strip()}"

        delivery_status = "LOGGED"
        if ws_row and int(ws_row["notify_telegram"] or 0) == 1:
            tg_tok = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
            tg_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
            if tg_tok and tg_chat:
                try:
                    import urllib.request
                    import json as _json

                    tg_payload = _json.dumps({"chat_id": tg_chat, "text": msg}).encode("utf-8")
                    tg_req = urllib.request.Request(
                        f"https://api.telegram.org/bot{tg_tok}/sendMessage",
                        data=tg_payload,
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(tg_req, timeout=3.0):
                        delivery_status = "SENT_TELEGRAM"
                except Exception:
                    delivery_status = "TELEGRAM_RETRY"

        nid = f"NTF-{uuid.uuid4().hex[:8].upper()}"
        conn.execute(
            """
            INSERT INTO field_notification_logs
            (notif_id, workspace_id, complaint_id, recipient_phone, channel, template_key, message_text, delivery_status, actor_name, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (nid, ws, cid, phone, req.channel.strip().upper(), tkey, msg, delivery_status, actor, now),
        )
        conn.execute(
            """
            INSERT INTO field_complaint_history
            (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (f"HIS-{uuid.uuid4().hex[:8].upper()}", ws, cid, cur["status"], cur["status"], actor, f"Alert {tkey} ({delivery_status})", now),
        )
        conn.commit()
        n_row = dict(conn.execute("SELECT * FROM field_notification_logs WHERE notif_id = ?", (nid,)).fetchone())
    from urllib.parse import quote as _url_quote

    wa_digits = _normalize_wa_phone(phone)
    return {
        "logged": True,
        "notification": n_row,
        "message_text": msg,
        "whatsapp_ready_url": f"https://wa.me/{wa_digits}?text={_url_quote(msg)}" if wa_digits else "",
    }


@router.get("/complaints/{complaint_id}/history")
async def get_complaint_history(
    complaint_id: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key)
    cid = complaint_id.strip().upper()
    with _connect() as conn:
        trow = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not trow:
            raise HTTPException(status_code=404, detail="Complaint not found")
        _assert_ticket_access(auth, trow)
        events = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM field_complaint_history WHERE complaint_id = ? AND workspace_id = ? ORDER BY created_at DESC",
                (cid, ws),
            ).fetchall()
        ]
    return {"workspace_id": ws, "complaint_id": cid, "history": events}


# ---------------------------------------------------------------------------
# Public Customer Tracking, Quote Approval & CSAT Portal (Token-Scoped)
# ---------------------------------------------------------------------------


@router.get("/public/track/{tracking_token}")
async def get_public_complaint_status(tracking_token: str) -> Dict[str, Any]:
    tok = tracking_token.strip()
    if len(tok) < 8:
        raise HTTPException(status_code=404, detail="Tracking link not found")
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM field_complaints WHERE tracking_token = ? AND COALESCE(archived_at, '') = ''",
            (tok,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Tracking link not found or archived")
        ws_row = conn.execute(
            "SELECT company_name, company_gstin, company_address, company_phone, company_upi_vpa, invoice_terms FROM field_workspaces WHERE workspace_id = ?",
            (row["workspace_id"],),
        ).fetchone()
        items = [
            {
                "item_name": r["item_name"],
                "qty": r["qty"],
                "unit_rate_inr": r["unit_rate_inr"],
                "gst_pct": r["gst_pct"],
                "line_total_inr": r["line_total_inr"],
            }
            for r in conn.execute(
                "SELECT item_name, qty, unit_rate_inr, gst_pct, line_total_inr FROM field_complaint_items WHERE complaint_id = ? ORDER BY created_at ASC",
                (row["complaint_id"],),
            ).fetchall()
        ]
        photos = [
            {
                "tag": r["tag"],
                "filename": r["filename"],
                "data_url": r["data_url"],
                "created_at": r["created_at"],
            }
            for r in conn.execute(
                "SELECT tag, filename, data_url, created_at FROM field_complaint_attachments WHERE complaint_id = ? AND tag IN ('BEFORE', 'AFTER', 'SERIAL_PLATE') ORDER BY created_at DESC LIMIT 8",
                (row["complaint_id"],),
            ).fetchall()
        ]
        timeline = [
            {
                "status": r["to_status"],
                "note": r["note"],
                "created_at": r["created_at"],
            }
            for r in conn.execute(
                "SELECT to_status, note, created_at FROM field_complaint_history WHERE complaint_id = ? ORDER BY created_at DESC LIMIT 12",
                (row["complaint_id"],),
            ).fetchall()
        ]

    ph_norm = _normalize_phone_digits(str(row["customer_phone"] or ""))
    ph_masked = f"******{ph_norm[-4:]}" if len(ph_norm) >= 4 else ""
    assigned_role = str((row["assigned_rep_role"] if "assigned_rep_role" in row.keys() else "") or "").strip()
    if not assigned_role and row["assigned_rep_code"]:
        with _connect() as conn:
            tm_r = conn.execute(
                "SELECT role_title, role FROM field_team_members WHERE workspace_id = ? AND user_code = ?",
                (row["workspace_id"], str(row["assigned_rep_code"]).strip().upper()),
            ).fetchone()
            assigned_role = (tm_r["role_title"] or tm_r["role"]) if tm_r else "Field Service Engineer"
    return {
        "ticket_no": row["ticket_no"],
        "company_name": ws_row["company_name"] if ws_row else "Algorise FieldCRM Service Desk",
        "company_gstin": (ws_row["company_gstin"] or "") if ws_row else "",
        "company_address": (ws_row["company_address"] or "") if ws_row else "",
        "company_phone": (ws_row["company_phone"] or "") if ws_row else "",
        "company_upi_vpa": (ws_row["company_upi_vpa"] or "") if ws_row else "",
        "invoice_terms": (ws_row["invoice_terms"] or "") if ws_row else "",
        "customer_name": row["customer_name"],
        "customer_address": row["customer_address"] or "",
        "customer_phone_masked": ph_masked,
        "requires_phone_verification": bool(len(ph_norm) >= 4),
        "city": row["city"],
        "product_name": row["product_name"],
        "device_category": row["device_category"] if "device_category" in row.keys() else "",
        "service_category": row["service_category"] if "service_category" in row.keys() else "",
        "serial_no": row["serial_no"],
        "billing_type": row["billing_type"] or "PAID_REPAIR",
        "issue_summary": row["issue_summary"],
        "status": row["status"],
        "priority": row["priority"],
        "root_cause": row["root_cause"] or "",
        "assigned_rep_code": row["assigned_rep_code"] or "",
        "assigned_rep_name": row["assigned_rep_name"] or "Service Desk Queue",
        "assigned_rep_role": assigned_role or "Service Desk",
        "scheduled_at": row["scheduled_at"],
        "scheduled_start_at": row["scheduled_start_at"] if "scheduled_start_at" in row.keys() else "",
        "checkin_at": row["checkin_at"] if "checkin_at" in row.keys() else "",
        "checkout_at": row["checkout_at"] if "checkout_at" in row.keys() else "",
        "en_route_at": row["en_route_at"] if "en_route_at" in row.keys() else "",
        "sla_due_at": row["sla_due_at"],
        "otp_active": bool(row["closure_otp"]),
        "quotation_amount_inr": row["quotation_amount_inr"],
        "payment_status": row["payment_status"] or "UNPAID",
        "payment_mode": row["payment_mode"] or "",
        "paid_amount_inr": row["paid_amount_inr"] or "0.00",
        "payment_ref": row["payment_ref"] or "",
        "resolution_notes": row["resolution_notes"] or "",
        "completion_remarks": row["completion_remarks"] if "completion_remarks" in row.keys() else "",
        "customer_closure_notes": row["customer_closure_notes"] if "customer_closure_notes" in row.keys() else "",
        "checklist_json": row["checklist_json"] if "checklist_json" in row.keys() else "[]",
        "signature_data": row["signature_data"] or "",
        "signed_by_name": row["signed_by_name"] if "signed_by_name" in row.keys() else "",
        "books_voucher_no": row["books_voucher_no"] or "",
        "quote_approved_at": row["quote_approved_at"],
        "quote_approved_by": row["quote_approved_by"],
        "csat_score": int(row["csat_score"] or 0),
        "csat_comment": row["csat_comment"] or "",
        "resolved_at": row["resolved_at"],
        "updated_at": row["updated_at"],
        "items": items,
        "proof_photos": photos,
        "timeline": timeline,
    }


def _verify_public_phone_last4(row: sqlite3.Row, phone_last4: str) -> None:
    ph_norm = _normalize_phone_digits(str(row["customer_phone"] or ""))
    if len(ph_norm) < 4:
        return
    supplied = re.sub(r"\D+", "", phone_last4 or "")
    if len(supplied) < 4 or supplied[-4:] != ph_norm[-4:]:
        raise HTTPException(status_code=403, detail="Enter valid last 4 digits of registered customer mobile")


@router.post("/public/track/{tracking_token}/reveal-otp")
async def public_reveal_closure_otp(
    tracking_token: str,
    req: FieldPublicOtpRevealRequest,
    request: Request,
) -> Dict[str, Any]:
    """Allow verified customer on ?track= portal to view their 4-digit Closure OTP."""
    tok = tracking_token.strip()
    client_host = _get_client_ip(request)
    allowed, info = await rate_limiter.check_rate_limit(f"otp_reveal:{tok}:{client_host}", limit=5, window=900)
    if not allowed:
        raise HTTPException(status_code=429, detail=f"Too many OTP verification attempts. Try again in {info.get('retry_after', 60)}s.")
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM field_complaints WHERE tracking_token = ? AND COALESCE(archived_at, '') = ''",
            (tok,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Tracking link not found")
        _verify_public_phone_last4(row, req.phone_last4)
        otp = str(row["closure_otp"] or "").strip()
    return {"verified": True, "otp_active": bool(otp), "closure_otp": otp, "ticket_no": row["ticket_no"]}


@router.post("/public/track/{tracking_token}/approve-quote")
async def public_approve_complaint_quote(
    tracking_token: str,
    req: FieldPublicQuoteApprovalRequest,
) -> Dict[str, Any]:
    tok = tracking_token.strip()
    act = req.action.strip().upper()
    if act not in ("APPROVE", "DECLINE"):
        raise HTTPException(status_code=400, detail="action must be APPROVE or DECLINE")
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM field_complaints WHERE tracking_token = ? AND COALESCE(archived_at, '') = ''",
            (tok,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Tracking link not found")
        _verify_public_phone_last4(row, req.phone_last4)
        signer = req.customer_name.strip() or row["customer_name"]
        old_st = str(row["status"] or "")
        sla_cfg = _get_ws_sla_params(conn, row["workspace_id"])
        if act == "APPROVE":
            new_st = "IN_SERVICE" if old_st in ("QUOTATION_GIVEN", "PENDING") else old_st
            sla_due, sla_paused_at, paused_min = _apply_sla_transition(row, old_st, new_st, now_dt, sla_cfg)
            conn.execute(
                "UPDATE field_complaints SET status = ?, sla_due_at = ?, sla_paused_at = ?, sla_paused_minutes = ?, quote_approved_at = ?, quote_approved_by = ?, updated_at = ? WHERE complaint_id = ?",
                (new_st, sla_due, sla_paused_at, paused_min, now, signer, now, row["complaint_id"]),
            )
            note = f"Customer approved quote INR {row['quotation_amount_inr']} online ({signer})"
        else:
            new_st = "CANCELED" if old_st == "QUOTATION_GIVEN" else old_st
            sla_due, sla_paused_at, paused_min = _apply_sla_transition(row, old_st, new_st, now_dt, sla_cfg)
            conn.execute(
                "UPDATE field_complaints SET status = ?, sla_due_at = ?, sla_paused_at = ?, sla_paused_minutes = ?, quote_approved_by = ?, updated_at = ? WHERE complaint_id = ?",
                (new_st, sla_due, sla_paused_at, paused_min, f"DECLINED:{signer}", now, row["complaint_id"]),
            )
            note = f"Customer declined quote online: {req.note.strip() or 'No reason specified'}"
        conn.execute(
            """
            INSERT INTO field_complaint_history
            (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (f"HIS-{uuid.uuid4().hex[:8].upper()}", row["workspace_id"], row["complaint_id"], old_st, new_st, signer, note, now),
        )
        conn.commit()
    return {"action": act, "status": new_st, "approved_by": signer, "updated_at": now}


@router.post("/public/track/{tracking_token}/csat")
async def public_submit_csat(
    tracking_token: str,
    req: FieldPublicCsatRequest,
) -> Dict[str, Any]:
    tok = tracking_token.strip()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM field_complaints WHERE tracking_token = ? AND COALESCE(archived_at, '') = ''",
            (tok,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Tracking link not found")
        if (req.phone_last4 or "").strip():
            _verify_public_phone_last4(row, req.phone_last4)
        conn.execute(
            "UPDATE field_complaints SET csat_score = ?, csat_comment = ?, updated_at = ? WHERE complaint_id = ?",
            (req.rating, req.comment.strip(), now, row["complaint_id"]),
        )
        conn.execute(
            """
            INSERT INTO field_complaint_history
            (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"HIS-{uuid.uuid4().hex[:8].upper()}",
                row["workspace_id"],
                row["complaint_id"],
                row["status"],
                row["status"],
                row["customer_name"],
                f"Customer rated service {req.rating}/5 stars" + (f": {req.comment.strip()}" if req.comment.strip() else ""),
                now,
            ),
        )
        conn.commit()
    return {"recorded": True, "csat_score": req.rating, "ticket_no": row["ticket_no"]}


# ---------------------------------------------------------------------------
# Service Products / AMC Endpoints (Full CRUD + Expiring Alerts)
# ---------------------------------------------------------------------------


@router.get("/service-products")
async def list_service_products(
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM field_service_products WHERE workspace_id = ? ORDER BY updated_at DESC",
                (ws,),
            ).fetchall()
        ]
    return {"workspace_id": ws, "service_products": rows}


@router.get("/service-products/expiring")
async def list_expiring_service_products(
    workspace_id: str = Query("demo_field_team", max_length=64),
    days: int = Query(30, ge=1, le=365),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    now_dt = datetime.now(timezone.utc)
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM field_service_products WHERE workspace_id = ? ORDER BY expiry_date ASC",
                (ws,),
            ).fetchall()
        ]
    expiring: List[Dict[str, Any]] = []
    for r in rows:
        dleft = _asset_expiry_bucket(str(r.get("expiry_date") or ""), now_dt)
        if dleft is not None and dleft <= days:
            r["days_to_expiry"] = dleft
            expiring.append(r)
    return {"workspace_id": ws, "days_window": days, "expiring_assets": expiring}


@router.post("/service-products/generate-due-pm")
async def generate_due_pm_visits(
    req: FieldGeneratePmRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Generate Preventive Maintenance SERVICE_PRODUCT tickets for due Active AMC assets."""
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "generate preventive maintenance jobs")
    actor = _safe_actor(req.actor_name, auth)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()

    created_tickets: List[Dict[str, Any]] = []
    skipped_assets: List[str] = []
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        sla_cfg = _get_ws_sla_params(conn, ws)
        today_local = (now_dt + timedelta(minutes=sla_cfg["tz_offset_min"])).date().isoformat()
        due_assets = conn.execute(
            """
            SELECT * FROM field_service_products
            WHERE workspace_id = ? AND amc_status = 'ACTIVE_AMC'
              AND UPPER(COALESCE(pm_frequency, 'NONE')) != 'NONE'
              AND COALESCE(next_pm_date, '') != '' AND substr(next_pm_date, 1, 10) <= ?
            """,
            (ws, today_local),
        ).fetchall()

        active_reps = conn.execute(
            "SELECT rep_code, full_name FROM field_reps WHERE workspace_id = ? AND is_active = 1 ORDER BY rep_code ASC",
            (ws,),
        ).fetchall()
        rep_code = req.assigned_rep_code.strip().upper()
        rep_name = ""
        if rep_code:
            rep_row = conn.execute(
                "SELECT full_name FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
                (ws, rep_code),
            ).fetchone()
            rep_name = rep_row["full_name"] if rep_row else rep_code
        pm_slots = ("10:00", "11:30", "14:00", "15:30", "17:00")

        for pm_idx, a in enumerate(due_assets):
            existing_open = conn.execute(
                """
                SELECT ticket_no FROM field_complaints
                WHERE workspace_id = ? AND asset_id = ? AND status = 'SERVICE_PRODUCT'
                  AND COALESCE(archived_at, '') = ''
                LIMIT 1
                """,
                (ws, a["asset_id"]),
            ).fetchone()
            if existing_open:
                skipped_assets.append(f"{a['serial_no']} (open {existing_open['ticket_no']})")
                continue

            eff_rc = rep_code
            eff_rn = rep_name
            if not eff_rc and active_reps:
                picked = active_reps[pm_idx % len(active_reps)]
                eff_rc = picked["rep_code"]
                eff_rn = picked["full_name"]
            cid = f"CMP-{uuid.uuid4().hex[:8].upper()}"
            tno = _next_ticket_no(conn, ws)
            tok = f"trk_{secrets.token_urlsafe(10)}"
            sla_due = _compute_sla_due_at("NORMAL", now_dt, **sla_cfg)
            pm_freq = str(a["pm_frequency"] or "QUARTERLY").upper()
            slot_time = pm_slots[(pm_idx // max(1, len(active_reps) if not rep_code else 1)) % len(pm_slots)]
            slot_start = f"{today_local}T{slot_time}"
            conn.execute(
                """
                INSERT INTO field_complaints
                (complaint_id, workspace_id, ticket_no, customer_name, customer_phone, customer_address, city,
                 product_name, serial_no, issue_summary, status, priority, assigned_rep_code, assigned_rep_name,
                 quotation_amount_inr, vendor_or_courier, scheduled_at, sla_due_at, resolution_notes,
                 created_at, updated_at, resolved_at, tracking_token, root_cause, billing_type, asset_id, scheduled_start_at, scheduled_duration_min)
                VALUES (?, ?, ?, ?, ?, ?, '', ?, ?, ?, 'SERVICE_PRODUCT', 'NORMAL', ?, ?, '0.00', 'Scheduled AMC PM', ?, ?, ?, ?, ?, '', ?, 'PREVENTIVE_PM', 'ACTIVE_AMC', ?, ?, 60)
                """,
                (
                    cid, ws, tno, a["customer_name"], a["customer_phone"], a["site_address"],
                    a["product_name"], a["serial_no"], f"{pm_freq.title()} Preventive Maintenance Inspection",
                    eff_rc, eff_rn, _format_schedule_label(slot_start), sla_due,
                    f"Auto-scheduled {pm_freq} PM visit for asset {a['serial_no']}",
                    now, now, tok, a["asset_id"], slot_start,
                ),
            )
            conn.execute(
                """
                INSERT INTO field_complaint_history
                (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
                VALUES (?, ?, ?, '', 'SERVICE_PRODUCT', ?, ?, ?)
                """,
                (f"HIS-{uuid.uuid4().hex[:8].upper()}", ws, cid, actor, f"Auto-generated {pm_freq} AMC PM visit", now),
            )
            months = PM_FREQUENCY_MONTHS.get(pm_freq, 3)
            next_pm = _add_months_iso(today_local, months)
            conn.execute(
                "UPDATE field_service_products SET last_pm_date = ?, next_pm_date = ?, updated_at = ? WHERE asset_id = ?",
                (today_local, next_pm, now, a["asset_id"]),
            )
            created_tickets.append({"complaint_id": cid, "ticket_no": tno, "serial_no": a["serial_no"], "next_pm_date": next_pm})
        conn.commit()
    return {
        "generated_count": len(created_tickets),
        "created_tickets": created_tickets,
        "skipped_assets": skipped_assets,
    }


@router.post("/service-products")
async def create_service_product(
    req: FieldServiceProductCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "register or edit AMC & service product assets")
    c_name = req.customer_name.strip()
    p_name = req.product_name.strip()
    if len(c_name) < 2 or len(p_name) < 2:
        raise HTTPException(status_code=400, detail="Customer Name and Product/Equipment Name must each be at least 2 characters.")
    ser = req.serial_no.strip() or f"SN-{uuid.uuid4().hex[:6].upper()}"
    amc = req.amc_status.strip().upper()
    if amc not in VALID_AMC_STATUSES:
        raise HTTPException(status_code=400, detail=f"amc_status must be one of {VALID_AMC_STATUSES}")
    pm_freq = (req.pm_frequency or "NONE").strip().upper()
    if pm_freq not in VALID_PM_FREQUENCIES:
        raise HTTPException(status_code=400, detail=f"pm_frequency must be one of {VALID_PM_FREQUENCIES}")
    now = datetime.now(timezone.utc).isoformat()
    aid = f"AST-{uuid.uuid4().hex[:8].upper()}"
    val_str = str(_dec2(req.amc_value_inr))
    next_pm = req.next_pm_date.strip()
    if not next_pm and pm_freq != "NONE":
        next_pm = _add_months_iso(datetime.now(timezone.utc).date().isoformat(), PM_FREQUENCY_MONTHS.get(pm_freq, 3))
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        conn.execute(
            """
            INSERT INTO field_service_products
            (asset_id, workspace_id, customer_name, customer_phone, product_name, device_category, brand_model, serial_no, amc_status, expiry_date, site_address, amc_value_inr, notes, pm_frequency, next_pm_date, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                aid,
                ws,
                c_name,
                req.customer_phone.strip(),
                p_name,
                req.device_category.strip(),
                req.brand_model.strip(),
                ser,
                amc,
                req.expiry_date.strip(),
                req.site_address.strip(),
                val_str,
                req.notes.strip(),
                pm_freq,
                next_pm,
                now,
                now,
            ),
        )
        evt = _emit_field_sync_event(
            conn, ws, "service_product.created", "service_product", aid,
            actor_name=str(auth.get("actor_name") or "Operator"), payload={"product_name": p_name, "serial_no": ser}, created_at=now,
        )
        conn.commit()
        row = conn.execute("SELECT * FROM field_service_products WHERE asset_id = ?", (aid,)).fetchone()
    _broadcast_field_sync_event(ws, evt)
    return {"created": True, "service_product": dict(row), "sync_seq": evt["seq"]}


@router.patch("/service-products/{asset_id}")
async def update_service_product(
    asset_id: str,
    req: FieldServiceProductUpdateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "register or edit AMC & service product assets")
    aid = asset_id.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_service_products WHERE asset_id = ? AND workspace_id = ?",
            (aid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Service product asset not found")
        amc = cur["amc_status"]
        if req.amc_status is not None:
            amc = req.amc_status.strip().upper()
            if amc not in VALID_AMC_STATUSES:
                raise HTTPException(status_code=400, detail=f"amc_status must be one of {VALID_AMC_STATUSES}")
        pm_freq = str(cur["pm_frequency"] or "NONE")
        if req.pm_frequency is not None:
            pm_freq = req.pm_frequency.strip().upper()
            if pm_freq not in VALID_PM_FREQUENCIES:
                raise HTTPException(status_code=400, detail=f"pm_frequency must be one of {VALID_PM_FREQUENCIES}")
        val_str = str(_dec2(req.amc_value_inr)) if req.amc_value_inr is not None else cur["amc_value_inr"]
        ser_val = (req.serial_no.strip() or cur["serial_no"]) if req.serial_no is not None else cur["serial_no"]
        conn.execute(
            """
            UPDATE field_service_products
            SET customer_name=?, customer_phone=?, product_name=?, device_category=?, brand_model=?, serial_no=?,
                amc_status=?, expiry_date=?, site_address=?, amc_value_inr=?, notes=?,
                pm_frequency=?, next_pm_date=?, last_pm_date=?, updated_at=?
            WHERE asset_id=?
            """,
            (
                req.customer_name.strip() if req.customer_name is not None else cur["customer_name"],
                req.customer_phone.strip() if req.customer_phone is not None else cur["customer_phone"],
                req.product_name.strip() if req.product_name is not None else cur["product_name"],
                req.device_category.strip() if req.device_category is not None else (cur["device_category"] if "device_category" in cur.keys() else ""),
                req.brand_model.strip() if req.brand_model is not None else cur["brand_model"],
                ser_val,
                amc,
                req.expiry_date.strip() if req.expiry_date is not None else cur["expiry_date"],
                req.site_address.strip() if req.site_address is not None else cur["site_address"],
                val_str,
                req.notes.strip() if req.notes is not None else cur["notes"],
                pm_freq,
                req.next_pm_date.strip() if req.next_pm_date is not None else (cur["next_pm_date"] or ""),
                req.last_pm_date.strip() if req.last_pm_date is not None else (cur["last_pm_date"] or ""),
                now,
                aid,
            ),
        )
        evt = _emit_field_sync_event(
            conn, ws, "service_product.updated", "service_product", aid,
            actor_name=str(auth.get("actor_name") or "Operator"), payload={"asset_id": aid}, created_at=now,
        )
        conn.commit()
        row = conn.execute("SELECT * FROM field_service_products WHERE asset_id = ?", (aid,)).fetchone()
    _broadcast_field_sync_event(ws, evt)
    return {"updated": True, "service_product": dict(row), "sync_seq": evt["seq"]}


@router.delete("/service-products/{asset_id}")
async def delete_service_product(
    asset_id: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "delete AMC or service product assets")
    aid = asset_id.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT 1 FROM field_service_products WHERE asset_id = ? AND workspace_id = ?",
            (aid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Service product asset not found")
        conn.execute("DELETE FROM field_service_products WHERE asset_id = ?", (aid,))
        evt = _emit_field_sync_event(
            conn, ws, "service_product.deleted", "service_product", aid,
            actor_name=str(auth.get("actor_name") or "Operator"), payload={"asset_id": aid}, created_at=now,
        )
        conn.commit()
    _broadcast_field_sync_event(ws, evt)
    return {"deleted": True, "asset_id": aid, "sync_seq": evt["seq"]}


# ---------------------------------------------------------------------------
# Field Representatives, GPS Attendance & B2B Pipeline Endpoints
# ---------------------------------------------------------------------------


@router.post("/reps")
async def create_field_rep(
    req: FieldRepCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_admin(auth, "add field representatives")
    now = datetime.now(timezone.utc).isoformat()
    rep_id = f"rep_{uuid.uuid4().hex[:10]}"
    code = req.rep_code.strip().upper()
    pin_salt = ""
    pin_hash = ""
    if req.pin:
        pin_salt = secrets.token_bytes(16).hex()
        pin_hash = _hash_pin(req.pin.strip(), pin_salt)
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        try:
            conn.execute(
                """
                INSERT INTO field_reps
                (rep_id, workspace_id, rep_code, full_name, role_title, territory, phone, duty_status, is_active, pin_salt, pin_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'OFF_DUTY', 1, ?, ?, ?)
                """,
                (rep_id, ws, code, req.full_name.strip(), req.role_title.strip(), req.territory.strip(), req.phone.strip(), pin_salt, pin_hash, now),
            )
            conn.commit()
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail=f"Rep code {code} already exists") from exc
        row = conn.execute("SELECT * FROM field_reps WHERE rep_id = ?", (rep_id,)).fetchone()
    rep_dict = {k: v for k, v in dict(row).items() if k not in ("pin_salt", "pin_hash")}
    return {"created": True, "rep": rep_dict}


@router.patch("/reps/{rep_code}")
async def update_field_rep(
    rep_code: str,
    req: FieldRepUpdateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    code = rep_code.strip().upper()
    if _is_tech_role(auth.get("role")):
        caller_rep = str(auth.get("rep_code") or "").strip().upper()
        mutating_admin = any(x is not None for x in (req.full_name, req.role_title, req.territory, req.is_active, req.pin))
        if code != caller_rep or mutating_admin:
            raise HTTPException(status_code=403, detail="Technician can only toggle own duty status")
    elif not _is_admin_role(auth.get("role")):
        mutating_admin = any(x is not None for x in (req.full_name, req.role_title, req.territory, req.is_active, req.pin))
        if mutating_admin:
            raise HTTPException(status_code=403, detail="Admin/Owner access required to edit engineer PIN or profile")
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        cur = conn.execute(
            "SELECT * FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
            (ws, code),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail=f"Field rep {code} not found")
        duty = cur["duty_status"]
        if req.duty_status is not None:
            cand_duty = req.duty_status.strip().upper()
            if cand_duty not in ("ON_DUTY", "OFF_DUTY"):
                raise HTTPException(status_code=400, detail="duty_status must be ON_DUTY or OFF_DUTY")
            duty = cand_duty
        active_int = int(req.is_active) if req.is_active is not None else int(cur["is_active"] if cur["is_active"] is not None else 1)
        pin_salt = cur["pin_salt"] or ""
        pin_hash = cur["pin_hash"] or ""
        if req.pin is not None:
            pin_salt = secrets.token_bytes(16).hex()
            pin_hash = _hash_pin(req.pin.strip(), pin_salt)

        new_name = req.full_name.strip() if req.full_name is not None else cur["full_name"]
        conn.execute(
            """
            UPDATE field_reps
            SET full_name=?, role_title=?, territory=?, phone=?, duty_status=?, is_active=?, pin_salt=?, pin_hash=?
            WHERE rep_id=?
            """,
            (
                new_name,
                req.role_title.strip() if req.role_title is not None else cur["role_title"],
                req.territory.strip() if req.territory is not None else cur["territory"],
                req.phone.strip() if req.phone is not None else (cur["phone"] or ""),
                duty,
                active_int,
                pin_salt,
                pin_hash,
                cur["rep_id"],
            ),
        )
        conn.execute(
            """
            UPDATE field_team_members
            SET full_name=?, role_title=?, territory=?, phone=?, is_active=?, pin_salt=?, pin_hash=?, updated_at=?
            WHERE workspace_id=? AND user_code=?
            """,
            (
                new_name,
                req.role_title.strip() if req.role_title is not None else cur["role_title"],
                req.territory.strip() if req.territory is not None else cur["territory"],
                req.phone.strip() if req.phone is not None else (cur["phone"] or ""),
                active_int,
                pin_salt,
                pin_hash,
                datetime.now(timezone.utc).isoformat(),
                ws,
                code,
            ),
        )
        if req.pin is not None or not active_int:
            _revoke_member_sessions(conn, ws, code)
        conn.commit()
        row = conn.execute("SELECT * FROM field_reps WHERE rep_id = ?", (cur["rep_id"],)).fetchone()
    rep_dict = {k: v for k, v in dict(row).items() if k not in ("pin_salt", "pin_hash")}
    return {"updated": True, "rep": rep_dict}


@router.delete("/reps/{rep_code}")
async def delete_field_rep(
    rep_code: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key, write=True)
    _require_admin(auth, "delete field representatives")
    code = rep_code.strip().upper()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT rep_id FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
            (ws, code),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail=f"Field rep {code} not found")
        conn.execute("DELETE FROM field_reps WHERE rep_id = ?", (cur["rep_id"],))
        conn.execute("UPDATE field_team_members SET is_active = 0 WHERE workspace_id = ? AND user_code = ?", (ws, code))
        _revoke_member_sessions(conn, ws, code)
        conn.commit()
    return {"deleted": True, "rep_code": code}


@router.get("/attendance")
async def list_field_attendance(
    workspace_id: str = Query("demo_field_team", max_length=64),
    limit: int = Query(50, ge=1, le=200),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        rows = conn.execute(
            "SELECT * FROM field_attendance_pings WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?",
            (ws, limit),
        ).fetchall()
    return {"workspace_id": ws, "pings": [dict(r) for r in rows]}


@router.post("/attendance/ping")
async def record_field_ping(
    req: FieldPingRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
    x_idempotency_key: str = Header("", alias="X-Idempotency-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    ev = req.event_type.strip().upper()
    if ev not in VALID_EVENTS:
        raise HTTPException(status_code=400, detail=f"event_type must be one of {VALID_EVENTS}")
    code = req.rep_code.strip().upper()
    if _is_tech_role(auth.get("role")):
        caller_rep = str(auth.get("rep_code") or "").strip().upper()
        if not caller_rep or caller_rep != code:
            raise HTTPException(status_code=403, detail=f"Engineer {caller_rep or 'UNKNOWN'} can only log GPS pings for their own code")
    now = datetime.now(timezone.utc).isoformat()

    with _connect() as conn:
        if x_idempotency_key:
            cached = _check_idempotency(conn, x_idempotency_key, ws, f"ping:{code}:{ev}")
            if cached:
                return cached
        _ensure_field_workspace(conn, ws)
        rep = conn.execute(
            "SELECT * FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
            (ws, code),
        ).fetchone()
        if not rep:
            raise HTTPException(status_code=404, detail=f"Field rep {code} not found")
        _, new_duty, ping_dict = _record_gps_ping_tx(
            conn, ws, rep, ev, req.lat, req.lng, req.accuracy_m, req.location_label, req.notes, now
        )
        evt = _emit_field_sync_event(
            conn, ws, "presence.ping", "presence", code,
            rep_code=code, actor_name=rep["full_name"],
            payload={"user_code": code, "duty_status": new_duty, "ping": ping_dict}, created_at=now,
        )
        out = {"recorded": True, "duty_status": new_duty, "ping": ping_dict, "sync_seq": evt["seq"]}
        if x_idempotency_key:
            _save_idempotency(conn, x_idempotency_key, ws, f"ping:{code}:{ev}", out, now)
        conn.commit()
    _broadcast_field_sync_event(ws, evt)
    return out


@router.get("/leads")
async def list_field_leads(
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        rows = conn.execute(
            "SELECT * FROM field_leads WHERE workspace_id = ? ORDER BY updated_at DESC",
            (ws,),
        ).fetchall()
    return {"workspace_id": ws, "leads": [dict(r) for r in rows]}


@router.post("/leads")
async def create_field_lead(
    req: FieldLeadCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "create B2B leads")
    now = datetime.now(timezone.utc).isoformat()
    lead_id = f"LD-{uuid.uuid4().hex[:8].upper()}"
    code = req.assigned_rep_code.strip().upper()
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        rep = conn.execute(
            "SELECT full_name FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
            (ws, code),
        ).fetchone()
        rep_name = rep["full_name"] if rep else code
        val = str(Decimal(str(req.estimated_value_inr)).quantize(TWOPLACES, rounding=ROUND_HALF_UP))
        conn.execute(
            """
            INSERT INTO field_leads
            (lead_id, workspace_id, company_or_name, sector, city, estimated_value_inr, assigned_rep_code, assigned_rep_name, stage, next_action, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'NEW', ?, ?, ?)
            """,
            (lead_id, ws, req.company_or_name.strip(), req.sector.strip(), req.city.strip(), val, code, rep_name, req.next_action.strip(), now, now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM field_leads WHERE lead_id = ?", (lead_id,)).fetchone()
    return {"created": True, "lead": dict(row)}


@router.patch("/leads/{lead_id}")
async def update_field_lead(
    lead_id: str,
    req: FieldLeadUpdateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "update B2B leads")
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_leads WHERE lead_id = ? AND workspace_id = ?",
            (lead_id.strip().upper(), ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Lead not found")

        stg = cur["stage"]
        if req.stage is not None:
            cand = req.stage.strip().upper()
            if cand not in VALID_STAGES:
                raise HTTPException(status_code=400, detail=f"stage must be one of {VALID_STAGES}")
            stg = cand

        rep_code = cur["assigned_rep_code"]
        rep_name = cur["assigned_rep_name"]
        if req.assigned_rep_code is not None:
            rep_code = req.assigned_rep_code.strip().upper()
            rep = conn.execute(
                "SELECT full_name FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
                (ws, rep_code),
            ).fetchone()
            rep_name = rep["full_name"] if rep else rep_code

        val = (
            str(Decimal(str(req.estimated_value_inr)).quantize(TWOPLACES, rounding=ROUND_HALF_UP))
            if req.estimated_value_inr is not None
            else cur["estimated_value_inr"]
        )
        conn.execute(
            """
            UPDATE field_leads
            SET stage = ?, next_action = ?, company_or_name = ?, sector = ?, city = ?,
                estimated_value_inr = ?, assigned_rep_code = ?, assigned_rep_name = ?, updated_at = ?
            WHERE lead_id = ?
            """,
            (
                stg,
                req.next_action.strip() if req.next_action is not None else cur["next_action"],
                req.company_or_name.strip() if req.company_or_name is not None else cur["company_or_name"],
                req.sector.strip() if req.sector is not None else cur["sector"],
                req.city.strip() if req.city is not None else cur["city"],
                val,
                rep_code,
                rep_name,
                now,
                cur["lead_id"],
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM field_leads WHERE lead_id = ?", (cur["lead_id"],)).fetchone()
    return {"updated": True, "lead": dict(row)}


@router.delete("/leads/{lead_id}")
async def delete_field_lead(
    lead_id: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "delete B2B leads")
    lid = lead_id.strip().upper()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT 1 FROM field_leads WHERE lead_id = ? AND workspace_id = ?",
            (lid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Lead not found")
        conn.execute("DELETE FROM field_leads WHERE lead_id = ?", (lid,))
        conn.commit()
    return {"deleted": True, "lead_id": lid}
