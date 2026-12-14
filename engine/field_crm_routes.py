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

import hashlib
import hmac
import math
import os
import re
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Header, HTTPException, Query, Request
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
VALID_PAYMENT_STATUSES = ("UNPAID", "PARTIAL", "PAID")
VALID_PAYMENT_MODES = ("", "UPI", "CASH", "NEFT", "CARD", "CHEQUE")
VALID_ATTACHMENT_TAGS = ("BEFORE", "AFTER", "SERIAL_PLATE", "CHALLAN", "OTHER")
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


def _normalize_complaint_status(raw: str) -> str:
    cleaned = re.sub(r"[\s_-]+", " ", (raw or "").strip().upper())
    mapped = STATUS_ALIASES.get(cleaned) or cleaned.replace(" ", "_")
    if mapped not in VALID_COMPLAINT_STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of {VALID_COMPLAINT_STATUSES}")
    return mapped


def _normalize_phone_digits(raw: str) -> str:
    digits = re.sub(r"\D+", "", raw or "")
    return digits[-10:] if len(digits) >= 10 else digits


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
) -> str:
    hrs = sla_hours if sla_hours is not None else PRIORITY_SLA_HOURS.get(priority, 24)
    return (base_dt + timedelta(hours=hrs, minutes=max(0, int(paused_minutes)))).isoformat()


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

            CREATE INDEX IF NOT EXISTS idx_field_sessions_ws
                ON field_sessions(workspace_id);
            CREATE INDEX IF NOT EXISTS idx_field_complaints_ws_status
                ON field_complaints(workspace_id, status);
            CREATE INDEX IF NOT EXISTS idx_field_history_cid
                ON field_complaint_history(complaint_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_field_items_cid
                ON field_complaint_items(complaint_id);
            CREATE INDEX IF NOT EXISTS idx_field_attach_cid
                ON field_complaint_attachments(complaint_id);
            """
        )

        alter_statements = (
            "ALTER TABLE field_workspaces ADD COLUMN company_gstin TEXT DEFAULT ''",
            "ALTER TABLE field_workspaces ADD COLUMN company_address TEXT DEFAULT ''",
            "ALTER TABLE field_workspaces ADD COLUMN company_phone TEXT DEFAULT ''",
            "ALTER TABLE field_workspaces ADD COLUMN company_upi_vpa TEXT DEFAULT ''",
            "ALTER TABLE field_attendance_pings ADD COLUMN speed_kmh REAL NOT NULL DEFAULT 0.0",
            "ALTER TABLE field_attendance_pings ADD COLUMN verification_status TEXT NOT NULL DEFAULT 'VERIFIED_GPS'",
            "ALTER TABLE field_reps ADD COLUMN phone TEXT DEFAULT ''",
            "ALTER TABLE field_reps ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1",
            "ALTER TABLE field_reps ADD COLUMN pin_salt TEXT DEFAULT ''",
            "ALTER TABLE field_reps ADD COLUMN pin_hash TEXT DEFAULT ''",
            "ALTER TABLE field_service_products ADD COLUMN site_address TEXT DEFAULT ''",
            "ALTER TABLE field_service_products ADD COLUMN amc_value_inr TEXT NOT NULL DEFAULT '0.00'",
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
        )
        for col_sql in alter_statements:
            try:
                conn.execute(col_sql)
            except sqlite3.OperationalError:
                pass

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_field_complaints_tracking ON field_complaints(tracking_token)"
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


def _require_non_tech(auth: Dict[str, Any], action: str = "perform this administrative action") -> None:
    if str(auth.get("role") or "").upper() == "TECHNICIAN":
        raise HTTPException(status_code=403, detail=f"Technician session cannot {action}")


def _assert_ticket_access(auth: Dict[str, Any], ticket: sqlite3.Row) -> None:
    if str(auth.get("role") or "").upper() != "TECHNICIAN":
        return
    assigned = str(ticket["assigned_rep_code"] or "").strip().upper()
    caller_rep = str(auth.get("rep_code") or "").strip().upper()
    if assigned and caller_rep and assigned != caller_rep:
        raise HTTPException(
            status_code=403,
            detail=f"Technician {caller_rep} cannot modify ticket assigned to {assigned}",
        )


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
    if not has_complaints:
        due_24h = (now_dt + timedelta(hours=24)).isoformat()
        due_6h = (now_dt + timedelta(hours=6)).isoformat()
        due_overdue = (now_dt - timedelta(hours=2)).isoformat()
        sample_complaints = [
            ("TKT-1001", "Patel Diagnostics Center", "+919825011220", "Ring Road Medical Hub, Wing B", "Surat", "HP LaserJet Pro MFP M428fdw", "SN-HP-99421", "Fuser assembly heating error E50.2", "IN_SERVICE", "HIGH", "REP-01", "Aarav Shah", "3450.00", "Service Bench #2", "Today 16:00", due_6h, "OEM fuser sleeve assigned", 21.1862, 72.8388),
            ("TKT-1002", "Navrang Textiles Mill", "+919825144099", "Pandesara GIDC Plot 42", "Surat", "Zebra ZT411 Barcode Printer", "SN-ZB-77812", "Thermal printhead calibration & ribbon sensor fault", "VISIT", "CRITICAL", "REP-01", "Aarav Shah", "1800.00", "Field Van GJ-05", "Today 14:30", due_overdue, "Engineer en route to mill gate", 21.1510, 72.8280),
            ("TKT-1003", "Mehta Eye Hospital", "+919820122334", "Nariman Point Chamber 4", "Mumbai", "Hikvision 16-Ch NVR", "SN-HK-33104", "RAID HDD degradation alarm on channel group B", "QUOTATION_GIVEN", "HIGH", "REP-02", "Neha Kulkarni", "9200.00", "4TB Surveillance Drive Quote", "Awaiting Approval", due_24h, "Shared itemized GST quote on WhatsApp", 18.9255, 72.8242),
            ("TKT-1004", "Kothari Jewels Pvt Ltd", "+919825311900", "C.G. Road Showroom", "Ahmedabad", "Epson L3250 EcoTank", "SN-EP-55210", "Main logic board sent to Ahmedabad OEM hub", "OUTSIDE_REPAIR", "NORMAL", "REP-03", "Vikram Joshi", "4100.00", "BlueDart AWB #7784201", "ETA Tuesday", due_24h, "Dispatched to OEM authorized depot", 23.0285, 72.5594),
            ("TKT-1005", "Desai Surgical Stores", "+919879511420", "Ghod Dod Road", "Surat", "Godex EZ120 Labeler", "SN-GD-10428", "No power after voltage surge", "PENDING", "HIGH", "REP-01", "Aarav Shah", "0.00", "", "Unscheduled", due_6h, "Pending technician slot allocation", 21.1745, 72.8012),
            ("TKT-1006", "Surat Diamond Co-op", "+919825099812", "Mahidharpura Hira Bazar", "Surat", "Dell OptiPlex 7010 Server", "SN-DL-66201", "Awaiting SMPS 500W PSU backorder part", "PENDING", "CRITICAL", "REP-03", "Vikram Joshi", "3900.00", "OEM Part Backorder", "Tomorrow 11:00", due_overdue, "Escalated to Gujarat distributor", 21.1980, 72.8350),
            ("TKT-1007", "Apollo Care Pharmacy", "+919821177882", "Bandra West Link Road", "Mumbai", "Biometric Face Kiosk Pro", "SN-ZK-44102", "New branch entry gate biometric deployment", "NEW_INSTALLATION", "NORMAL", "REP-02", "Neha Kulkarni", "18500.00", "Site Cable Ready", "Mon 10:00 AM", due_24h, "CAT6 PoE switch verified", 19.0607, 72.8362),
            ("TKT-1008", "Mahalaxmi Realty Group", "+919819055610", "BKC Tower B, Floor 9", "Mumbai", "Lenovo ThinkPad X1 Carbon", "SN-LN-90231", "Cloud ERP VPN & Tally Port 9000 sync", "TROUBLESHOOT_ONLINE", "NORMAL", "REP-02", "Neha Kulkarni", "500.00", "AnyDesk ID 482-910-334", "Remote Queue", due_6h, "Scheduled remote screen share", 19.0653, 72.8682),
            ("TKT-1009", "Saurashtra Agro Exports", "+919825488710", "C.G. Road, Block 4", "Ahmedabad", "Tally Server Workstation", "SN-AS-30911", "SSD thermal throttling during GST audit", "OFFLINE_TROUBLESHOOT", "NORMAL", "REP-03", "Vikram Joshi", "2200.00", "Workshop Bay 1", "In Diagnostics", due_24h, "Running memtest and NVMe health check", 23.0258, 72.5873),
            ("TKT-1010", "Aurelia Boutique Studio", "+919825811230", "Piplod Main Road", "Surat", "POS Thermal Receipt Printer", "SN-TV-71204", "Ready after cutter gear lubrication & test", "DELIVERY", "NORMAL", "REP-01", "Aarav Shah", "950.00", "Local Rider: Suresh", "Today 18:30", due_6h, "QC passed 50-receipt stress test", 21.1588, 72.7712),
            ("TKT-1011", "Vardhman Diamond Polishing", "+919879144512", "Varachha Mini Bazar", "Surat", "Industrial UPS Inverter 5kVA", "SN-LU-20411", "Defective inverter unit pickup from factory", "PICKUP", "HIGH", "REP-01", "Aarav Shah", "0.00", "Van GJ-05-CRM-11", "Tomorrow 09:30", due_24h, "Customer confirmed gate pass", 21.2130, 72.8615),
            ("TKT-1012", "Harmony Dental Clinic", "+919820733901", "Baner High Street", "Pune", "Wi-Fi 6 Mesh Gateway", "SN-TP-88012", "DOA router swapped under advance replacement", "REPLACEMENT", "HIGH", "REP-04", "Priya Nair", "0.00", "Swap Serial SN-TP-88999", "Ready for Swap", due_24h, "OEM DOA approval attached", 18.5590, 73.7868),
            ("TKT-1013", "Shanti Textiles & Sarees", "+919825066318", "Textile Market Wing A", "Surat", "CCTV 8-Ch Dome Kit", "SN-CP-19044", "Annual preventive health check completed", "RESOLVED", "LOW", "REP-01", "Aarav Shah", "2500.00", "Signed Job Sheet", "Completed", due_24h, "All 8 cameras cleaned, IR verified", 21.1890, 72.8421),
            ("TKT-1014", "Global Logistics Hub", "+919898211044", "Hazira Port Road", "Surat", "Barcode Handheld Scanner", "SN-HN-55010", "Duplicate ticket raised by branch clerk", "CANCELED", "LOW", "REP-03", "Vikram Joshi", "0.00", "", "Closed", due_24h, "Merged with master AMC ticket", 21.1120, 72.6480),
            ("TKT-1015", "Zenith Diagnostic Labs", "+919820411988", "Andheri East MIDC", "Mumbai", "Server Rack 2kVA UPS", "SN-AP-77210", "Quarterly AMC battery load test inspection", "SERVICE_PRODUCT", "NORMAL", "REP-02", "Neha Kulkarni", "0.00", "AMC #AMC-2026-09", "Scheduled", due_24h, "Annual Maintenance Contract active", 19.1136, 72.8697),
        ]
        for row in sample_complaints:
            tno, cname, phone, addr, city, prod, ser, issue, stg, prio, rc, rn, qamt, vend, sched, sla, notes, clat, clng = row
            cid = f"CMP-{uuid.uuid4().hex[:8].upper()}"
            tok = f"trk_{secrets.token_urlsafe(10)}"
            res_at = now if stg in TERMINAL_COMPLAINT_STATUSES else ""
            paused_at = now if stg in PAUSED_COMPLAINT_STATUSES else ""
            conn.execute(
                """
                INSERT INTO field_complaints
                (complaint_id, workspace_id, ticket_no, customer_name, customer_phone, customer_address, city,
                 product_name, serial_no, issue_summary, status, priority, assigned_rep_code, assigned_rep_name,
                 quotation_amount_inr, vendor_or_courier, scheduled_at, sla_due_at, resolution_notes,
                 created_at, updated_at, resolved_at, tracking_token, sla_paused_at, customer_lat, customer_lng)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (cid, workspace_id, tno, cname, phone, addr, city, prod, ser, issue, stg, prio, rc, rn, qamt, vend, sched, sla, notes, now, now, res_at, tok, paused_at, clat, clng),
            )
            conn.execute(
                """
                INSERT INTO field_complaint_history
                (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
                VALUES (?, ?, ?, '', ?, ?, ?, ?)
                """,
                (f"HIS-{uuid.uuid4().hex[:8].upper()}", workspace_id, cid, stg, rn or "System", notes or "Initial ticket logged", now),
            )

    has_assets = conn.execute(
        "SELECT 1 FROM field_service_products WHERE workspace_id = ? LIMIT 1",
        (workspace_id,),
    ).fetchone()
    if not has_assets:
        soon_exp = (now_dt + timedelta(days=14)).date().isoformat()
        assets = [
            ("Patel Diagnostics Center", "+919825011220", "HP LaserJet Pro MFP M428fdw", "HP M428fdw", "SN-HP-99421", "ACTIVE_AMC", soon_exp, "Ring Road Medical Hub", "8500.00", "Comprehensive toner & fuser AMC — renewal due soon"),
            ("Zenith Diagnostic Labs", "+919820411988", "Server Rack 2kVA UPS", "APC Smart-UPS 2200", "SN-AP-77210", "ACTIVE_AMC", "2027-03-31", "Andheri East MIDC", "14000.00", "Quarterly battery check contract"),
            ("Apollo Care Pharmacy", "+919821177882", "Biometric Face Kiosk Pro", "Algorise Sentinel K2", "SN-ZK-44102", "IN_WARRANTY", "2027-12-12", "Bandra West Link Road", "0.00", "1-year factory installation warranty"),
        ]
        for cname, phone, pname, model, ser, amc, exp, addr, val, notes in assets:
            conn.execute(
                """
                INSERT INTO field_service_products
                (asset_id, workspace_id, customer_name, customer_phone, product_name, brand_model, serial_no, amc_status, expiry_date, site_address, amc_value_inr, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (f"AST-{uuid.uuid4().hex[:8].upper()}", workspace_id, cname, phone, pname, model, ser, amc, exp, addr, val, notes, now, now),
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
    total = 0
    for r in rows:
        st = str(r["status"] or "").upper()
        cnt = int(r["cnt"] or 0)
        if st in counts:
            counts[st] = cnt
        total += cnt
    counts["ALL_COMPLAINS"] = total
    return counts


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
        SET duty_status=?, last_lat=?, last_lng=?, last_accuracy_m=?, last_label=?, last_ping_at=?
        WHERE rep_id=?
        """,
        (new_duty, lat, lng, accuracy_m, lbl, now, rep["rep_id"]),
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


class FieldWorkspaceRegisterRequest(BaseModel):
    workspace_id: str = Field(..., min_length=3, max_length=64)
    company_name: str = Field(..., min_length=2, max_length=120)
    operator_name: str = Field(..., min_length=2, max_length=80)
    pin: str = Field(..., min_length=4, max_length=16)


class FieldWorkspaceLoginRequest(BaseModel):
    workspace_id: str = Field(..., min_length=2, max_length=64)
    pin: str = Field(..., min_length=4, max_length=16)
    operator_name: Optional[str] = Field(default=None, max_length=80)
    rep_code: Optional[str] = Field(default=None, max_length=24)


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
    actor_name: str = Field("Desk Operator", max_length=80)


class FieldComplaintCreateRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    customer_name: str = Field(..., min_length=2, max_length=140)
    customer_phone: str = Field("", max_length=32)
    customer_address: str = Field("", max_length=240)
    city: str = Field("Surat", max_length=80)
    product_name: str = Field(..., min_length=2, max_length=140)
    serial_no: str = Field("", max_length=80)
    issue_summary: str = Field(..., min_length=2, max_length=400)
    status: str = Field("PENDING", max_length=32)
    priority: str = Field("NORMAL", max_length=16)
    assigned_rep_code: str = Field("", max_length=24)
    quotation_amount_inr: float = Field(0.0, ge=0.0, le=100000000.0)
    vendor_or_courier: str = Field("", max_length=160)
    scheduled_at: str = Field("", max_length=80)
    sla_hours: Optional[int] = Field(default=None, ge=1, le=720)
    resolution_notes: str = Field("", max_length=400)
    root_cause: str = Field("", max_length=40)
    customer_lat: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    customer_lng: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    items: Optional[List[FieldComplaintItemPayload]] = None
    customer_gstin: str = Field("", max_length=20)
    customer_state_code: str = Field("24", max_length=4)
    payment_status: str = Field("UNPAID", max_length=16)
    payment_mode: str = Field("", max_length=16)
    paid_amount_inr: float = Field(0.0, ge=0.0, le=100000000.0)
    payment_ref: str = Field("", max_length=80)
    strict_duplicate_check: bool = False
    actor_name: str = Field("Desk Operator", max_length=80)


class FieldComplaintUpdateRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    status: Optional[str] = Field(default=None, max_length=32)
    priority: Optional[str] = Field(default=None, max_length=16)
    assigned_rep_code: Optional[str] = Field(default=None, max_length=24)
    customer_name: Optional[str] = Field(default=None, max_length=140)
    customer_phone: Optional[str] = Field(default=None, max_length=32)
    customer_address: Optional[str] = Field(default=None, max_length=240)
    city: Optional[str] = Field(default=None, max_length=80)
    product_name: Optional[str] = Field(default=None, max_length=140)
    serial_no: Optional[str] = Field(default=None, max_length=80)
    issue_summary: Optional[str] = Field(default=None, max_length=400)
    quotation_amount_inr: Optional[float] = Field(default=None, ge=0.0, le=100000000.0)
    vendor_or_courier: Optional[str] = Field(default=None, max_length=160)
    scheduled_at: Optional[str] = Field(default=None, max_length=80)
    resolution_notes: Optional[str] = Field(default=None, max_length=400)
    root_cause: Optional[str] = Field(default=None, max_length=40)
    signature_data: Optional[str] = Field(default=None, max_length=250000)
    customer_lat: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    customer_lng: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    customer_gstin: Optional[str] = Field(default=None, max_length=20)
    customer_state_code: Optional[str] = Field(default=None, max_length=4)
    payment_status: Optional[str] = Field(default=None, max_length=16)
    payment_mode: Optional[str] = Field(default=None, max_length=16)
    paid_amount_inr: Optional[float] = Field(default=None, ge=0.0, le=100000000.0)
    payment_ref: Optional[str] = Field(default=None, max_length=80)
    actor_name: str = Field("Desk Operator", max_length=80)
    history_note: Optional[str] = Field(default=None, max_length=300)


class FieldComplaintVisitEventRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    event_action: str = Field(..., max_length=24)  # CHECK_IN | COMPLETE
    rep_code: str = Field("", max_length=24)
    lat: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    lng: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    accuracy_m: float = Field(15.0, ge=0.0, le=50000.0)
    location_label: str = Field("", max_length=160)
    notes: str = Field("", max_length=300)
    root_cause: Optional[str] = Field(default=None, max_length=40)
    signature_data: Optional[str] = Field(default=None, max_length=250000)
    closure_otp: str = Field("", max_length=12)
    resolution_notes: Optional[str] = Field(default=None, max_length=400)
    payment_status: Optional[str] = Field(default=None, max_length=16)
    payment_mode: Optional[str] = Field(default=None, max_length=16)
    paid_amount_inr: Optional[float] = Field(default=None, ge=0.0, le=100000000.0)
    payment_ref: Optional[str] = Field(default=None, max_length=80)
    deduct_stock: bool = False
    actor_name: str = Field("Field Technician", max_length=80)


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
    brand_model: str = Field("", max_length=100)
    serial_no: str = Field(..., min_length=2, max_length=80)
    amc_status: str = Field("IN_WARRANTY", max_length=32)
    expiry_date: str = Field("", max_length=32)
    site_address: str = Field("", max_length=240)
    amc_value_inr: float = Field(0.0, ge=0.0, le=100000000.0)
    notes: str = Field("", max_length=300)


class FieldServiceProductUpdateRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    customer_name: Optional[str] = Field(default=None, max_length=140)
    customer_phone: Optional[str] = Field(default=None, max_length=32)
    product_name: Optional[str] = Field(default=None, max_length=140)
    brand_model: Optional[str] = Field(default=None, max_length=100)
    serial_no: Optional[str] = Field(default=None, max_length=80)
    amc_status: Optional[str] = Field(default=None, max_length=32)
    expiry_date: Optional[str] = Field(default=None, max_length=32)
    site_address: Optional[str] = Field(default=None, max_length=240)
    amc_value_inr: Optional[float] = Field(default=None, ge=0.0, le=100000000.0)
    notes: Optional[str] = Field(default=None, max_length=300)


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
        conn.commit()
    return {
        "registered": True,
        "workspace_id": ws,
        "company_name": req.company_name.strip(),
        "operator_name": req.operator_name.strip(),
        "role": "OWNER",
        "rep_code": "",
        "session_key": session_token,
    }


@router.post("/workspace/login")
async def login_field_workspace(
    req: FieldWorkspaceLoginRequest,
    request: Request,
) -> Dict[str, Any]:
    ws = _validate_workspace_id(req.workspace_id)
    if ws.lower().startswith("demo_"):
        return {
            "authenticated": True,
            "workspace_id": ws,
            "company_name": "Algorise FieldCRM Demo",
            "operator_name": (req.operator_name or "Ritesh Desai").strip(),
            "role": "OWNER",
            "rep_code": (req.rep_code or "").strip().upper(),
            "session_key": "",
        }

    client_host = request.client.host if request.client else "unknown"
    allowed, limit_info = await rate_limiter.check_rate_limit(
        f"field_login:{ws}:{client_host}",
        limit=10,
        window=60,
    )
    if not allowed:
        retry = limit_info.get("retry_after", 60)
        raise HTTPException(
            status_code=429,
            detail=f"Too many login attempts for workspace '{ws}'. Retry in {retry}s.",
        )

    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    exp = (now_dt + timedelta(days=SESSION_TTL_DAYS)).isoformat()
    session_token = f"fld_{secrets.token_urlsafe(24)}"
    token_hash = _hash_token(session_token)
    req_rep = (req.rep_code or "").strip().upper()
    pin_val = req.pin.strip()

    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM field_workspaces WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Workspace '{ws}' not found")

        role = "OWNER"
        rep_code_logged = ""
        op_name = (req.operator_name or row["operator_name"]).strip()
        auth_ok = False

        if req_rep:
            rep = conn.execute(
                "SELECT * FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
                (ws, req_rep),
            ).fetchone()
            if not rep or not int(rep["is_active"] if rep["is_active"] is not None else 1):
                raise HTTPException(status_code=401, detail=f"Active technician {req_rep} not found")
            if rep["pin_hash"] and rep["pin_salt"]:
                auth_ok = hmac.compare_digest(_hash_pin(pin_val, rep["pin_salt"]), rep["pin_hash"])
                if auth_ok:
                    role = "TECHNICIAN"
                    rep_code_logged = req_rep
                    op_name = (req.operator_name or rep["full_name"]).strip()

        if not auth_ok:
            candidate_hash = _hash_pin(pin_val, row["pin_salt"])
            if not hmac.compare_digest(candidate_hash, row["pin_hash"]):
                raise HTTPException(status_code=401, detail="Invalid workspace or technician PIN")
            if req_rep:
                role = "TECHNICIAN"
                rep_code_logged = req_rep

        conn.execute("DELETE FROM field_sessions WHERE workspace_id = ? AND expires_at < ?", (ws, now))
        conn.execute(
            """
            INSERT INTO field_sessions
            (token_hash, workspace_id, operator_name, role, rep_code, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (token_hash, ws, op_name, role, rep_code_logged, now, exp),
        )
        conn.execute(
            "UPDATE field_workspaces SET updated_at = ? WHERE workspace_id = ?",
            (now, ws),
        )
        conn.commit()
    return {
        "authenticated": True,
        "workspace_id": ws,
        "company_name": row["company_name"],
        "operator_name": op_name,
        "role": role,
        "rep_code": rep_code_logged,
        "session_key": session_token,
    }


@router.post("/workspace/logout")
async def logout_field_workspace(
    workspace_id: str = Query(..., max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    if not ws.startswith("demo_") and x_algorise_key:
        tok_hash = _hash_token(x_algorise_key)
        with _connect() as conn:
            conn.execute(
                "DELETE FROM field_sessions WHERE workspace_id = ? AND token_hash = ?",
                (ws, tok_hash),
            )
            conn.execute(
                "UPDATE field_workspaces SET session_token_hash = '', updated_at = ? WHERE workspace_id = ? AND session_token_hash = ?",
                (datetime.now(timezone.utc).isoformat(), ws, tok_hash),
            )
            conn.commit()
    return {"logged_out": True, "workspace_id": ws}


@router.post("/workspace/change-pin")
async def change_workspace_pin(
    req: FieldChangePinRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    if ws.startswith("demo_"):
        raise HTTPException(status_code=400, detail="Cannot change PIN on shared demo sandbox")
    if auth.get("role") == "TECHNICIAN":
        raise HTTPException(status_code=403, detail="Only workspace owner/operator can rotate workspace master PIN")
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
    _require_non_tech(auth, "modify company branding and settings")
    if ws.startswith("demo_"):
        raise HTTPException(status_code=400, detail="Register a live workspace to save custom company branding")
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM field_workspaces WHERE workspace_id = ?", (ws,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Workspace not found")
        conn.execute(
            """
            UPDATE field_workspaces
            SET company_name=?, company_gstin=?, company_address=?, company_phone=?, company_upi_vpa=?, updated_at=?
            WHERE workspace_id=?
            """,
            (
                req.company_name.strip() if req.company_name is not None else row["company_name"],
                req.company_gstin.strip().upper() if req.company_gstin is not None else (row["company_gstin"] or ""),
                req.company_address.strip() if req.company_address is not None else (row["company_address"] or ""),
                req.company_phone.strip() if req.company_phone is not None else (row["company_phone"] or ""),
                req.company_upi_vpa.strip() if req.company_upi_vpa is not None else (row["company_upi_vpa"] or ""),
                now,
                ws,
            ),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT workspace_id, company_name, operator_name, company_gstin, company_address, company_phone, company_upi_vpa FROM field_workspaces WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
    return {"updated": True, "workspace": dict(updated)}


@router.get("/workspace/backup")
async def export_workspace_backup(
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key)
    _require_non_tech(auth, "export full workspace backup data")
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        ws_row = conn.execute(
            "SELECT workspace_id, company_name, operator_name, company_gstin, company_address, company_phone, company_upi_vpa, created_at, updated_at FROM field_workspaces WHERE workspace_id = ?",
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
    return {
        "schema_version": "field_crm_backup_v3",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "workspace_id": ws,
        "workspace": dict(ws_row) if ws_row else {"workspace_id": ws, "company_name": ws},
        "reps": reps,
        "complaints": complaints,
        "complaint_items": items,
        "complaint_history": history,
        "complaint_attachments": attachments,
        "service_products": products,
        "leads": leads,
        "attendance_pings": pings,
    }


# ---------------------------------------------------------------------------
# Unified Overview & Parts Catalog Endpoints
# ---------------------------------------------------------------------------


@router.get("/overview")
async def get_field_overview(
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        ws_row = conn.execute(
            "SELECT workspace_id, company_name, operator_name, company_gstin, company_address, company_phone, company_upi_vpa FROM field_workspaces WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
        reps = [
            {k: v for k, v in dict(r).items() if k not in ("pin_salt", "pin_hash")}
            for r in conn.execute(
                "SELECT * FROM field_reps WHERE workspace_id = ? ORDER BY rep_code ASC",
                (ws,),
            ).fetchall()
        ]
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

        service_products = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM field_service_products WHERE workspace_id = ? ORDER BY updated_at DESC",
                (ws,),
            ).fetchall()
        ]
        complaint_counts = _compute_complaint_counts(conn, ws)

    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    expiring_assets: List[Dict[str, Any]] = []
    for sp in service_products:
        days_left = _asset_expiry_bucket(str(sp.get("expiry_date") or ""), now_dt)
        sp["days_to_expiry"] = days_left
        if days_left is not None and days_left <= 30:
            expiring_assets.append(sp)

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
    csat_scores = [int(c["csat_score"]) for c in complaints if int(c.get("csat_score") or 0) > 0]
    csat_avg = round(sum(csat_scores) / len(csat_scores), 2) if csat_scores else 0.0

    ws_meta = (
        dict(ws_row)
        if ws_row
        else {
            "workspace_id": ws,
            "company_name": "Algorise FieldCRM Demo" if ws.startswith("demo_") else ws,
            "operator_name": "Ritesh Desai" if ws.startswith("demo_") else "Operator",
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
            "resolved_complaints": complaint_counts["RESOLVED"],
            "sla_at_risk_count": sla_at_risk,
            "quotation_pipeline_inr": str(quotation_pipeline.quantize(TWOPLACES, rounding=ROUND_HALF_UP)),
            "expiring_amc_count": len(expiring_assets),
            "csat_avg": csat_avg,
        },
        "complaint_counts": complaint_counts,
        "complaints": complaints,
        "service_products": service_products,
        "expiring_assets": expiring_assets,
        "reps": reps,
        "recent_pings": pings,
        "leads": leads,
    }


@router.get("/parts-catalog")
async def list_parts_catalog(
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Fetch spare parts from PeopleOS godown stock when present alongside FieldCRM defaults."""
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    parts: List[Dict[str, Any]] = []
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
                    parts.append(
                        {
                            "sku": r["sku"],
                            "item_name": r["item_name"],
                            "category": r["category"],
                            "unit": r["unit"],
                            "available_qty": r["current_qty"],
                            "unit_rate_inr": r["unit_cost_inr"],
                            "gst_pct": "18.00",
                            "source": "PeopleOS Godown",
                        }
                    )
    except Exception:
        pass

    if not parts:
        parts = [
            {"sku": "SP-FUSER-M428", "item_name": "HP M428 Fuser Assembly Kit", "category": "Spares", "unit": "Nos", "available_qty": "6.00", "unit_rate_inr": "2850.00", "gst_pct": "18.00", "source": "Service Bench"},
            {"sku": "SP-HDD-4TB", "item_name": "4TB Surveillance HDD SATA", "category": "CCTV", "unit": "Nos", "available_qty": "4.00", "unit_rate_inr": "7800.00", "gst_pct": "18.00", "source": "Service Bench"},
            {"sku": "SP-PSU-500W", "item_name": "500W OEM Server SMPS", "category": "IT Spares", "unit": "Nos", "available_qty": "5.00", "unit_rate_inr": "3300.00", "gst_pct": "18.00", "source": "Service Bench"},
            {"sku": "SVC-VISIT-STD", "item_name": "On-Site Engineer Visit & Diagnostics", "category": "Labor", "unit": "Job", "available_qty": "999", "unit_rate_inr": "500.00", "gst_pct": "18.00", "source": "Service Tariff"},
        ]
    return {"workspace_id": ws, "parts": parts}


@router.get("/customers")
async def list_unified_customers(
    workspace_id: str = Query("demo_field_team", max_length=64),
    q: str = Query("", max_length=100),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Unified Customer 360 directory aggregating complaints, assets, billed/paid totals, and GSTIN."""
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        cmps = conn.execute(
            "SELECT * FROM field_complaints WHERE workspace_id = ? AND COALESCE(archived_at, '') = '' ORDER BY updated_at DESC",
            (ws,),
        ).fetchall()
        assets = conn.execute(
            "SELECT * FROM field_service_products WHERE workspace_id = ?",
            (ws,),
        ).fetchall()

    directory: Dict[str, Dict[str, Any]] = {}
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
                "customer_address": c["customer_address"] or "",
                "city": c["city"] or "",
                "customer_gstin": c["customer_gstin"] or "",
                "total_tickets": 0,
                "open_tickets": 0,
                "assets_count": 0,
                "billed_inr": Decimal("0.00"),
                "paid_inr": Decimal("0.00"),
                "latest_ticket_no": c["ticket_no"],
                "latest_updated_at": c["updated_at"],
            },
        )
        entry["total_tickets"] += 1
        if c["status"] not in TERMINAL_COMPLAINT_STATUSES:
            entry["open_tickets"] += 1
        if not entry["customer_gstin"] and c["customer_gstin"]:
            entry["customer_gstin"] = c["customer_gstin"]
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
                "customer_address": a["site_address"] or "",
                "city": "",
                "customer_gstin": "",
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


@router.get("/reps/ta-da-summary")
async def get_reps_ta_da_summary(
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Per-technician travel distance and verified INR 8.50/km TA/DA reimbursement summary."""
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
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
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        sql = ["SELECT * FROM field_complaints WHERE workspace_id = ?"]
        params: List[Any] = [ws]
        if not include_archived:
            sql.append("AND COALESCE(archived_at, '') = ''")
        st_raw = status.strip().upper()
        if st_raw and st_raw != "ALL_COMPLAINS":
            st = _normalize_complaint_status(st_raw)
            sql.append("AND status = ?")
            params.append(st)
        pr = priority.strip().upper()
        if pr:
            sql.append("AND priority = ?")
            params.append(pr)
        rc = rep_code.strip().upper()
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
    actor = _safe_actor(req.actor_name, auth)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    imported: List[str] = []

    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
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
            sla_due = _compute_sla_due_at(prio, now_dt)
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
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    cid = complaint_id.strip().upper()
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        row = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Complaint not found")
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
    return {"workspace_id": ws, "complaint": dict(row), "items": items, "attachments": attachments, "history": history}


@router.post("/complaints")
async def create_field_complaint(
    req: FieldComplaintCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    actor = _safe_actor(req.actor_name, auth)
    st = _normalize_complaint_status(req.status)
    prio = req.priority.strip().upper()
    if prio not in VALID_PRIORITIES:
        raise HTTPException(status_code=400, detail=f"priority must be one of {VALID_PRIORITIES}")
    rc_cause = (req.root_cause or "").strip().upper()
    if rc_cause not in VALID_ROOT_CAUSES:
        raise HTTPException(status_code=400, detail=f"root_cause must be one of {VALID_ROOT_CAUSES}")

    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    sla_due = _compute_sla_due_at(prio, now_dt, req.sla_hours)
    cid = f"CMP-{uuid.uuid4().hex[:8].upper()}"
    tok = f"trk_{secrets.token_urlsafe(10)}"
    rc = req.assigned_rep_code.strip().upper()
    q_amt = str(Decimal(str(req.quotation_amount_inr)).quantize(TWOPLACES, rounding=ROUND_HALF_UP))
    pay_st = req.payment_status.strip().upper()
    if pay_st not in VALID_PAYMENT_STATUSES:
        raise HTTPException(status_code=400, detail=f"payment_status must be one of {VALID_PAYMENT_STATUSES}")
    pay_mode = req.payment_mode.strip().upper()
    if pay_mode not in VALID_PAYMENT_MODES:
        raise HTTPException(status_code=400, detail=f"payment_mode must be one of {VALID_PAYMENT_MODES}")
    paid_amt = str(_dec2(req.paid_amount_inr))
    res_at = now if st in TERMINAL_COMPLAINT_STATUSES else ""
    paused_at = now if st in PAUSED_COMPLAINT_STATUSES else ""

    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        dupes = _find_duplicate_complaints(
            conn, ws, req.customer_phone, req.serial_no, req.product_name
        )
        if dupes and req.strict_duplicate_check:
            raise HTTPException(
                status_code=409,
                detail=f"Open duplicate ticket {dupes[0]['ticket_no']} already exists for this customer/device",
            )

        rep_name = ""
        if rc:
            rep = conn.execute(
                "SELECT full_name FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
                (ws, rc),
            ).fetchone()
            rep_name = rep["full_name"] if rep else rc

        for attempt in range(4):
            try:
                conn.execute("BEGIN IMMEDIATE;")
                tno = _next_ticket_no(conn, ws)
                conn.execute(
                    """
                    INSERT INTO field_complaints
                    (complaint_id, workspace_id, ticket_no, customer_name, customer_phone, customer_address, city,
                     product_name, serial_no, issue_summary, status, priority, assigned_rep_code, assigned_rep_name,
                     quotation_amount_inr, vendor_or_courier, scheduled_at, sla_due_at, resolution_notes,
                     created_at, updated_at, resolved_at, tracking_token, root_cause, sla_paused_at, customer_lat, customer_lng,
                     customer_gstin, customer_state_code, payment_status, payment_mode, paid_amount_inr, payment_ref)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cid, ws, tno, req.customer_name.strip(), req.customer_phone.strip(),
                        req.customer_address.strip(), req.city.strip(), req.product_name.strip(),
                        req.serial_no.strip(), req.issue_summary.strip(), st, prio, rc, rep_name,
                        q_amt, req.vendor_or_courier.strip(), req.scheduled_at.strip(), sla_due,
                        req.resolution_notes.strip(), now, now, res_at, tok, rc_cause, paused_at,
                        req.customer_lat, req.customer_lng,
                        req.customer_gstin.strip().upper(), req.customer_state_code.strip() or "24",
                        pay_st, pay_mode, paid_amt, req.payment_ref.strip(),
                    ),
                )
                if req.items:
                    items_total = _insert_complaint_items(conn, ws, cid, req.items, now)
                    if Decimal(q_amt) == Decimal("0.00") and items_total > Decimal("0.00"):
                        conn.execute(
                            "UPDATE field_complaints SET quotation_amount_inr = ? WHERE complaint_id = ?",
                            (str(items_total), cid),
                        )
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
                        req.resolution_notes.strip() or f"Complaint logged under {st}",
                        now,
                    ),
                )
                conn.commit()
                break
            except sqlite3.IntegrityError:
                conn.rollback()
                if attempt == 3:
                    raise HTTPException(status_code=409, detail="Concurrent ticket collision; please retry")

        row = conn.execute("SELECT * FROM field_complaints WHERE complaint_id = ?", (cid,)).fetchone()
        counts = _compute_complaint_counts(conn, ws)
    return {
        "created": True,
        "complaint": dict(row),
        "complaint_counts": counts,
        "possible_duplicates": dupes,
    }


@router.patch("/complaints/{complaint_id}")
async def update_field_complaint(
    complaint_id: str,
    req: FieldComplaintUpdateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    actor = _safe_actor(req.actor_name, auth)
    cid = complaint_id.strip().upper()
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()

    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Complaint not found")
        _assert_ticket_access(auth, cur)

        old_status = str(cur["status"] or "")
        new_status = _normalize_complaint_status(req.status) if req.status is not None else old_status

        new_prio = str(cur["priority"] or "NORMAL")
        if req.priority is not None:
            cand_pr = req.priority.strip().upper()
            if cand_pr not in VALID_PRIORITIES:
                raise HTTPException(status_code=400, detail=f"priority must be one of {VALID_PRIORITIES}")
            new_prio = cand_pr

        new_root_cause = str(cur["root_cause"] or "")
        if req.root_cause is not None:
            cand_rc = req.root_cause.strip().upper()
            if cand_rc not in VALID_ROOT_CAUSES:
                raise HTTPException(status_code=400, detail=f"root_cause must be one of {VALID_ROOT_CAUSES}")
            new_root_cause = cand_rc

        rep_code = cur["assigned_rep_code"]
        rep_name = cur["assigned_rep_name"]
        if req.assigned_rep_code is not None:
            rep_code = req.assigned_rep_code.strip().upper()
            if rep_code:
                rep = conn.execute(
                    "SELECT full_name FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
                    (ws, rep_code),
                ).fetchone()
                rep_name = rep["full_name"] if rep else rep_code
            else:
                rep_name = ""

        q_amt = cur["quotation_amount_inr"]
        if req.quotation_amount_inr is not None:
            q_amt = str(Decimal(str(req.quotation_amount_inr)).quantize(TWOPLACES, rounding=ROUND_HALF_UP))

        res_at = cur["resolved_at"]
        if new_status in TERMINAL_COMPLAINT_STATUSES and not res_at:
            res_at = now
        elif new_status not in TERMINAL_COMPLAINT_STATUSES:
            res_at = ""

        paused_minutes = int(cur["sla_paused_minutes"] or 0)
        sla_paused_at = str(cur["sla_paused_at"] or "")
        sla_due_at = str(cur["sla_due_at"] or "")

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
            sla_paused_at = now

        if req.priority is not None and new_prio != cur["priority"] and new_status not in TERMINAL_COMPLAINT_STATUSES:
            created_dt = _parse_iso(str(cur["created_at"] or "")) or now_dt
            sla_due_at = _compute_sla_due_at(new_prio, created_dt, paused_minutes=paused_minutes)

        upd = {
            "customer_name": req.customer_name.strip() if req.customer_name is not None else cur["customer_name"],
            "customer_phone": req.customer_phone.strip() if req.customer_phone is not None else cur["customer_phone"],
            "customer_address": req.customer_address.strip() if req.customer_address is not None else cur["customer_address"],
            "city": req.city.strip() if req.city is not None else cur["city"],
            "product_name": req.product_name.strip() if req.product_name is not None else cur["product_name"],
            "serial_no": req.serial_no.strip() if req.serial_no is not None else cur["serial_no"],
            "issue_summary": req.issue_summary.strip() if req.issue_summary is not None else cur["issue_summary"],
            "vendor_or_courier": req.vendor_or_courier.strip() if req.vendor_or_courier is not None else cur["vendor_or_courier"],
            "scheduled_at": req.scheduled_at.strip() if req.scheduled_at is not None else cur["scheduled_at"],
            "resolution_notes": req.resolution_notes.strip() if req.resolution_notes is not None else cur["resolution_notes"],
            "signature_data": req.signature_data if req.signature_data is not None else cur["signature_data"],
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
            cand_pm = req.payment_mode.strip().upper()
            if cand_pm not in VALID_PAYMENT_MODES:
                raise HTTPException(status_code=400, detail=f"payment_mode must be one of {VALID_PAYMENT_MODES}")
            pay_mode = cand_pm
        paid_amt = str(_dec2(req.paid_amount_inr)) if req.paid_amount_inr is not None else (cur["paid_amount_inr"] or "0.00")

        conn.execute(
            """
            UPDATE field_complaints
            SET customer_name=?, customer_phone=?, customer_address=?, city=?,
                product_name=?, serial_no=?, issue_summary=?, status=?, priority=?,
                assigned_rep_code=?, assigned_rep_name=?, quotation_amount_inr=?,
                vendor_or_courier=?, scheduled_at=?, sla_due_at=?, sla_paused_at=?,
                sla_paused_minutes=?, resolution_notes=?, root_cause=?, signature_data=?,
                customer_lat=?, customer_lng=?, customer_gstin=?, customer_state_code=?,
                payment_status=?, payment_mode=?, paid_amount_inr=?, payment_ref=?,
                updated_at=?, resolved_at=?
            WHERE complaint_id=?
            """,
            (
                upd["customer_name"],
                upd["customer_phone"],
                upd["customer_address"],
                upd["city"],
                upd["product_name"],
                upd["serial_no"],
                upd["issue_summary"],
                new_status,
                new_prio,
                rep_code,
                rep_name,
                q_amt,
                upd["vendor_or_courier"],
                upd["scheduled_at"],
                sla_due_at,
                sla_paused_at,
                paused_minutes,
                upd["resolution_notes"],
                new_root_cause,
                upd["signature_data"],
                upd["customer_lat"],
                upd["customer_lng"],
                upd["customer_gstin"],
                upd["customer_state_code"],
                pay_st,
                pay_mode,
                paid_amt,
                upd["payment_ref"],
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
        conn.commit()
        row = conn.execute("SELECT * FROM field_complaints WHERE complaint_id = ?", (cid,)).fetchone()
        counts = _compute_complaint_counts(conn, ws)
    return {"updated": True, "complaint": dict(row), "complaint_counts": counts}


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
        conn.commit()
        counts = _compute_complaint_counts(conn, ws)
    return {"deleted": True, "hard_delete": hard_delete, "complaint_id": cid, "complaint_counts": counts}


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
        conn.commit()
        counts = _compute_complaint_counts(conn, ws)
    return {
        "merged": True,
        "source_complaint_id": src_id,
        "target_complaint_id": tgt["complaint_id"],
        "target_ticket_no": tgt["ticket_no"],
        "complaint_counts": counts,
    }


@router.put("/complaints/{complaint_id}/items")
async def replace_complaint_items(
    complaint_id: str,
    req: FieldComplaintItemsReplaceRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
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
        conn.execute("DELETE FROM field_complaint_items WHERE complaint_id = ? AND workspace_id = ?", (cid, ws))
        total = _insert_complaint_items(conn, ws, cid, req.items, now)
        if req.sync_quotation:
            conn.execute(
                "UPDATE field_complaints SET quotation_amount_inr = ?, updated_at = ? WHERE complaint_id = ?",
                (str(total), now, cid),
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
        conn.commit()
        items = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM field_complaint_items WHERE complaint_id = ? ORDER BY created_at ASC",
                (cid,),
            ).fetchall()
        ]
        comp = dict(conn.execute("SELECT * FROM field_complaints WHERE complaint_id = ?", (cid,)).fetchone())
    return {"updated": True, "total_inr": str(total), "items": items, "complaint": comp}


@router.delete("/complaints/{complaint_id}/items/{item_id}")
async def delete_complaint_item(
    complaint_id: str,
    item_id: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(workspace_id, x_algorise_key, write=True)
    cid = complaint_id.strip().upper()
    iid = item_id.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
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
    ws = await _authorize_workspace(workspace_id, x_algorise_key, write=True)
    cid = complaint_id.strip().upper()
    otp = f"{secrets.randbelow(9000) + 1000}"
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT 1 FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Complaint not found")
        conn.execute(
            "UPDATE field_complaints SET closure_otp = ?, updated_at = ? WHERE complaint_id = ?",
            (otp, now, cid),
        )
        conn.commit()
    return {"generated": True, "complaint_id": cid, "closure_otp": otp}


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
    if not req.data_url.startswith("data:image/"):
        raise HTTPException(status_code=400, detail="Only image/* base64 data URLs are supported")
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
            (att_id, ws, cid, tag, req.filename.strip() or "photo.jpg", req.data_url, actor, now),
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
    _require_non_tech(auth, "delete ticket photo evidence")
    cid = complaint_id.strip().upper()
    att_id = attachment_id.strip().upper()
    with _connect() as conn:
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
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    actor = _safe_actor(req.actor_name, auth)
    cid = complaint_id.strip().upper()
    action = req.event_action.strip().upper()
    if action not in ("CHECK_IN", "COMPLETE"):
        raise HTTPException(status_code=400, detail="event_action must be CHECK_IN or COMPLETE")
    now = datetime.now(timezone.utc).isoformat()

    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Complaint not found")
        _assert_ticket_access(auth, cur)

        rc = (req.rep_code or cur["assigned_rep_code"] or auth.get("rep_code") or "").strip().upper()
        ping_id = ""
        ping_obj: Optional[Dict[str, Any]] = None
        if req.lat is not None and req.lng is not None and rc:
            rep = conn.execute(
                "SELECT * FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
                (ws, rc),
            ).fetchone()
            if rep:
                lbl = req.location_label.strip() or f"{cur['ticket_no']} ({cur['customer_name']})"
                ping_id, _, ping_obj = _record_gps_ping_tx(
                    conn, ws, rep, "CLIENT_VISIT", req.lat, req.lng, req.accuracy_m, lbl, req.notes or f"{action} {cur['ticket_no']}", now
                )

        old_status = str(cur["status"] or "")
        if action == "CHECK_IN":
            next_status = "VISIT" if old_status in ("PENDING", "QUOTATION_GIVEN") else old_status
            conn.execute(
                """
                UPDATE field_complaints
                SET status = ?, checkin_at = ?, checkin_ping_id = ?, sla_paused_at = '', updated_at = ?
                WHERE complaint_id = ?
                """,
                (next_status, now, ping_id or cur["checkin_ping_id"], now, cid),
            )
            hist_note = f"Technician checked in on-site ({rc or actor})" + (f" [GPS {ping_obj['verification_status']}]" if ping_obj else "")
        else:
            expected_otp = str(cur["closure_otp"] or "").strip()
            if expected_otp and req.closure_otp.strip() != expected_otp:
                raise HTTPException(status_code=400, detail="Invalid 4-digit customer closure OTP")
            next_status = "RESOLVED"
            rc_cause = (req.root_cause if req.root_cause is not None else cur["root_cause"] or "").strip().upper()
            if rc_cause not in VALID_ROOT_CAUSES:
                raise HTTPException(status_code=400, detail=f"root_cause must be one of {VALID_ROOT_CAUSES}")
            sig = req.signature_data if req.signature_data is not None else cur["signature_data"]
            res_notes = req.resolution_notes.strip() if req.resolution_notes is not None else cur["resolution_notes"]
            pay_st = str(cur["payment_status"] or "UNPAID")
            if req.payment_status is not None:
                cand_ps = req.payment_status.strip().upper()
                if cand_ps not in VALID_PAYMENT_STATUSES:
                    raise HTTPException(status_code=400, detail=f"payment_status must be one of {VALID_PAYMENT_STATUSES}")
                pay_st = cand_ps
            pay_mode = str(cur["payment_mode"] or "")
            if req.payment_mode is not None:
                cand_pm = req.payment_mode.strip().upper()
                if cand_pm not in VALID_PAYMENT_MODES:
                    raise HTTPException(status_code=400, detail=f"payment_mode must be one of {VALID_PAYMENT_MODES}")
                pay_mode = cand_pm
            paid_amt = str(_dec2(req.paid_amount_inr)) if req.paid_amount_inr is not None else (cur["paid_amount_inr"] or "0.00")
            pay_ref = req.payment_ref.strip() if req.payment_ref is not None else (cur["payment_ref"] or "")
            stock_ded = int(cur["stock_deducted"] or 0)
            stock_res = None
            if req.deduct_stock and stock_ded == 0:
                items_rows = conn.execute(
                    "SELECT * FROM field_complaint_items WHERE complaint_id = ? AND workspace_id = ?",
                    (cid, ws),
                ).fetchall()
                stock_res = _deduct_items_from_hrms_stock(ws, cur["ticket_no"], items_rows)
                stock_ded = 1
            conn.execute(
                """
                UPDATE field_complaints
                SET status = 'RESOLVED', checkout_at = ?, checkout_ping_id = ?, resolved_at = ?,
                    sla_paused_at = '', root_cause = ?, signature_data = ?, resolution_notes = ?,
                    payment_status = ?, payment_mode = ?, paid_amount_inr = ?, payment_ref = ?,
                    stock_deducted = ?, updated_at = ?
                WHERE complaint_id = ?
                """,
                (now, ping_id or cur["checkout_ping_id"], now, rc_cause, sig, res_notes, pay_st, pay_mode, paid_amt, pay_ref, stock_ded, now, cid),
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
        conn.commit()
        comp = dict(conn.execute("SELECT * FROM field_complaints WHERE complaint_id = ?", (cid,)).fetchone())
        counts = _compute_complaint_counts(conn, ws)
    out = {"recorded": True, "action": action, "ping": ping_obj, "complaint": comp, "complaint_counts": counts}
    if action == "COMPLETE" and locals().get("stock_res") is not None:
        out["stock_sync"] = stock_res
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
        invoice_items.append(
            {
                "item_name": f"Service & Repair: {cur['product_name']} ({cur['ticket_no']})",
                "qty": 1,
                "rate": q_amt,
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
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    v_obj = res.get("voucher") or res
    v_id = str(v_obj.get("voucher_id") or "")
    v_num = str(v_obj.get("voucher_no") or v_no)
    with _connect() as conn:
        conn.execute(
            "UPDATE field_complaints SET books_voucher_id = ?, books_voucher_no = ?, updated_at = ? WHERE complaint_id = ?",
            (v_id, v_num, now, cid),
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
                f"Posted BooksOS GST Sales Invoice {v_num}",
                now,
            ),
        )
        conn.commit()
    return {
        "pushed": True,
        "books_company_id": target_books_cid,
        "voucher_id": v_id,
        "voucher_no": v_num,
        "gross_total": str(res.get("gross_total") or v_obj.get("total_amount") or ""),
    }


@router.get("/complaints/{complaint_id}/history")
async def get_complaint_history(
    complaint_id: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    cid = complaint_id.strip().upper()
    with _connect() as conn:
        exists = conn.execute(
            "SELECT 1 FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="Complaint not found")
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
            "SELECT company_name, company_gstin, company_address, company_phone, company_upi_vpa FROM field_workspaces WHERE workspace_id = ?",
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
    return {
        "ticket_no": row["ticket_no"],
        "company_name": ws_row["company_name"] if ws_row else "Algorise FieldCRM Service Desk",
        "company_phone": (ws_row["company_phone"] or "") if ws_row else "",
        "company_upi_vpa": (ws_row["company_upi_vpa"] or "") if ws_row else "",
        "customer_name": row["customer_name"],
        "customer_phone_masked": ph_masked,
        "requires_phone_verification": bool(len(ph_norm) >= 4),
        "city": row["city"],
        "product_name": row["product_name"],
        "serial_no": row["serial_no"],
        "issue_summary": row["issue_summary"],
        "status": row["status"],
        "priority": row["priority"],
        "assigned_rep_name": row["assigned_rep_name"] or "Service Desk Queue",
        "scheduled_at": row["scheduled_at"],
        "sla_due_at": row["sla_due_at"],
        "quotation_amount_inr": row["quotation_amount_inr"],
        "payment_status": row["payment_status"] or "UNPAID",
        "paid_amount_inr": row["paid_amount_inr"] or "0.00",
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
    supplied = (phone_last4 or "").strip()
    if not supplied:
        return
    ph_norm = _normalize_phone_digits(str(row["customer_phone"] or ""))
    if not ph_norm or supplied[-4:] != ph_norm[-4:]:
        raise HTTPException(status_code=403, detail="Last 4 digits do not match registered customer mobile")


@router.post("/public/track/{tracking_token}/approve-quote")
async def public_approve_complaint_quote(
    tracking_token: str,
    req: FieldPublicQuoteApprovalRequest,
) -> Dict[str, Any]:
    tok = tracking_token.strip()
    act = req.action.strip().upper()
    if act not in ("APPROVE", "DECLINE"):
        raise HTTPException(status_code=400, detail="action must be APPROVE or DECLINE")
    now = datetime.now(timezone.utc).isoformat()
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
        if act == "APPROVE":
            new_st = "IN_SERVICE" if old_st in ("QUOTATION_GIVEN", "PENDING") else old_st
            conn.execute(
                "UPDATE field_complaints SET status = ?, quote_approved_at = ?, quote_approved_by = ?, updated_at = ? WHERE complaint_id = ?",
                (new_st, now, signer, now, row["complaint_id"]),
            )
            note = f"Customer approved quote INR {row['quotation_amount_inr']} online ({signer})"
        else:
            new_st = "CANCELED" if old_st == "QUOTATION_GIVEN" else old_st
            conn.execute(
                "UPDATE field_complaints SET status = ?, quote_approved_by = ?, updated_at = ? WHERE complaint_id = ?",
                (new_st, f"DECLINED:{signer}", now, row["complaint_id"]),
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


@router.post("/service-products")
async def create_service_product(
    req: FieldServiceProductCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(req.workspace_id, x_algorise_key, write=True)
    amc = req.amc_status.strip().upper()
    if amc not in VALID_AMC_STATUSES:
        raise HTTPException(status_code=400, detail=f"amc_status must be one of {VALID_AMC_STATUSES}")
    now = datetime.now(timezone.utc).isoformat()
    aid = f"AST-{uuid.uuid4().hex[:8].upper()}"
    val_str = str(_dec2(req.amc_value_inr))
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        conn.execute(
            """
            INSERT INTO field_service_products
            (asset_id, workspace_id, customer_name, customer_phone, product_name, brand_model, serial_no, amc_status, expiry_date, site_address, amc_value_inr, notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                aid,
                ws,
                req.customer_name.strip(),
                req.customer_phone.strip(),
                req.product_name.strip(),
                req.brand_model.strip(),
                req.serial_no.strip(),
                amc,
                req.expiry_date.strip(),
                req.site_address.strip(),
                val_str,
                req.notes.strip(),
                now,
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM field_service_products WHERE asset_id = ?", (aid,)).fetchone()
    return {"created": True, "service_product": dict(row)}


@router.patch("/service-products/{asset_id}")
async def update_service_product(
    asset_id: str,
    req: FieldServiceProductUpdateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(req.workspace_id, x_algorise_key, write=True)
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
        val_str = str(_dec2(req.amc_value_inr)) if req.amc_value_inr is not None else cur["amc_value_inr"]
        conn.execute(
            """
            UPDATE field_service_products
            SET customer_name=?, customer_phone=?, product_name=?, brand_model=?, serial_no=?,
                amc_status=?, expiry_date=?, site_address=?, amc_value_inr=?, notes=?, updated_at=?
            WHERE asset_id=?
            """,
            (
                req.customer_name.strip() if req.customer_name is not None else cur["customer_name"],
                req.customer_phone.strip() if req.customer_phone is not None else cur["customer_phone"],
                req.product_name.strip() if req.product_name is not None else cur["product_name"],
                req.brand_model.strip() if req.brand_model is not None else cur["brand_model"],
                req.serial_no.strip() if req.serial_no is not None else cur["serial_no"],
                amc,
                req.expiry_date.strip() if req.expiry_date is not None else cur["expiry_date"],
                req.site_address.strip() if req.site_address is not None else cur["site_address"],
                val_str,
                req.notes.strip() if req.notes is not None else cur["notes"],
                now,
                aid,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM field_service_products WHERE asset_id = ?", (aid,)).fetchone()
    return {"updated": True, "service_product": dict(row)}


@router.delete("/service-products/{asset_id}")
async def delete_service_product(
    asset_id: str,
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "delete AMC or service product assets")
    aid = asset_id.strip().upper()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT 1 FROM field_service_products WHERE asset_id = ? AND workspace_id = ?",
            (aid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Service product asset not found")
        conn.execute("DELETE FROM field_service_products WHERE asset_id = ?", (aid,))
        conn.commit()
    return {"deleted": True, "asset_id": aid}


# ---------------------------------------------------------------------------
# Field Representatives, GPS Attendance & B2B Pipeline Endpoints
# ---------------------------------------------------------------------------


@router.post("/reps")
async def create_field_rep(
    req: FieldRepCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws, auth = await _resolve_auth(req.workspace_id, x_algorise_key, write=True)
    _require_non_tech(auth, "add field representatives")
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
    if str(auth.get("role") or "").upper() == "TECHNICIAN":
        caller_rep = str(auth.get("rep_code") or "").strip().upper()
        mutating_admin = any(x is not None for x in (req.full_name, req.role_title, req.territory, req.is_active, req.pin))
        if code != caller_rep or mutating_admin:
            raise HTTPException(status_code=403, detail="Technician can only toggle own duty status")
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
    _require_non_tech(auth, "delete field representatives")
    code = rep_code.strip().upper()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT rep_id FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
            (ws, code),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail=f"Field rep {code} not found")
        conn.execute("DELETE FROM field_reps WHERE rep_id = ?", (cur["rep_id"],))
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
) -> Dict[str, Any]:
    ws = await _authorize_workspace(req.workspace_id, x_algorise_key, write=True)
    ev = req.event_type.strip().upper()
    if ev not in VALID_EVENTS:
        raise HTTPException(status_code=400, detail=f"event_type must be one of {VALID_EVENTS}")
    code = req.rep_code.strip().upper()
    now = datetime.now(timezone.utc).isoformat()

    with _connect() as conn:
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
        conn.commit()
    return {"recorded": True, "duty_status": new_duty, "ping": ping_dict}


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
