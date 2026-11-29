"""
Algorise FieldCRM — Live Employee GPS Attendance, Territory Check-Ins & B2B Lead Pipeline API.

Mounted onto engine.main at /api/v1/field/* with SQLite WAL persistence
(respecting ALGORISE_DATA_DIR for Render persistent disks).
Zero third-party map SDK secrets are ever stored or exposed.
"""

from __future__ import annotations

import math
import os
import sqlite3
import uuid
from datetime import datetime, timezone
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


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a)), 3)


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


async def _authorize_workspace(workspace_id: str, api_key: str) -> None:
    if (workspace_id or "").strip().startswith("demo_"):
        return
    if not api_key:
        raise HTTPException(status_code=401, detail="X-Algorise-Key required for production FieldCRM workspaces")
    valid, _ = await verify_api_key(api_key)
    if not valid:
        raise HTTPException(status_code=401, detail="Invalid X-Algorise-Key")


def _ensure_field_workspace(conn: sqlite3.Connection, workspace_id: str) -> None:
    existing = conn.execute(
        "SELECT 1 FROM field_reps WHERE workspace_id = ? LIMIT 1",
        (workspace_id,),
    ).fetchone()
    if existing or not workspace_id.startswith("demo_"):
        return
    now = datetime.now(timezone.utc).isoformat()
    reps = [
        ("REP-01", "Aarav Shah", "Enterprise B2B AE", "Surat Textile Market", "ON_DUTY", 21.1862, 72.8388, "Ring Road Millennium Market"),
        ("REP-02", "Neha Kulkarni", "Channel Territory Lead", "Mumbai South / BKC", "ON_DUTY", 19.0653, 72.8682, "BKC Commercial Enclave"),
        ("REP-03", "Vikram Joshi", "Regional Field Executive", "Ahmedabad C.G. Road", "ON_DUTY", 23.0285, 72.5594, "Navrangpura Hub"),
        ("REP-04", "Priya Nair", "Property Advisor", "Pune Baner Corridor", "OFF_DUTY", 18.5590, 73.7868, "Baner High Street"),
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
    conn.commit()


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


@router.get("/overview")
async def get_field_overview(
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_field_workspace(conn, workspace_id)
        reps = [dict(r) for r in conn.execute("SELECT * FROM field_reps WHERE workspace_id = ? ORDER BY rep_code ASC", (workspace_id,)).fetchall()]
        pings = [dict(r) for r in conn.execute("SELECT * FROM field_attendance_pings WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 40", (workspace_id,)).fetchall()]
        leads = [dict(r) for r in conn.execute("SELECT * FROM field_leads WHERE workspace_id = ? ORDER BY updated_at DESC", (workspace_id,)).fetchall()]

    on_duty = sum(1 for r in reps if r["duty_status"] == "ON_DUTY")
    pipeline_val = sum((Decimal(l["estimated_value_inr"]) for l in leads if l["stage"] not in ("LOST",)), Decimal("0.00"))
    weighted_val = sum(
        (Decimal(l["estimated_value_inr"]) * STAGE_WEIGHTS.get(str(l["stage"] or "").upper(), Decimal("0.15")) for l in leads),
        Decimal("0.00"),
    )
    won_val = sum((Decimal(l["estimated_value_inr"]) for l in leads if l["stage"] == "WON"), Decimal("0.00"))
    total_km = round(sum(float(p["distance_from_prev_km"] or 0.0) for p in pings), 2)
    verified_km = round(
        sum(float(p["distance_from_prev_km"] or 0.0) for p in pings if p.get("verification_status", "VERIFIED_GPS") == "VERIFIED_GPS"),
        2,
    )
    spoof_flags = sum(1 for p in pings if p.get("verification_status") == "IMPOSSIBLE_SPEED_SPOOF")
    ta_da_inr = (Decimal(str(verified_km)) * TA_DA_RATE_INR_PER_KM).quantize(TWOPLACES, rounding=ROUND_HALF_UP)

    return {
        "workspace_id": workspace_id,
        "kpis": {
            "total_reps": len(reps),
            "on_duty_reps": on_duty,
            "gps_pings_logged": len(pings),
            "total_tracked_km": total_km,
            "verified_km": verified_km,
            "flagged_spoof_count": spoof_flags,
            "ta_da_allowance_inr": str(ta_da_inr),
            "active_deals": sum(1 for l in leads if l["stage"] not in ("WON", "LOST")),
            "pipeline_value_inr": str(pipeline_val.quantize(TWOPLACES, rounding=ROUND_HALF_UP)),
            "weighted_forecast_inr": str(weighted_val.quantize(TWOPLACES, rounding=ROUND_HALF_UP)),
            "won_value_inr": str(won_val.quantize(TWOPLACES, rounding=ROUND_HALF_UP)),
        },
        "reps": reps,
        "recent_pings": pings,
        "leads": leads,
    }


@router.post("/reps")
async def create_field_rep(
    req: FieldRepCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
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
                (rep_id, req.workspace_id, code, req.full_name.strip(), req.role_title.strip(), req.territory.strip(), now),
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
    await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_field_workspace(conn, workspace_id)
        rows = conn.execute(
            "SELECT * FROM field_attendance_pings WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?",
            (workspace_id, limit),
        ).fetchall()
    return {"workspace_id": workspace_id, "pings": [dict(r) for r in rows]}


@router.post("/attendance/ping")
async def record_field_ping(
    req: FieldPingRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    ev = req.event_type.strip().upper()
    if ev not in VALID_EVENTS:
        raise HTTPException(status_code=400, detail=f"event_type must be one of {VALID_EVENTS}")
    code = req.rep_code.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    ping_id = f"PNG-{uuid.uuid4().hex[:8].upper()}"

    with _connect() as conn:
        _ensure_field_workspace(conn, req.workspace_id)
        rep = conn.execute(
            "SELECT * FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
            (req.workspace_id, code),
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
            (ping_id, req.workspace_id, rep["rep_id"], code, rep["full_name"], ev, req.lat, req.lng, req.accuracy_m, lbl, req.notes.strip(), dist_km, speed_kmh, verif_status, now),
        )
        conn.commit()
        ping_row = conn.execute("SELECT * FROM field_attendance_pings WHERE ping_id = ?", (ping_id,)).fetchone()
    return {"recorded": True, "duty_status": new_duty, "ping": dict(ping_row)}


@router.get("/leads")
async def list_field_leads(
    workspace_id: str = Query("demo_field_team", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_field_workspace(conn, workspace_id)
        rows = conn.execute(
            "SELECT * FROM field_leads WHERE workspace_id = ? ORDER BY updated_at DESC",
            (workspace_id,),
        ).fetchall()
    return {"workspace_id": workspace_id, "leads": [dict(r) for r in rows]}


@router.post("/leads")
async def create_field_lead(
    req: FieldLeadCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    now = datetime.now(timezone.utc).isoformat()
    lead_id = f"LD-{uuid.uuid4().hex[:8].upper()}"
    code = req.assigned_rep_code.strip().upper()
    with _connect() as conn:
        _ensure_field_workspace(conn, req.workspace_id)
        rep = conn.execute(
            "SELECT full_name FROM field_reps WHERE workspace_id = ? AND rep_code = ?",
            (req.workspace_id, code),
        ).fetchone()
        rep_name = rep["full_name"] if rep else code
        val = str(Decimal(str(req.estimated_value_inr)).quantize(TWOPLACES, rounding=ROUND_HALF_UP))
        conn.execute(
            """
            INSERT INTO field_leads
            (lead_id, workspace_id, company_or_name, sector, city, estimated_value_inr, assigned_rep_code, assigned_rep_name, stage, next_action, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'NEW', ?, ?, ?)
            """,
            (lead_id, req.workspace_id, req.company_or_name.strip(), req.sector.strip(), req.city.strip(), val, code, rep_name, req.next_action.strip(), now, now),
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
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    stg = req.stage.strip().upper()
    if stg not in VALID_STAGES:
        raise HTTPException(status_code=400, detail=f"stage must be one of {VALID_STAGES}")
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM field_leads WHERE lead_id = ? AND workspace_id = ?",
            (lead_id.strip().upper(), req.workspace_id),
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
