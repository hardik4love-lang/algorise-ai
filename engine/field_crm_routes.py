"""
Algorise FieldCRM — Live Employee GPS Attendance, Territory Check-Ins,
Enterprise Service & Complaint Hub (14-Status Lifecycle) & B2B Lead Pipeline API.

Mounted onto engine.main at /api/v1/field/* with SQLite WAL persistence
(respecting ALGORISE_DATA_DIR for Render persistent disks).
Zero third-party map SDK secrets are ever stored or exposed.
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
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from engine.logging import get_logger
from engine.security import verify_api_key

logger = get_logger("algorise.field_crm")
router = APIRouter(prefix="/api/v1/field", tags=["FieldCRM & Live Location"])

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("ALGORISE_DATA_DIR", str(ROOT_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
FIELD_DB_PATH = DATA_DIR / "field_crm.db"

TWOPLACES = Decimal("0.01")
WORKSPACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{2,64}$")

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
VALID_PRIORITIES = ("CRITICAL", "HIGH", "NORMAL", "LOW")
PRIORITY_SLA_HOURS = {"CRITICAL": 4, "HIGH": 12, "NORMAL": 24, "LOW": 48}
VALID_AMC_STATUSES = ("ACTIVE_AMC", "IN_WARRANTY", "OUT_OF_WARRANTY", "EXPIRED")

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


def _connect() -> sqlite3.Connection:
    FIELD_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(FIELD_DB_PATH), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


def _init_field_db() -> None:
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

            CREATE TABLE IF NOT EXISTS field_reps (
                rep_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                rep_code TEXT NOT NULL,
                full_name TEXT NOT NULL,
                role_title TEXT NOT NULL,
                territory TEXT NOT NULL,
                duty_status TEXT NOT NULL DEFAULT 'OFF_DUTY',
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
                UNIQUE(workspace_id, ticket_no)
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
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_field_complaints_ws_status
                ON field_complaints(workspace_id, status);
            CREATE INDEX IF NOT EXISTS idx_field_history_cid
                ON field_complaint_history(complaint_id, created_at);
            """
        )
        for col_sql in (
            "ALTER TABLE field_attendance_pings ADD COLUMN speed_kmh REAL NOT NULL DEFAULT 0.0",
            "ALTER TABLE field_attendance_pings ADD COLUMN verification_status TEXT NOT NULL DEFAULT 'VERIFIED_GPS'",
        ):
            try:
                conn.execute(col_sql)
            except sqlite3.OperationalError:
                pass


_init_field_db()


async def _authorize_workspace(workspace_id: str, api_key: str) -> str:
    ws = _validate_workspace_id(workspace_id)
    if ws.startswith("demo_"):
        return ws
    if not api_key:
        raise HTTPException(
            status_code=401,
            detail="X-Algorise-Key required for production FieldCRM workspaces",
        )
    # Check workspace-scoped session token first (strict multi-tenant isolation)
    token_hash = _hash_token(api_key)
    with _connect() as conn:
        row = conn.execute(
            "SELECT session_token_hash FROM field_workspaces WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
    if row and row["session_token_hash"] and hmac.compare_digest(row["session_token_hash"], token_hash):
        return ws
    # Fallback to global platform API key
    valid, _ = await verify_api_key(api_key)
    if not valid:
        raise HTTPException(status_code=401, detail="Invalid X-Algorise-Key or expired workspace session")
    return ws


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
            ("REP-01", "Aarav Shah", "Senior Field Engineer", "Surat Ring Road & Textile Belt", "ON_DUTY", 21.1862, 72.8388, "Ring Road Millennium Market"),
            ("REP-02", "Neha Kulkarni", "Service Specialist", "Mumbai South / BKC", "ON_DUTY", 19.0653, 72.8682, "BKC Commercial Enclave"),
            ("REP-03", "Vikram Joshi", "Regional Field Executive", "Ahmedabad C.G. Road", "ON_DUTY", 23.0285, 72.5594, "Navrangpura Hub"),
            ("REP-04", "Priya Nair", "Installation Engineer", "Pune Baner Corridor", "OFF_DUTY", 18.5590, 73.7868, "Baner High Street"),
        ]
        for code, name, role, terr, duty, lat, lng, lbl in reps:
            rep_id = f"rep_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """
                INSERT INTO field_reps
                (rep_id, workspace_id, rep_code, full_name, role_title, territory, duty_status, last_lat, last_lng, last_accuracy_m, last_label, last_ping_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 10.0, ?, ?, ?)
                """,
                (rep_id, workspace_id, code, name, role, terr, duty, lat, lng, lbl, now, now),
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
        leads = [
            ("Navkar Synthetics Pvt Ltd", "Textile Manufacturing", "Surat", "240000.00", "REP-01", "Aarav Shah", "PROPOSAL_SENT", "Close BooksOS + HRMS 120-staff bundle"),
            ("Mahalaxmi Realty Group", "Real Estate", "Mumbai", "360000.00", "REP-02", "Neha Kulkarni", "VISIT_SCHEDULED", "Site GPS demo with 18 brokers"),
            ("Saurashtra Agro Exports", "Distribution & B2B", "Ahmedabad", "145000.00", "REP-03", "Vikram Joshi", "QUALIFIED", "Share Tally Port 9000 bridge checklist"),
            ("Aurelia Boutique Studio", "Retail & Meta Leads", "Surat", "95000.00", "REP-01", "Aarav Shah", "WON", "Meta Comment Shield + WA catalog live"),
        ]
        for comp, sec, city, val, rc, rn, stg, act in leads:
            conn.execute(
                """
                INSERT INTO field_leads
                (lead_id, workspace_id, company_or_name, sector, city, estimated_value_inr, assigned_rep_code, assigned_rep_name, stage, next_action, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (f"LD-{uuid.uuid4().hex[:8].upper()}", workspace_id, comp, sec, city, val, rc, rn, stg, act, now, now),
            )

    has_complaints = conn.execute(
        "SELECT 1 FROM field_complaints WHERE workspace_id = ? LIMIT 1",
        (workspace_id,),
    ).fetchone()
    if not has_complaints:
        due_2h = (now_dt + timedelta(hours=2)).isoformat()
        due_6h = (now_dt + timedelta(hours=6)).isoformat()
        due_24h = (now_dt + timedelta(hours=24)).isoformat()
        overdue = (now_dt - timedelta(hours=1)).isoformat()
        sample_complaints = [
            ("TKT-1001", "Patel Diagnostics Center", "+919825011220", "402 Medical Plaza, Ring Road", "Surat", "HP LaserJet Pro MFP M428fdw", "SN-HP-99421", "Paper jam sensor & fuser heating alert", "VISIT", "CRITICAL", "REP-01", "Aarav Shah", "0.00", "", "Today 16:30", due_2h, ""),
            ("TKT-1002", "Navkar Synthetics Pvt Ltd", "+919825122334", "Plot 18, Sachin GIDC", "Surat", "Zebra ZT411 Barcode Printer", "SN-ZB-31088", "Thermal printhead calibration drift on shift B", "VISIT", "HIGH", "REP-01", "Aarav Shah", "0.00", "", "Today 17:45", due_6h, ""),
            ("TKT-1003", "Riddhi Siddhi Jewels", "+919820044551", "210 Opera House, Charni Road", "Mumbai", "Hikvision 16-Ch NVR Server", "SN-HK-77410", "RAID disk bay #2 smart failure alarm", "PENDING", "CRITICAL", "REP-02", "Neha Kulkarni", "8500.00", "Awaiting 4TB Surveillance HDD", "Pending Stock", overdue, "Backup mirrored to secondary bay"),
            ("TKT-1004", "Mehta Textile Exports", "+919898033412", "Millennium Market Gate 3", "Surat", "Dell OptiPlex 7010 Tally Terminal", "SN-DL-55209", "PSU voltage drop & intermittent BIOS reset", "IN_SERVICE", "HIGH", "REP-01", "Aarav Shah", "3400.00", "In-House Workbench #2", "Bench Active", due_6h, "Testing replacement SMPS under load"),
            ("TKT-1005", "Shreeji Packaging Solutions", "+919879511900", "Navrangpura Commercial Hub", "Ahmedabad", "Epson L15150 A3 Tank Printer", "SN-EP-66120", "Main logic board error 0x97 sent to OEM", "OUTSIDE_REPAIR", "NORMAL", "REP-03", "Vikram Joshi", "6200.00", "Epson Authorized Service Hub", "Challan #OR-209", due_24h, "Dispatched with RMA form"),
            ("TKT-1006", "Kaveri Silks LLP", "+919824199011", "Udhna Magdalla Road", "Surat", "APC Smart-UPS 3kVA Online", "SN-AP-11890", "Battery bank replacement & AVR board quote", "QUOTATION_GIVEN", "HIGH", "REP-01", "Aarav Shah", "14800.00", "Quote #QT-884 Sent", "Awaiting PO", due_24h, "Customer reviewing 12x 9Ah Exide pack quote"),
            ("TKT-1007", "Apollo Care Pharmacy", "+919821177882", "Bandra West Link Road", "Mumbai", "Biometric Face Kiosk Pro", "SN-ZK-44102", "New branch entry gate biometric deployment", "NEW_INSTALLATION", "NORMAL", "REP-02", "Neha Kulkarni", "18500.00", "Site Cable Ready", "Mon 10:00 AM", due_24h, "CAT6 PoE switch verified"),
            ("TKT-1008", "Mahalaxmi Realty Group", "+919819055610", "BKC Tower B, Floor 9", "Mumbai", "Lenovo ThinkPad X1 Carbon", "SN-LN-90231", "Cloud ERP VPN & Tally Port 9000 sync", "TROUBLESHOOT_ONLINE", "NORMAL", "REP-02", "Neha Kulkarni", "500.00", "AnyDesk ID 482-910-334", "Remote Queue", due_6h, "Scheduled remote screen share"),
            ("TKT-1009", "Saurashtra Agro Exports", "+919825488710", "C.G. Road, Block 4", "Ahmedabad", "Tally Server Workstation", "SN-AS-30911", "SSD thermal throttling during GST audit", "OFFLINE_TROUBLESHOOT", "NORMAL", "REP-03", "Vikram Joshi", "2200.00", "Workshop Bay 1", "In Diagnostics", due_24h, "Running memtest and NVMe health check"),
            ("TKT-1010", "Aurelia Boutique Studio", "+919825811230", "Piplod Main Road", "Surat", "POS Thermal Receipt Printer", "SN-TV-71204", "Ready after cutter gear lubrication & test", "DELIVERY", "NORMAL", "REP-01", "Aarav Shah", "950.00", "Local Rider: Suresh", "Today 18:30", due_6h, "QC passed 50-receipt stress test"),
            ("TKT-1011", "Vardhman Diamond Polishing", "+919879144512", "Varachha Mini Bazar", "Surat", "Industrial UPS Inverter 5kVA", "SN-LU-20411", "Defective inverter unit pickup from factory", "PICKUP", "HIGH", "REP-01", "Aarav Shah", "0.00", "Van GJ-05-CRM-11", "Tomorrow 09:30", due_24h, "Customer confirmed gate pass"),
            ("TKT-1012", "Harmony Dental Clinic", "+919820733901", "Baner High Street", "Pune", "Wi-Fi 6 Mesh Gateway", "SN-TP-88012", "DOA router swapped under advance replacement", "REPLACEMENT", "HIGH", "REP-04", "Priya Nair", "0.00", "Swap Serial SN-TP-88999", "Ready for Swap", due_24h, "OEM DOA approval attached"),
            ("TKT-1013", "Shanti Textiles & Sarees", "+919825066318", "Textile Market Wing A", "Surat", "CCTV 8-Ch Dome Kit", "SN-CP-19044", "Annual preventive health check completed", "RESOLVED", "LOW", "REP-01", "Aarav Shah", "2500.00", "Signed Job Sheet", "Completed", due_24h, "All 8 cameras cleaned, IR verified"),
            ("TKT-1014", "Global Logistics Hub", "+919898211044", "Hazira Port Road", "Surat", "Barcode Handheld Scanner", "SN-HN-55010", "Duplicate ticket raised by branch clerk", "CANCELED", "LOW", "REP-03", "Vikram Joshi", "0.00", "", "Closed", due_24h, "Merged with master AMC ticket"),
            ("TKT-1015", "Zenith Diagnostic Labs", "+919820411988", "Andheri East MIDC", "Mumbai", "Server Rack 2kVA UPS", "SN-AP-77210", "Quarterly AMC battery load test inspection", "SERVICE_PRODUCT", "NORMAL", "REP-02", "Neha Kulkarni", "0.00", "AMC #AMC-2026-09", "Scheduled", due_24h, "Annual Maintenance Contract active"),
        ]
        for row in sample_complaints:
            tno, cname, phone, addr, city, prod, ser, issue, stg, prio, rc, rn, qamt, vend, sched, sla, notes = row
            cid = f"CMP-{uuid.uuid4().hex[:8].upper()}"
            res_at = now if stg in TERMINAL_COMPLAINT_STATUSES else ""
            conn.execute(
                """
                INSERT INTO field_complaints
                (complaint_id, workspace_id, ticket_no, customer_name, customer_phone, customer_address, city,
                 product_name, serial_no, issue_summary, status, priority, assigned_rep_code, assigned_rep_name,
                 quotation_amount_inr, vendor_or_courier, scheduled_at, sla_due_at, resolution_notes,
                 created_at, updated_at, resolved_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (cid, workspace_id, tno, cname, phone, addr, city, prod, ser, issue, stg, prio, rc, rn, qamt, vend, sched, sla, notes, now, now, res_at),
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
        assets = [
            ("Patel Diagnostics Center", "+919825011220", "HP LaserJet Pro MFP M428fdw", "HP M428fdw", "SN-HP-99421", "ACTIVE_AMC", "2027-06-30", "Comprehensive toner & fuser AMC"),
            ("Zenith Diagnostic Labs", "+919820411988", "Server Rack 2kVA UPS", "APC Smart-UPS 2200", "SN-AP-77210", "ACTIVE_AMC", "2027-03-31", "Quarterly battery check contract"),
            ("Apollo Care Pharmacy", "+919821177882", "Biometric Face Kiosk Pro", "Algorise Sentinel K2", "SN-ZK-44102", "IN_WARRANTY", "2027-12-12", "1-year factory installation warranty"),
        ]
        for cname, phone, pname, model, ser, amc, exp, notes in assets:
            conn.execute(
                """
                INSERT INTO field_service_products
                (asset_id, workspace_id, customer_name, customer_phone, product_name, brand_model, serial_no, amc_status, expiry_date, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (f"AST-{uuid.uuid4().hex[:8].upper()}", workspace_id, cname, phone, pname, model, ser, amc, exp, notes, now, now),
            )

    conn.commit()


def _compute_complaint_counts(conn: sqlite3.Connection, workspace_id: str) -> Dict[str, int]:
    rows = conn.execute(
        "SELECT status, COUNT(*) AS cnt FROM field_complaints WHERE workspace_id = ? GROUP BY status",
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


class FieldRepCreateRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    rep_code: str = Field(..., min_length=2, max_length=24)
    full_name: str = Field(..., min_length=2, max_length=120)
    role_title: str = Field("Field Executive", max_length=80)
    territory: str = Field(..., min_length=2, max_length=100)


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
    stage: str = Field(..., max_length=32)
    next_action: Optional[str] = Field(default=None, max_length=240)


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
    actor_name: str = Field("Desk Operator", max_length=80)
    history_note: Optional[str] = Field(default=None, max_length=300)


class FieldServiceProductCreateRequest(BaseModel):
    workspace_id: str = Field("demo_field_team", min_length=2, max_length=64)
    customer_name: str = Field(..., min_length=2, max_length=140)
    customer_phone: str = Field("", max_length=32)
    product_name: str = Field(..., min_length=2, max_length=140)
    brand_model: str = Field("", max_length=100)
    serial_no: str = Field(..., min_length=2, max_length=80)
    amc_status: str = Field("IN_WARRANTY", max_length=32)
    expiry_date: str = Field("", max_length=32)
    notes: str = Field("", max_length=300)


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
# Workspace Auth Endpoints (Self-Service Live Go-Live)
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
    now = datetime.now(timezone.utc).isoformat()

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
            (ws, req.company_name.strip(), req.operator_name.strip(), salt_hex, pin_hash, token_hash, now, now),
        )
        conn.commit()
    return {
        "registered": True,
        "workspace_id": ws,
        "company_name": req.company_name.strip(),
        "operator_name": req.operator_name.strip(),
        "session_key": session_token,
    }


@router.post("/workspace/login")
async def login_field_workspace(req: FieldWorkspaceLoginRequest) -> Dict[str, Any]:
    ws = _validate_workspace_id(req.workspace_id)
    if ws.lower().startswith("demo_"):
        return {
            "authenticated": True,
            "workspace_id": ws,
            "company_name": "Algorise FieldCRM Demo",
            "operator_name": (req.operator_name or "Ritesh Desai").strip(),
            "session_key": "",
        }
    now = datetime.now(timezone.utc).isoformat()
    session_token = f"fld_{secrets.token_urlsafe(24)}"
    token_hash = _hash_token(session_token)
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM field_workspaces WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Workspace '{ws}' not found")
        candidate_hash = _hash_pin(req.pin.strip(), row["pin_salt"])
        if not hmac.compare_digest(candidate_hash, row["pin_hash"]):
            raise HTTPException(status_code=401, detail="Invalid workspace PIN")
        op_name = (req.operator_name or row["operator_name"]).strip()
        conn.execute(
            "UPDATE field_workspaces SET operator_name = ?, session_token_hash = ?, updated_at = ? WHERE workspace_id = ?",
            (op_name, token_hash, now, ws),
        )
        conn.commit()
    return {
        "authenticated": True,
        "workspace_id": ws,
        "company_name": row["company_name"],
        "operator_name": op_name,
        "session_key": session_token,
    }


@router.post("/workspace/logout")
async def logout_field_workspace(
    workspace_id: str = Query(..., max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    if not ws.startswith("demo_"):
        with _connect() as conn:
            conn.execute(
                "UPDATE field_workspaces SET session_token_hash = '', updated_at = ? WHERE workspace_id = ?",
                (datetime.now(timezone.utc).isoformat(), ws),
            )
            conn.commit()
    return {"logged_out": True, "workspace_id": ws}


# ---------------------------------------------------------------------------
# Unified Overview Endpoint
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
            "SELECT workspace_id, company_name, operator_name FROM field_workspaces WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
        reps = [
            dict(r)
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
                "SELECT * FROM field_complaints WHERE workspace_id = ? ORDER BY updated_at DESC",
                (ws,),
            ).fetchall()
        ]
        service_products = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM field_service_products WHERE workspace_id = ? ORDER BY updated_at DESC",
                (ws,),
            ).fetchall()
        ]
        complaint_counts = _compute_complaint_counts(conn, ws)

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

    now_iso = datetime.now(timezone.utc).isoformat()
    open_complaints = sum(1 for c in complaints if c["status"] not in TERMINAL_COMPLAINT_STATUSES)
    sla_at_risk = sum(
        1
        for c in complaints
        if c["status"] not in TERMINAL_COMPLAINT_STATUSES and c.get("sla_due_at") and c["sla_due_at"] < now_iso
    )
    quotation_pipeline = sum(
        (Decimal(str(c.get("quotation_amount_inr") or "0")) for c in complaints if c["status"] not in TERMINAL_COMPLAINT_STATUSES),
        Decimal("0.00"),
    )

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
        },
        "complaint_counts": complaint_counts,
        "complaints": complaints,
        "service_products": service_products,
        "reps": reps,
        "recent_pings": pings,
        "leads": leads,
    }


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
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        sql = ["SELECT * FROM field_complaints WHERE workspace_id = ?"]
        params: List[Any] = [ws]
        st = status.strip().upper()
        if st and st != "ALL_COMPLAINS":
            if st not in VALID_COMPLAINT_STATUSES:
                raise HTTPException(status_code=400, detail=f"status must be one of {VALID_COMPLAINT_STATUSES}")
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
    return {"workspace_id": ws, "complaint_counts": counts, "complaints": rows}


@router.post("/complaints")
async def create_field_complaint(
    req: FieldComplaintCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(req.workspace_id, x_algorise_key)
    st = req.status.strip().upper()
    if st not in VALID_COMPLAINT_STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of {VALID_COMPLAINT_STATUSES}")
    prio = req.priority.strip().upper()
    if prio not in VALID_PRIORITIES:
        raise HTTPException(status_code=400, detail=f"priority must be one of {VALID_PRIORITIES}")

    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    sla_hrs = req.sla_hours or PRIORITY_SLA_HOURS.get(prio, 24)
    sla_due = (now_dt + timedelta(hours=sla_hrs)).isoformat()
    cid = f"CMP-{uuid.uuid4().hex[:8].upper()}"
    rc = req.assigned_rep_code.strip().upper()
    q_amt = str(Decimal(str(req.quotation_amount_inr)).quantize(TWOPLACES, rounding=ROUND_HALF_UP))
    res_at = now if st in TERMINAL_COMPLAINT_STATUSES else ""

    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        tno = _next_ticket_no(conn, ws)
        rep_name = ""
        if rc:
            rep = conn.execute(
                "SELECT full_name FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
                (ws, rc),
            ).fetchone()
            rep_name = rep["full_name"] if rep else rc
        conn.execute(
            """
            INSERT INTO field_complaints
            (complaint_id, workspace_id, ticket_no, customer_name, customer_phone, customer_address, city,
             product_name, serial_no, issue_summary, status, priority, assigned_rep_code, assigned_rep_name,
             quotation_amount_inr, vendor_or_courier, scheduled_at, sla_due_at, resolution_notes,
             created_at, updated_at, resolved_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cid,
                ws,
                tno,
                req.customer_name.strip(),
                req.customer_phone.strip(),
                req.customer_address.strip(),
                req.city.strip(),
                req.product_name.strip(),
                req.serial_no.strip(),
                req.issue_summary.strip(),
                st,
                prio,
                rc,
                rep_name,
                q_amt,
                req.vendor_or_courier.strip(),
                req.scheduled_at.strip(),
                sla_due,
                req.resolution_notes.strip(),
                now,
                now,
                res_at,
            ),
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
                req.actor_name.strip() or "Desk Operator",
                req.resolution_notes.strip() or f"Complaint logged under {st}",
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM field_complaints WHERE complaint_id = ?", (cid,)).fetchone()
        counts = _compute_complaint_counts(conn, ws)
    return {"created": True, "complaint": dict(row), "complaint_counts": counts}


@router.patch("/complaints/{complaint_id}")
async def update_field_complaint(
    complaint_id: str,
    req: FieldComplaintUpdateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(req.workspace_id, x_algorise_key)
    cid = complaint_id.strip().upper()
    now = datetime.now(timezone.utc).isoformat()

    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_complaints WHERE complaint_id = ? AND workspace_id = ?",
            (cid, ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Complaint not found")

        new_status = cur["status"]
        if req.status is not None:
            cand_st = req.status.strip().upper()
            if cand_st not in VALID_COMPLAINT_STATUSES:
                raise HTTPException(status_code=400, detail=f"status must be one of {VALID_COMPLAINT_STATUSES}")
            new_status = cand_st

        new_prio = cur["priority"]
        if req.priority is not None:
            cand_pr = req.priority.strip().upper()
            if cand_pr not in VALID_PRIORITIES:
                raise HTTPException(status_code=400, detail=f"priority must be one of {VALID_PRIORITIES}")
            new_prio = cand_pr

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
        }

        conn.execute(
            """
            UPDATE field_complaints
            SET customer_name=?, customer_phone=?, customer_address=?, city=?,
                product_name=?, serial_no=?, issue_summary=?, status=?, priority=?,
                assigned_rep_code=?, assigned_rep_name=?, quotation_amount_inr=?,
                vendor_or_courier=?, scheduled_at=?, resolution_notes=?,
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
                upd["resolution_notes"],
                now,
                res_at,
                cid,
            ),
        )

        hist_note = (req.history_note or "").strip()
        if not hist_note:
            if new_status != cur["status"]:
                hist_note = f"Moved from {cur['status']} to {new_status}"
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
                cur["status"],
                new_status,
                req.actor_name.strip() or "Desk Operator",
                hist_note,
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM field_complaints WHERE complaint_id = ?", (cid,)).fetchone()
        counts = _compute_complaint_counts(conn, ws)
    return {"updated": True, "complaint": dict(row), "complaint_counts": counts}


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


@router.post("/complaints/bulk-import")
async def bulk_import_complaints(
    req: FieldComplaintBulkImportRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(req.workspace_id, x_algorise_key)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    imported: List[str] = []

    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        rep_rows = conn.execute(
            "SELECT rep_code, full_name FROM field_reps WHERE workspace_id = ?",
            (ws,),
        ).fetchall()
        rep_map = {r["rep_code"]: r["full_name"] for r in rep_rows}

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
            sla_due = (now_dt + timedelta(hours=PRIORITY_SLA_HOURS.get(prio, 24))).isoformat()
            cid = f"CMP-{uuid.uuid4().hex[:8].upper()}"
            tno = f"TKT-{max_num + idx}"
            rc = item.assigned_rep_code.strip().upper()
            rn = rep_map.get(rc, rc) if rc else ""
            q_amt = str(Decimal(str(item.quotation_amount_inr)).quantize(TWOPLACES, rounding=ROUND_HALF_UP))
            res_at = now if st in TERMINAL_COMPLAINT_STATUSES else ""

            conn.execute(
                """
                INSERT INTO field_complaints
                (complaint_id, workspace_id, ticket_no, customer_name, customer_phone, customer_address, city,
                 product_name, serial_no, issue_summary, status, priority, assigned_rep_code, assigned_rep_name,
                 quotation_amount_inr, vendor_or_courier, scheduled_at, sla_due_at, resolution_notes,
                 created_at, updated_at, resolved_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, 'Imported via CSV', ?, ?, ?)
                """,
                (
                    cid, ws, tno, item.customer_name.strip(), item.customer_phone.strip(),
                    item.customer_address.strip(), item.city.strip(), item.product_name.strip(),
                    item.serial_no.strip(), item.issue_summary.strip(), st, prio, rc, rn,
                    q_amt, sla_due, now, now, res_at,
                ),
            )
            conn.execute(
                """
                INSERT INTO field_complaint_history
                (event_id, workspace_id, complaint_id, from_status, to_status, actor_name, note, created_at)
                VALUES (?, ?, ?, '', ?, ?, 'Bulk CSV migration import', ?)
                """,
                (f"HIS-{uuid.uuid4().hex[:8].upper()}", ws, cid, st, req.actor_name.strip() or "Desk Operator", now),
            )
            imported.append(tno)
        conn.commit()
        counts = _compute_complaint_counts(conn, ws)

    return {"imported_count": len(imported), "ticket_numbers": imported, "complaint_counts": counts}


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


@router.post("/service-products")
async def create_service_product(
    req: FieldServiceProductCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(req.workspace_id, x_algorise_key)
    amc = req.amc_status.strip().upper()
    if amc not in VALID_AMC_STATUSES:
        raise HTTPException(status_code=400, detail=f"amc_status must be one of {VALID_AMC_STATUSES}")
    now = datetime.now(timezone.utc).isoformat()
    aid = f"AST-{uuid.uuid4().hex[:8].upper()}"
    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        conn.execute(
            """
            INSERT INTO field_service_products
            (asset_id, workspace_id, customer_name, customer_phone, product_name, brand_model, serial_no, amc_status, expiry_date, notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                req.notes.strip(),
                now,
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM field_service_products WHERE asset_id = ?", (aid,)).fetchone()
    return {"created": True, "service_product": dict(row)}


# ---------------------------------------------------------------------------
# Field Representatives, GPS Attendance & B2B Pipeline Endpoints
# ---------------------------------------------------------------------------


@router.post("/reps")
async def create_field_rep(
    req: FieldRepCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    ws = await _authorize_workspace(req.workspace_id, x_algorise_key)
    now = datetime.now(timezone.utc).isoformat()
    rep_id = f"rep_{uuid.uuid4().hex[:10]}"
    code = req.rep_code.strip().upper()
    with _connect() as conn:
        try:
            conn.execute(
                """
                INSERT INTO field_reps
                (rep_id, workspace_id, rep_code, full_name, role_title, territory, duty_status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'OFF_DUTY', ?)
                """,
                (rep_id, ws, code, req.full_name.strip(), req.role_title.strip(), req.territory.strip(), now),
            )
            conn.commit()
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail=f"Rep code {code} already exists") from exc
        row = conn.execute("SELECT * FROM field_reps WHERE rep_id = ?", (rep_id,)).fetchone()
    return {"created": True, "rep": dict(row)}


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
    ws = await _authorize_workspace(req.workspace_id, x_algorise_key)
    ev = req.event_type.strip().upper()
    if ev not in VALID_EVENTS:
        raise HTTPException(status_code=400, detail=f"event_type must be one of {VALID_EVENTS}")
    code = req.rep_code.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    ping_id = f"PNG-{uuid.uuid4().hex[:8].upper()}"

    with _connect() as conn:
        _ensure_field_workspace(conn, ws)
        rep = conn.execute(
            "SELECT * FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
            (ws, code),
        ).fetchone()
        if not rep:
            raise HTTPException(status_code=404, detail=f"Field rep {code} not found")

        dist_km = 0.0
        speed_kmh = 0.0
        verif_status = "VERIFIED_GPS"
        if rep["last_lat"] is not None and rep["last_lng"] is not None:
            dist_km = _haversine_km(float(rep["last_lat"]), float(rep["last_lng"]), req.lat, req.lng)
            last_ts_raw = str(rep["last_ping_at"] or "").strip()
            if last_ts_raw:
                try:
                    prev_dt = datetime.fromisoformat(last_ts_raw.replace("Z", "+00:00"))
                    now_dt = datetime.fromisoformat(now.replace("Z", "+00:00"))
                    elapsed_h = max((now_dt - prev_dt).total_seconds(), 1.0) / 3600.0
                    speed_kmh = round(dist_km / elapsed_h, 1)
                except Exception:
                    speed_kmh = 0.0

        if dist_km > 2.0 and speed_kmh > 140.0:
            verif_status = "IMPOSSIBLE_SPEED_SPOOF"
        elif req.accuracy_m > 120.0:
            verif_status = "LOW_GPS_ACCURACY"

        new_duty = "OFF_DUTY" if ev == "PUNCH_OUT" else "ON_DUTY"
        lbl = req.location_label.strip() or f"{req.lat:.4f}, {req.lng:.4f}"

        conn.execute(
            """
            UPDATE field_reps SET duty_status=?, last_lat=?, last_lng=?, last_accuracy_m=?, last_label=?, last_ping_at=?
            WHERE rep_id=?
            """,
            (new_duty, req.lat, req.lng, req.accuracy_m, lbl, now, rep["rep_id"]),
        )
        conn.execute(
            """
            INSERT INTO field_attendance_pings
            (ping_id, workspace_id, rep_id, rep_code, rep_name, event_type, lat, lng, accuracy_m, location_label, notes, distance_from_prev_km, speed_kmh, verification_status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ping_id, ws, rep["rep_id"], code, rep["full_name"], ev, req.lat, req.lng, req.accuracy_m, lbl, req.notes.strip(), dist_km, speed_kmh, verif_status, now),
        )
        conn.commit()
        ping_row = conn.execute("SELECT * FROM field_attendance_pings WHERE ping_id = ?", (ping_id,)).fetchone()
    return {"recorded": True, "duty_status": new_duty, "ping": dict(ping_row)}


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
    ws = await _authorize_workspace(req.workspace_id, x_algorise_key)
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
    ws = await _authorize_workspace(req.workspace_id, x_algorise_key)
    stg = req.stage.strip().upper()
    if stg not in VALID_STAGES:
        raise HTTPException(status_code=400, detail=f"stage must be one of {VALID_STAGES}")
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_leads WHERE lead_id = ? AND workspace_id = ?",
            (lead_id.strip().upper(), ws),
        ).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="Lead not found")
        next_act = req.next_action.strip() if req.next_action is not None else cur["next_action"]
        conn.execute(
            "UPDATE field_leads SET stage = ?, next_action = ?, updated_at = ? WHERE lead_id = ?",
            (stg, next_act, now, cur["lead_id"]),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM field_leads WHERE lead_id = ?", (cur["lead_id"],)).fetchone()
    return {"updated": True, "lead": dict(row)}
