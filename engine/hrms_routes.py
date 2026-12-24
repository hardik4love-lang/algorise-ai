"""
Algorise PeopleOS — HRMS, CCTV/Webcam Biometric Attendance, Godown Stock & Statutory Payroll API.

Mounted onto engine.main at /api/v1/hrms/* with multi-tenant SQLite WAL persistence
(respecting ALGORISE_DATA_DIR for Render persistent disks).
- Demo sandbox workspaces (`demo_*`) allow interactive live evaluation.
- Production workspaces require a valid `X-Algorise-Key`.
"""

from __future__ import annotations

import base64
import calendar
import hashlib
import hmac
import json
import os
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field

from engine.config import get_settings
from engine.jmfu2_seed import seed_jmfu2_into_db
from engine.logging import get_logger
from engine.security import verify_api_key

logger = get_logger("algorise.hrms")
router = APIRouter(prefix="/api/v1/hrms", tags=["PeopleOS HRMS, CCTV & Stock"])

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("ALGORISE_DATA_DIR", str(ROOT_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
HRMS_DB_PATH = DATA_DIR / "hrms_people.db"

TWOPLACES = Decimal("0.01")
_INITIALIZED_DB_PATHS: set[str] = set()
_INITIALIZED_WORKSPACES: set[tuple[str, str]] = set()


def _dec(val: Any) -> Decimal:
    return Decimal(str(val or "0")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def _connect() -> sqlite3.Connection:
    db_key = str(HRMS_DB_PATH)
    if db_key not in _INITIALIZED_DB_PATHS:
        HRMS_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_key, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _init_hrms_db() -> None:
    HRMS_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db_key = str(HRMS_DB_PATH)
    _INITIALIZED_WORKSPACES.clear()
    with sqlite3.connect(db_key, timeout=15.0) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS hrms_workspaces (
                workspace_id TEXT PRIMARY KEY,
                company_name TEXT NOT NULL,
                branch_name TEXT NOT NULL DEFAULT 'Main Mill & Dispatch Unit',
                gstin TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS hrms_companies (
                company_id TEXT NOT NULL,
                workspace_id TEXT NOT NULL,
                name TEXT NOT NULL,
                owner TEXT DEFAULT '',
                email TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'Active',
                created_at TEXT NOT NULL,
                PRIMARY KEY (workspace_id, company_id)
            );

            CREATE TABLE IF NOT EXISTS hrms_branches (
                branch_id TEXT NOT NULL,
                workspace_id TEXT NOT NULL,
                name TEXT NOT NULL,
                company_name TEXT DEFAULT '',
                location TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'Active',
                created_at TEXT NOT NULL,
                PRIMARY KEY (workspace_id, branch_id)
            );

            CREATE TABLE IF NOT EXISTS hrms_departments (
                dept_id TEXT NOT NULL,
                workspace_id TEXT NOT NULL,
                name TEXT NOT NULL,
                branch_name TEXT DEFAULT '',
                head_name TEXT DEFAULT '',
                address TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'Active',
                created_at TEXT NOT NULL,
                PRIMARY KEY (workspace_id, dept_id)
            );

            CREATE TABLE IF NOT EXISTS hrms_machines (
                machine_id TEXT NOT NULL,
                workspace_id TEXT NOT NULL,
                name TEXT NOT NULL,
                work_type TEXT NOT NULL DEFAULT 'Machine',
                branch_name TEXT DEFAULT '',
                dept_name TEXT DEFAULT '',
                post_name TEXT DEFAULT '',
                shift_name TEXT DEFAULT 'SHIFT-1',
                rate_per_day TEXT NOT NULL DEFAULT '520.00',
                status TEXT NOT NULL DEFAULT 'Active',
                created_at TEXT NOT NULL,
                PRIMARY KEY (workspace_id, machine_id)
            );

            CREATE TABLE IF NOT EXISTS hrms_designations (
                designation_id TEXT NOT NULL,
                workspace_id TEXT NOT NULL,
                name TEXT NOT NULL,
                dept_scope TEXT DEFAULT 'ALL',
                status TEXT NOT NULL DEFAULT 'Active',
                created_at TEXT NOT NULL,
                PRIMARY KEY (workspace_id, designation_id)
            );

            CREATE TABLE IF NOT EXISTS hrms_shifts (
                shift_id TEXT NOT NULL,
                workspace_id TEXT NOT NULL,
                name TEXT NOT NULL,
                in_time TEXT NOT NULL,
                out_time TEXT NOT NULL,
                working_hours REAL NOT NULL DEFAULT 12.0,
                category TEXT DEFAULT 'Full timer',
                grace_mins INTEGER NOT NULL DEFAULT 15,
                ot_after_hours REAL NOT NULL DEFAULT 8.0,
                week_off TEXT DEFAULT 'Sunday',
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                PRIMARY KEY (workspace_id, shift_id)
            );

            CREATE TABLE IF NOT EXISTS hrms_employees (
                emp_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                emp_code TEXT NOT NULL,
                legacy_code TEXT DEFAULT '',
                full_name TEXT NOT NULL,
                department TEXT NOT NULL,
                machine_name TEXT DEFAULT 'N/A',
                designation TEXT NOT NULL,
                shift_name TEXT NOT NULL DEFAULT 'Day Shift A (08:30-19:00)',
                rate_per_day TEXT DEFAULT '0.00',
                monthly_basic_inr TEXT NOT NULL,
                pf_applicable INTEGER NOT NULL DEFAULT 1,
                esic_applicable INTEGER NOT NULL DEFAULT 1,
                face_enrolled INTEGER NOT NULL DEFAULT 1,
                face_template_hash TEXT DEFAULT '',
                aadhaar_masked TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'ACTIVE',
                created_at TEXT NOT NULL,
                UNIQUE(workspace_id, emp_code)
            );

            CREATE TABLE IF NOT EXISTS hrms_cameras (
                camera_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                label TEXT NOT NULL,
                zone TEXT NOT NULL,
                rtsp_hint TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'ONLINE',
                last_heartbeat_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS hrms_punches (
                punch_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                emp_id TEXT NOT NULL,
                emp_code TEXT NOT NULL,
                emp_name TEXT NOT NULL,
                punch_type TEXT NOT NULL,
                camera_id TEXT DEFAULT 'CAM-KIOSK-01',
                source TEXT NOT NULL DEFAULT 'WEBCAM_KIOSK',
                confidence_pct REAL NOT NULL DEFAULT 98.4,
                frame_sha256 TEXT NOT NULL,
                punched_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS hrms_stock_items (
                item_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                sku TEXT NOT NULL,
                item_name TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'Raw Material',
                unit TEXT NOT NULL DEFAULT 'Kg',
                current_qty TEXT NOT NULL DEFAULT '0.00',
                reorder_level TEXT NOT NULL DEFAULT '50.00',
                unit_cost_inr TEXT NOT NULL DEFAULT '0.00',
                godown TEXT NOT NULL DEFAULT 'Godown A',
                updated_at TEXT NOT NULL,
                UNIQUE(workspace_id, sku)
            );

            CREATE TABLE IF NOT EXISTS hrms_stock_movements (
                mv_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                item_id TEXT NOT NULL,
                sku TEXT NOT NULL,
                item_name TEXT NOT NULL,
                mv_type TEXT NOT NULL,
                qty TEXT NOT NULL,
                party_or_dept TEXT DEFAULT '',
                ref_doc TEXT DEFAULT '',
                balance_after TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS hrms_payroll_runs (
                run_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                month_yyyy_mm TEXT NOT NULL,
                employee_count INTEGER NOT NULL,
                gross_total_inr TEXT NOT NULL,
                epf_total_inr TEXT NOT NULL,
                esic_total_inr TEXT NOT NULL,
                pt_total_inr TEXT NOT NULL,
                net_total_inr TEXT NOT NULL,
                payslips_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS hrms_leaves (
                leave_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                emp_code TEXT NOT NULL,
                emp_name TEXT NOT NULL,
                leave_type TEXT NOT NULL DEFAULT 'CASUAL',
                from_date TEXT NOT NULL,
                to_date TEXT NOT NULL,
                days_count REAL NOT NULL DEFAULT 1.0,
                reason TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'PENDING',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS hrms_portal_sync (
                workspace_id TEXT PRIMARY KEY,
                version INTEGER NOT NULL DEFAULT 1,
                state_json TEXT NOT NULL DEFAULT '{}',
                updated_by TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_hrms_emp_ws_status ON hrms_employees(workspace_id, status, emp_code);
            CREATE INDEX IF NOT EXISTS idx_hrms_punches_ws_ts ON hrms_punches(workspace_id, punched_at DESC);
            CREATE INDEX IF NOT EXISTS idx_hrms_punches_ws_emp_ts ON hrms_punches(workspace_id, emp_code, punched_at);
            CREATE INDEX IF NOT EXISTS idx_hrms_leaves_ws_emp ON hrms_leaves(workspace_id, status, emp_code, from_date);
            CREATE INDEX IF NOT EXISTS idx_hrms_stock_mv_ws_ts ON hrms_stock_movements(workspace_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_hrms_pay_ws_ts ON hrms_payroll_runs(workspace_id, created_at DESC);
            """
        )

        # Safe column migrations for pre-existing hrms_employees tables
        emp_cols = {r[1] for r in conn.execute("PRAGMA table_info(hrms_employees)").fetchall()}
        migrations = (
            ("legacy_code", "TEXT DEFAULT ''"),
            ("machine_name", "TEXT DEFAULT 'N/A'"),
            ("rate_per_day", "TEXT DEFAULT '0.00'"),
            ("aadhaar_masked", "TEXT DEFAULT ''"),
        )
        for col_name, col_def in migrations:
            if col_name not in emp_cols:
                conn.execute(f"ALTER TABLE hrms_employees ADD COLUMN {col_name} {col_def};")

        # Idempotently seed canonical JMFU2 dataset
        seed_jmfu2_into_db(conn, "jmfu2_process_house")
        conn.commit()

    _INITIALIZED_DB_PATHS.add(db_key)
    _INITIALIZED_WORKSPACES.add((db_key, "jmfu2_process_house"))


_init_hrms_db()


async def _authorize_workspace(
    workspace_id: str,
    api_key: str,
    authorization: str = "",
) -> None:
    clean_ws = (workspace_id or "").strip()
    if clean_ws.startswith("demo_"):
        return
    if authorization and authorization.lower().startswith("bearer "):
        claims = _verify_portal_token(authorization[7:].strip(), clean_ws)
        if claims:
            return
    if not api_key:
        raise HTTPException(status_code=401, detail="X-Algorise-Key required for production HRMS workspaces")
    valid, _ = await verify_api_key(api_key)
    if not valid:
        raise HTTPException(status_code=401, detail="Invalid X-Algorise-Key")


def _ensure_workspace(conn: sqlite3.Connection, workspace_id: str) -> None:
    cache_key = (str(HRMS_DB_PATH), workspace_id)
    if cache_key in _INITIALIZED_WORKSPACES:
        return
    if workspace_id == "jmfu2_process_house":
        seed_jmfu2_into_db(conn, workspace_id)
        conn.commit()
        _INITIALIZED_WORKSPACES.add(cache_key)
        return
    existing = conn.execute(
        "SELECT workspace_id FROM hrms_workspaces WHERE workspace_id = ?",
        (workspace_id,),
    ).fetchone()
    if existing:
        _INITIALIZED_WORKSPACES.add(cache_key)
        return
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO hrms_workspaces (workspace_id, company_name, branch_name, gstin, created_at) VALUES (?, ?, ?, ?, ?)",
        (
            workspace_id,
            "Process House & Textile Unit" if workspace_id.startswith("demo_") else f"Enterprise Unit ({workspace_id})",
            "Sachin GIDC Plant 01",
            "24AABCA9988F1Z2",
            now,
        ),
    )
    if workspace_id.startswith("demo_"):
        seed_employees = [
            ("EMP-101", "Rajeshbhai Parmar", "Finishing", "Shift Supervisor", "Day Shift A (08:30-19:00)", "24000.00", 1, 0),
            ("EMP-102", "Kiranben Rathod", "Quality Control", "QC Inspector", "Day Shift A (08:30-19:00)", "15500.00", 1, 1),
            ("EMP-103", "Mahesh Solanki", "Dyeing", "Jet Machine Operator", "Day Shift A (08:30-19:00)", "14800.00", 1, 1),
            ("EMP-104", "Dinesh Verma", "Warehouse", "Stock Keeper", "Day Shift A (08:30-19:00)", "13500.00", 1, 1),
            ("EMP-105", "Prakash Chauhan", "Dispatch", "Packing Lead", "Night Shift B (20:00-06:30)", "16200.00", 1, 1),
        ]
        for code, name, dept, desig, shift, basic, pf, esic in seed_employees:
            tpl_hash = hashlib.sha256(f"{workspace_id}:{code}".encode("utf-8")).hexdigest()[:16]
            conn.execute(
                """
                INSERT INTO hrms_employees
                (emp_id, workspace_id, emp_code, full_name, department, designation, shift_name,
                 monthly_basic_inr, pf_applicable, esic_applicable, face_enrolled, face_template_hash, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 'ACTIVE', ?)
                """,
                (f"emp_{uuid.uuid4().hex[:10]}", workspace_id, code, name, dept, desig, shift, basic, pf, esic, tpl_hash, now),
            )
        cameras = [
            ("CAM-GATE-01", "Main Gate Biometric Kiosk", "Gate 1 Entry", "rtsp://edge-gateway.local/cam01", "ONLINE"),
            ("CAM-DYE-02", "Dyeing Floor Bay 2", "Production Hall B", "rtsp://edge-gateway.local/cam02", "ONLINE"),
            ("CAM-STORE-03", "Godown Dispatch Weighbridge", "Warehouse A", "rtsp://edge-gateway.local/cam03", "ONLINE"),
        ]
        for cam_id, label, zone, rtsp, st in cameras:
            conn.execute(
                """
                INSERT INTO hrms_cameras (camera_id, workspace_id, label, zone, rtsp_hint, status, last_heartbeat_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (cam_id, workspace_id, label, zone, rtsp, st, now, now),
            )
        stock_rows = [
            ("SKU-GREY-60", "60gm Viscose Grey Fabric Roll", "Raw Grey", "Mtr", "4250.00", "800.00", "72.00", "Godown A"),
            ("SKU-DYE-R12", "Reactive Dye Crimson R-12", "Chemical & Dye", "Kg", "340.00", "75.00", "460.00", "Chem Vault B"),
            ("SKU-CONE-40", "Polyester Thread Cones 40/2", "Consumables", "Box", "118.00", "25.00", "1250.00", "Godown A"),
            ("SKU-PACK-BX", "5-Ply Export Corrugated Carton", "Packaging", "Nos", "620.00", "150.00", "48.00", "Dispatch Bay"),
        ]
        for sku, iname, cat, unit, qty, reord, cost, godown in stock_rows:
            conn.execute(
                """
                INSERT INTO hrms_stock_items
                (item_id, workspace_id, sku, item_name, category, unit, current_qty, reorder_level, unit_cost_inr, godown, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (f"stk_{uuid.uuid4().hex[:10]}", workspace_id, sku, iname, cat, unit, qty, reord, cost, godown, now),
            )
    _INITIALIZED_WORKSPACES.add(cache_key)


class EmployeeCreateRequest(BaseModel):
    workspace_id: str = Field("demo_process_house", min_length=2, max_length=64)
    emp_code: str = Field(..., min_length=2, max_length=24)
    full_name: str = Field(..., min_length=2, max_length=120)
    department: str = Field(..., min_length=2, max_length=64)
    designation: str = Field(..., min_length=2, max_length=64)
    machine_name: str = Field("N/A", max_length=80)
    legacy_code: str = Field("", max_length=24)
    shift_name: str = Field("Day Shift A (08:30-19:00)", max_length=64)
    rate_per_day: float = Field(0.0, ge=0.0, le=200000.0)
    monthly_basic_inr: float = Field(..., gt=0, le=5000000)
    pf_applicable: bool = True
    esic_applicable: bool = True
    face_enrolled: bool = True


class CameraCreateRequest(BaseModel):
    workspace_id: str = Field("demo_process_house", min_length=2, max_length=64)
    camera_id: str = Field(..., min_length=2, max_length=32)
    label: str = Field(..., min_length=2, max_length=120)
    zone: str = Field(..., min_length=2, max_length=80)
    rtsp_hint: str = Field("rtsp://edge-gateway.local/stream", max_length=240)


class PunchCreateRequest(BaseModel):
    workspace_id: str = Field("demo_process_house", min_length=2, max_length=64)
    emp_code: str = Field(..., min_length=2, max_length=24)
    punch_type: str = Field("IN", max_length=8)
    camera_id: str = Field("CAM-GATE-01", max_length=32)
    source: str = Field("WEBCAM_KIOSK", max_length=32)
    frame_digest_or_data: str = Field("", max_length=200000)
    confidence_pct: float = Field(98.5, ge=50.0, le=100.0)


class StockItemCreateRequest(BaseModel):
    workspace_id: str = Field("demo_process_house", min_length=2, max_length=64)
    sku: str = Field(..., min_length=2, max_length=40)
    item_name: str = Field(..., min_length=2, max_length=160)
    category: str = Field("Raw Material", max_length=64)
    unit: str = Field("Nos", max_length=24)
    opening_qty: float = Field(0.0, ge=0.0)
    reorder_level: float = Field(10.0, ge=0.0)
    unit_cost_inr: float = Field(0.0, ge=0.0)
    godown: str = Field("Godown A", max_length=64)


class StockMovementRequest(BaseModel):
    workspace_id: str = Field("demo_process_house", min_length=2, max_length=64)
    sku: str = Field(..., min_length=2, max_length=40)
    mv_type: str = Field("INWARD_GRN", max_length=24)  # INWARD_GRN | OUTWARD_GATEPASS
    qty: float = Field(..., gt=0.0, le=10000000.0)
    party_or_dept: str = Field("", max_length=120)
    ref_doc: str = Field("", max_length=64)


class PayrollRunRequest(BaseModel):
    workspace_id: str = Field("demo_process_house", min_length=2, max_length=64)
    month_yyyy_mm: str = Field("2026-11", pattern=r"^\d{4}-\d{2}$")
    default_present_days: int = Field(26, ge=1, le=31)
    use_punches_only: bool = False
    overtime_hours_by_emp: Dict[str, float] = Field(default_factory=dict)


@router.get("/summary")
async def get_hrms_summary(
    workspace_id: str = Query("demo_process_house", max_length=64),
    authorization: str = Header("", alias="Authorization"),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(workspace_id, x_algorise_key, authorization)
    with _connect() as conn:
        _ensure_workspace(conn, workspace_id)
        ws = dict(conn.execute("SELECT * FROM hrms_workspaces WHERE workspace_id = ?", (workspace_id,)).fetchone())
        emp_count = conn.execute("SELECT COUNT(*) FROM hrms_employees WHERE workspace_id = ? AND status = 'ACTIVE'", (workspace_id,)).fetchone()[0]
        cam_online = conn.execute("SELECT COUNT(*) FROM hrms_cameras WHERE workspace_id = ? AND status = 'ONLINE'", (workspace_id,)).fetchone()[0]
        today_dt = datetime.now(timezone.utc).date()
        today = today_dt.isoformat()
        tomorrow = (today_dt + timedelta(days=1)).isoformat()
        punches_today = conn.execute(
            "SELECT COUNT(DISTINCT emp_code) FROM hrms_punches WHERE workspace_id = ? AND punched_at >= ? AND punched_at < ?",
            (workspace_id, today, tomorrow),
        ).fetchone()[0]
        stock_rows = conn.execute(
            "SELECT sku, item_name, unit, godown, current_qty, reorder_level, unit_cost_inr FROM hrms_stock_items WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchall()
        stock_value = Decimal("0.00")
        low_stock = 0
        reorder_recs: List[Dict[str, Any]] = []
        for row in stock_rows:
            qty = _dec(row["current_qty"])
            reord = _dec(row["reorder_level"])
            cost = _dec(row["unit_cost_inr"])
            stock_value += (qty * cost).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
            if qty <= reord:
                low_stock += 1
                po_qty = max((reord * Decimal("2")) - qty, Decimal("10.00")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
                reorder_recs.append(
                    {
                        "sku": row["sku"],
                        "item_name": row["item_name"],
                        "godown": row["godown"],
                        "current_qty": str(qty),
                        "reorder_level": str(reord),
                        "suggested_po_qty": str(po_qty),
                        "unit": row["unit"],
                        "estimated_po_cost_inr": str((po_qty * cost).quantize(TWOPLACES, rounding=ROUND_HALF_UP)),
                    }
                )
        pending_leaves = conn.execute(
            "SELECT COUNT(*) FROM hrms_leaves WHERE workspace_id = ? AND status = 'PENDING'",
            (workspace_id,),
        ).fetchone()[0]
        last_run = conn.execute(
            "SELECT run_id, month_yyyy_mm, net_total_inr, created_at FROM hrms_payroll_runs WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 1",
            (workspace_id,),
        ).fetchone()
        dept_count = conn.execute("SELECT COUNT(*) FROM hrms_departments WHERE workspace_id = ?", (workspace_id,)).fetchone()[0]
        machine_count = conn.execute("SELECT COUNT(*) FROM hrms_machines WHERE workspace_id = ?", (workspace_id,)).fetchone()[0]
        desig_count = conn.execute("SELECT COUNT(*) FROM hrms_designations WHERE workspace_id = ?", (workspace_id,)).fetchone()[0]
        shift_count = conn.execute("SELECT COUNT(*) FROM hrms_shifts WHERE workspace_id = ?", (workspace_id,)).fetchone()[0]
    return {
        "workspace": ws,
        "kpis": {
            "active_employees": emp_count,
            "punched_today": punches_today,
            "cameras_online": cam_online,
            "stock_skus": len(stock_rows),
            "low_stock_alerts": low_stock,
            "pending_leaves": pending_leaves,
            "stock_valuation_inr": str(stock_value),
            "last_payroll_run": dict(last_run) if last_run else None,
            "departments": dept_count,
            "machines": machine_count,
            "designations": desig_count,
            "shifts": shift_count,
        },
        "reorder_recommendations": reorder_recs,
    }


@router.get("/employees")
async def list_employees(
    workspace_id: str = Query("demo_process_house", max_length=64),
    authorization: str = Header("", alias="Authorization"),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(workspace_id, x_algorise_key, authorization)
    with _connect() as conn:
        _ensure_workspace(conn, workspace_id)
        rows = conn.execute(
            "SELECT * FROM hrms_employees WHERE workspace_id = ? ORDER BY emp_code ASC",
            (workspace_id,),
        ).fetchall()
    return {"workspace_id": workspace_id, "employees": [dict(r) for r in rows]}


@router.post("/employees")
async def create_employee(
    req: EmployeeCreateRequest,
    authorization: str = Header("", alias="Authorization"),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key, authorization)
    now = datetime.now(timezone.utc).isoformat()
    emp_id = f"emp_{uuid.uuid4().hex[:10]}"
    code = req.emp_code.strip().upper()
    tpl_hash = hashlib.sha256(f"{req.workspace_id}:{code}".encode("utf-8")).hexdigest()[:16] if req.face_enrolled else ""
    basic = str(_dec(req.monthly_basic_inr))
    rate = str(_dec(req.rate_per_day if req.rate_per_day > 0 else (req.monthly_basic_inr / 26.0)))
    with _connect() as conn:
        _ensure_workspace(conn, req.workspace_id)
        try:
            conn.execute(
                """
                INSERT INTO hrms_employees
                (emp_id, workspace_id, emp_code, legacy_code, full_name, department, machine_name, designation, shift_name,
                 rate_per_day, monthly_basic_inr, pf_applicable, esic_applicable, face_enrolled, face_template_hash, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?)
                """,
                (
                    emp_id,
                    req.workspace_id,
                    code,
                    req.legacy_code.strip().upper(),
                    req.full_name.strip(),
                    req.department.strip(),
                    req.machine_name.strip() or "N/A",
                    req.designation.strip(),
                    req.shift_name.strip(),
                    rate,
                    basic,
                    1 if req.pf_applicable else 0,
                    1 if req.esic_applicable else 0,
                    1 if req.face_enrolled else 0,
                    tpl_hash,
                    now,
                ),
            )
            conn.commit()
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail=f"Employee code {code} already exists") from exc
        row = conn.execute("SELECT * FROM hrms_employees WHERE emp_id = ?", (emp_id,)).fetchone()
    return {"created": True, "employee": dict(row)}


MASTER_TABLE_SPECS: Dict[str, Dict[str, Any]] = {
    "company": {
        "table": "hrms_companies",
        "pk": "company_id",
        "prefix": "CMP-",
        "order": "company_id ASC",
        "cols": ("name", "owner", "email", "phone", "status"),
    },
    "branch": {
        "table": "hrms_branches",
        "pk": "branch_id",
        "prefix": "BR-",
        "order": "branch_id ASC",
        "cols": ("name", "company_name", "location", "phone", "status"),
    },
    "department": {
        "table": "hrms_departments",
        "pk": "dept_id",
        "prefix": "DEPT-",
        "order": "name ASC",
        "cols": ("name", "branch_name", "head_name", "address", "phone", "status"),
    },
    "machine": {
        "table": "hrms_machines",
        "pk": "machine_id",
        "prefix": "MCH-",
        "order": "name ASC",
        "cols": ("name", "work_type", "branch_name", "dept_name", "post_name", "shift_name", "rate_per_day", "status"),
    },
    "designation": {
        "table": "hrms_designations",
        "pk": "designation_id",
        "prefix": "DSG-",
        "order": "name ASC",
        "cols": ("name", "dept_scope", "status"),
    },
    "shift": {
        "table": "hrms_shifts",
        "pk": "shift_id",
        "prefix": "SH-",
        "order": "shift_id ASC",
        "cols": ("name", "in_time", "out_time", "working_hours", "category", "grace_mins", "ot_after_hours", "week_off", "active"),
    },
}


class MasterUpsertRequest(BaseModel):
    workspace_id: str = Field("jmfu2_process_house", min_length=2, max_length=64)
    kind: str = Field(..., min_length=2, max_length=24)
    item_id: str = Field("", max_length=64)
    data: Dict[str, Any] = Field(default_factory=dict)


@router.get("/masters")
async def list_masters(
    workspace_id: str = Query("jmfu2_process_house", max_length=64),
    kind: str = Query("", max_length=24),
    authorization: str = Header("", alias="Authorization"),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(workspace_id, x_algorise_key, authorization)
    clean_kind = kind.strip().lower()
    with _connect() as conn:
        _ensure_workspace(conn, workspace_id)
        if clean_kind:
            spec = MASTER_TABLE_SPECS.get(clean_kind)
            if not spec:
                raise HTTPException(status_code=400, detail=f"Unsupported master kind: {kind}")
            rows = conn.execute(
                f"SELECT * FROM {spec['table']} WHERE workspace_id = ? ORDER BY {spec['order']}",
                (workspace_id,),
            ).fetchall()
            return {"workspace_id": workspace_id, "kind": clean_kind, "items": [dict(r) for r in rows]}
        out: Dict[str, List[Dict[str, Any]]] = {}
        for k, spec in MASTER_TABLE_SPECS.items():
            rows = conn.execute(
                f"SELECT * FROM {spec['table']} WHERE workspace_id = ? ORDER BY {spec['order']}",
                (workspace_id,),
            ).fetchall()
            out[k] = [dict(r) for r in rows]
        return {"workspace_id": workspace_id, "masters": out}


@router.post("/masters")
async def upsert_master(
    req: MasterUpsertRequest,
    authorization: str = Header("", alias="Authorization"),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key, authorization)
    clean_kind = req.kind.strip().lower()
    spec = MASTER_TABLE_SPECS.get(clean_kind)
    if not spec:
        raise HTTPException(status_code=400, detail=f"Unsupported master kind: {req.kind}")
    payload = dict(req.data or {})
    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Master item 'name' is required")
    if clean_kind == "department":
        name = name.upper()
    payload["name"] = name
    item_id = (req.item_id or str(payload.get("id") or payload.get(spec["pk"]) or "")).strip()
    if not item_id:
        item_id = f"{spec['prefix']}{uuid.uuid4().hex[:8].upper()}"
    now = datetime.now(timezone.utc).isoformat()

    alias_map = {
        "company_name": payload.get("company") or payload.get("company_name") or "",
        "branch_name": payload.get("branch") or payload.get("branch_name") or "",
        "head_name": payload.get("head") or payload.get("head_name") or "",
        "dept_name": payload.get("dept") or payload.get("dept_name") or "",
        "post_name": payload.get("post") or payload.get("post_name") or "",
        "shift_name": payload.get("shift") or payload.get("shift_name") or "SHIFT-1",
        "work_type": payload.get("workType") or payload.get("work_type") or "Machine",
        "rate_per_day": str(_dec(payload.get("ratePerDay") or payload.get("rate_per_day") or 520)),
        "dept_scope": payload.get("dept") or payload.get("dept_scope") or "ALL",
        "in_time": payload.get("inTime") or payload.get("in_time") or "08:00",
        "out_time": payload.get("outTime") or payload.get("out_time") or "20:00",
        "working_hours": float(payload.get("workingHours") or payload.get("working_hours") or 12.0),
        "grace_mins": int(payload.get("graceMins") or payload.get("grace_mins") or 15),
        "ot_after_hours": float(payload.get("otAfterHours") or payload.get("ot_after_hours") or 8.0),
        "week_off": payload.get("weekOff") or payload.get("week_off") or "Sunday",
        "active": 1 if payload.get("active", True) else 0,
        "status": str(payload.get("status") or "Active"),
    }
    cols = spec["cols"]
    vals = [alias_map.get(c, str(payload.get(c) or "")) for c in cols]
    all_cols = [spec["pk"], "workspace_id", *cols, "created_at"]
    placeholders = ", ".join(["?"] * len(all_cols))
    updates = ", ".join([f"{c}=excluded.{c}" for c in cols])

    with _connect() as conn:
        _ensure_workspace(conn, req.workspace_id)
        conn.execute(
            f"""
            INSERT INTO {spec['table']} ({', '.join(all_cols)})
            VALUES ({placeholders})
            ON CONFLICT(workspace_id, {spec['pk']}) DO UPDATE SET {updates}
            """,
            [item_id, req.workspace_id, *vals, now],
        )
        conn.commit()
        row = conn.execute(
            f"SELECT * FROM {spec['table']} WHERE workspace_id = ? AND {spec['pk']} = ?",
            (req.workspace_id, item_id),
        ).fetchone()
    return {"saved": True, "kind": clean_kind, "item": dict(row)}


@router.delete("/masters/{kind}/{item_id}")
async def delete_master(
    kind: str,
    item_id: str,
    workspace_id: str = Query("jmfu2_process_house", max_length=64),
    authorization: str = Header("", alias="Authorization"),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(workspace_id, x_algorise_key, authorization)
    clean_kind = kind.strip().lower()
    spec = MASTER_TABLE_SPECS.get(clean_kind)
    if not spec:
        raise HTTPException(status_code=400, detail=f"Unsupported master kind: {kind}")
    with _connect() as conn:
        _ensure_workspace(conn, workspace_id)
        cur = conn.execute(
            f"DELETE FROM {spec['table']} WHERE workspace_id = ? AND {spec['pk']} = ?",
            (workspace_id, item_id.strip()),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail=f"{clean_kind} item {item_id} not found")
    return {"deleted": True, "kind": clean_kind, "item_id": item_id.strip()}


@router.get("/cameras")
async def list_cameras(
    workspace_id: str = Query("demo_process_house", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_workspace(conn, workspace_id)
        rows = conn.execute(
            "SELECT * FROM hrms_cameras WHERE workspace_id = ? ORDER BY camera_id ASC",
            (workspace_id,),
        ).fetchall()
    return {"workspace_id": workspace_id, "cameras": [dict(r) for r in rows]}


@router.post("/cameras")
async def upsert_camera(
    req: CameraCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    now = datetime.now(timezone.utc).isoformat()
    cam_id = req.camera_id.strip().upper()
    with _connect() as conn:
        _ensure_workspace(conn, req.workspace_id)
        conn.execute(
            """
            INSERT INTO hrms_cameras (camera_id, workspace_id, label, zone, rtsp_hint, status, last_heartbeat_at, created_at)
            VALUES (?, ?, ?, ?, ?, 'ONLINE', ?, ?)
            ON CONFLICT(camera_id) DO UPDATE SET label=excluded.label, zone=excluded.zone, rtsp_hint=excluded.rtsp_hint, status='ONLINE', last_heartbeat_at=excluded.last_heartbeat_at
            """,
            (cam_id, req.workspace_id, req.label.strip(), req.zone.strip(), req.rtsp_hint.strip(), now, now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM hrms_cameras WHERE camera_id = ?", (cam_id,)).fetchone()
    return {"registered": True, "camera": dict(row)}


@router.post("/cameras/{camera_id}/heartbeat")
async def heartbeat_camera(
    camera_id: str,
    workspace_id: str = Query("demo_process_house", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(workspace_id, x_algorise_key)
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE hrms_cameras SET status='ONLINE', last_heartbeat_at=? WHERE camera_id=? AND workspace_id=?",
            (now, camera_id.strip().upper(), workspace_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Camera node not found")
    return {"camera_id": camera_id.strip().upper(), "status": "ONLINE", "last_heartbeat_at": now}


@router.get("/attendance/punches")
async def list_punches(
    workspace_id: str = Query("demo_process_house", max_length=64),
    limit: int = Query(50, ge=1, le=200),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_workspace(conn, workspace_id)
        rows = conn.execute(
            "SELECT * FROM hrms_punches WHERE workspace_id = ? ORDER BY punched_at DESC LIMIT ?",
            (workspace_id, limit),
        ).fetchall()
    return {"workspace_id": workspace_id, "punches": [dict(r) for r in rows]}


@router.post("/attendance/punch")
async def record_attendance_punch(
    req: PunchCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    ptype = req.punch_type.strip().upper()
    if ptype not in ("IN", "OUT"):
        raise HTTPException(status_code=400, detail="punch_type must be IN or OUT")
    code = req.emp_code.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    raw_frame = req.frame_digest_or_data.strip() or f"{req.workspace_id}:{code}:{now}"
    frame_sha256 = hashlib.sha256(raw_frame.encode("utf-8", errors="ignore")).hexdigest()
    punch_id = f"PNC-{uuid.uuid4().hex[:8].upper()}"

    with _connect() as conn:
        _ensure_workspace(conn, req.workspace_id)
        emp = conn.execute(
            "SELECT emp_id, emp_code, full_name FROM hrms_employees WHERE workspace_id = ? AND (emp_code = ? OR legacy_code = ?)",
            (req.workspace_id, code, code),
        ).fetchone()
        if not emp:
            raise HTTPException(status_code=404, detail=f"Employee {code} not found in workspace")
        conn.execute(
            """
            INSERT INTO hrms_punches
            (punch_id, workspace_id, emp_id, emp_code, emp_name, punch_type, camera_id, source, confidence_pct, frame_sha256, punched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                punch_id,
                req.workspace_id,
                emp["emp_id"],
                emp["emp_code"],
                emp["full_name"],
                ptype,
                req.camera_id.strip().upper(),
                req.source.strip().upper(),
                round(req.confidence_pct, 2),
                frame_sha256,
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM hrms_punches WHERE punch_id = ?", (punch_id,)).fetchone()
    return {"recorded": True, "punch": dict(row)}


@router.get("/stock/items")
async def list_stock_items(
    workspace_id: str = Query("demo_process_house", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_workspace(conn, workspace_id)
        rows = conn.execute(
            "SELECT * FROM hrms_stock_items WHERE workspace_id = ? ORDER BY sku ASC",
            (workspace_id,),
        ).fetchall()
    return {"workspace_id": workspace_id, "items": [dict(r) for r in rows]}


@router.post("/stock/items")
async def create_stock_item(
    req: StockItemCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    sku = req.sku.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    item_id = f"stk_{uuid.uuid4().hex[:10]}"
    with _connect() as conn:
        _ensure_workspace(conn, req.workspace_id)
        try:
            conn.execute(
                """
                INSERT INTO hrms_stock_items
                (item_id, workspace_id, sku, item_name, category, unit, current_qty, reorder_level, unit_cost_inr, godown, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item_id,
                    req.workspace_id,
                    sku,
                    req.item_name.strip(),
                    req.category.strip(),
                    req.unit.strip(),
                    str(_dec(req.opening_qty)),
                    str(_dec(req.reorder_level)),
                    str(_dec(req.unit_cost_inr)),
                    req.godown.strip(),
                    now,
                ),
            )
            conn.commit()
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail=f"SKU {sku} already exists") from exc
        row = conn.execute("SELECT * FROM hrms_stock_items WHERE item_id = ?", (item_id,)).fetchone()
    return {"created": True, "item": dict(row)}


@router.get("/stock/movements")
async def list_stock_movements(
    workspace_id: str = Query("demo_process_house", max_length=64),
    limit: int = Query(50, ge=1, le=200),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_workspace(conn, workspace_id)
        rows = conn.execute(
            "SELECT * FROM hrms_stock_movements WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?",
            (workspace_id, limit),
        ).fetchall()
    return {"workspace_id": workspace_id, "movements": [dict(r) for r in rows]}


@router.post("/stock/movement")
async def post_stock_movement(
    req: StockMovementRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    mtype = req.mv_type.strip().upper()
    if mtype not in ("INWARD_GRN", "OUTWARD_GATEPASS"):
        raise HTTPException(status_code=400, detail="mv_type must be INWARD_GRN or OUTWARD_GATEPASS")
    sku = req.sku.strip().upper()
    delta = _dec(req.qty)
    now = datetime.now(timezone.utc).isoformat()
    mv_id = f"MV-{uuid.uuid4().hex[:8].upper()}"

    with _connect() as conn:
        _ensure_workspace(conn, req.workspace_id)
        conn.execute("BEGIN IMMEDIATE;")
        item = conn.execute(
            "SELECT * FROM hrms_stock_items WHERE workspace_id = ? AND sku = ?",
            (req.workspace_id, sku),
        ).fetchone()
        if not item:
            raise HTTPException(status_code=404, detail=f"SKU {sku} not found")
        current = _dec(item["current_qty"])
        new_qty = current + delta if mtype == "INWARD_GRN" else current - delta
        if new_qty < Decimal("0.00"):
            raise HTTPException(
                status_code=400,
                detail=f"Insufficient stock for {sku}: available {current}, requested outward {delta}",
            )
        conn.execute(
            "UPDATE hrms_stock_items SET current_qty = ?, updated_at = ? WHERE item_id = ?",
            (str(new_qty), now, item["item_id"]),
        )
        conn.execute(
            """
            INSERT INTO hrms_stock_movements
            (mv_id, workspace_id, item_id, sku, item_name, mv_type, qty, party_or_dept, ref_doc, balance_after, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                mv_id,
                req.workspace_id,
                item["item_id"],
                sku,
                item["item_name"],
                mtype,
                str(delta),
                req.party_or_dept.strip() or ("Supplier GRN" if mtype == "INWARD_GRN" else "Production Floor"),
                req.ref_doc.strip() or mv_id,
                str(new_qty),
                now,
            ),
        )
        conn.commit()
        mv = conn.execute("SELECT * FROM hrms_stock_movements WHERE mv_id = ?", (mv_id,)).fetchone()
    return {"posted": True, "movement": dict(mv), "new_balance": str(new_qty)}


@router.get("/payroll/runs")
async def list_payroll_runs(
    workspace_id: str = Query("demo_process_house", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_workspace(conn, workspace_id)
        rows = conn.execute(
            "SELECT run_id, workspace_id, month_yyyy_mm, employee_count, gross_total_inr, epf_total_inr, esic_total_inr, pt_total_inr, net_total_inr, created_at FROM hrms_payroll_runs WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 12",
            (workspace_id,),
        ).fetchall()
    return {"workspace_id": workspace_id, "runs": [dict(r) for r in rows]}


@router.post("/payroll/run")
async def compute_and_save_payroll(
    req: PayrollRunRequest,
    authorization: str = Header("", alias="Authorization"),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Computes deterministic statutory Indian payroll (Basic+HRA, 2.0x OT, EPF 12% cap 15k, ESIC 0.75%, PT 200)."""
    await _authorize_workspace(req.workspace_id, x_algorise_key, authorization)
    year, month = (int(x) for x in req.month_yyyy_mm.split("-"))
    month_days = calendar.monthrange(year, month)[1]
    month_start = f"{year:04d}-{month:02d}-01"
    next_y, next_m = (year + 1, 1) if month == 12 else (year, month + 1)
    next_month_start = f"{next_y:04d}-{next_m:02d}-01"

    with _connect() as conn:
        _ensure_workspace(conn, req.workspace_id)
        emps = conn.execute(
            "SELECT * FROM hrms_employees WHERE workspace_id = ? AND status = 'ACTIVE' ORDER BY emp_code ASC",
            (req.workspace_id,),
        ).fetchall()
        if not emps:
            raise HTTPException(status_code=400, detail="No active employees in workspace")

        # 2 batched GROUP BY queries using indexed date-range bounds (eliminates N+1 per-employee queries)
        punch_rows = conn.execute(
            """
            SELECT emp_code, COUNT(DISTINCT substr(punched_at, 1, 10)) AS punch_days
            FROM hrms_punches
            WHERE workspace_id = ? AND punched_at >= ? AND punched_at < ?
            GROUP BY emp_code
            """,
            (req.workspace_id, month_start, next_month_start),
        ).fetchall()
        punch_days_by_emp = {r["emp_code"]: int(r["punch_days"] or 0) for r in punch_rows}

        leave_rows = conn.execute(
            """
            SELECT emp_code, leave_type, SUM(days_count) AS total_days
            FROM hrms_leaves
            WHERE workspace_id = ? AND status = 'APPROVED' AND from_date >= ? AND from_date < ?
            GROUP BY emp_code, leave_type
            """,
            (req.workspace_id, month_start, next_month_start),
        ).fetchall()
        paid_leave_by_emp: Dict[str, float] = {}
        lop_by_emp: Dict[str, float] = {}
        for lv in leave_rows:
            ec = lv["emp_code"]
            days = float(lv["total_days"] or 0.0)
            if str(lv["leave_type"] or "").upper() in ("UNPAID", "LOP"):
                lop_by_emp[ec] = lop_by_emp.get(ec, 0.0) + days
            else:
                paid_leave_by_emp[ec] = paid_leave_by_emp.get(ec, 0.0) + days

        payslips: List[Dict[str, Any]] = []
        gross_total = Decimal("0.00")
        epf_total = Decimal("0.00")
        esic_total = Decimal("0.00")
        pt_total = Decimal("0.00")
        net_total = Decimal("0.00")

        for emp in emps:
            emp_code = emp["emp_code"]
            punch_days = punch_days_by_emp.get(emp_code, 0)
            paid_leave_days = paid_leave_by_emp.get(emp_code, 0.0)
            lop_days = lop_by_emp.get(emp_code, 0.0)

            if req.use_punches_only or (not req.workspace_id.startswith("demo_") and punch_days > 0):
                raw_paid = float(punch_days) + paid_leave_days
            else:
                raw_paid = float(max(punch_days, req.default_present_days))

            effective_paid_days = max(0.0, min(float(month_days), raw_paid - lop_days))
            paid_days_dec = Decimal(str(round(effective_paid_days, 2)))
            factor = paid_days_dec / Decimal(month_days)

            basic_full = _dec(emp["monthly_basic_inr"])
            earned_basic = (basic_full * factor).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
            earned_hra = (earned_basic * Decimal("0.40")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)

            ot_hrs = max(0.0, float(req.overtime_hours_by_emp.get(emp_code, 0.0) or 0.0))
            hourly_rate = basic_full / Decimal("208")
            overtime_inr = (hourly_rate * Decimal("2.0") * Decimal(str(ot_hrs))).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
            gross = earned_basic + earned_hra + overtime_inr

            epf_wage = min(earned_basic, Decimal("15000.00"))
            emp_epf = (epf_wage * Decimal("0.12")).quantize(TWOPLACES, rounding=ROUND_HALF_UP) if emp["pf_applicable"] else Decimal("0.00")
            pf_employer = emp_epf
            emp_esic = (gross * Decimal("0.0075")).quantize(TWOPLACES, rounding=ROUND_HALF_UP) if (emp["esic_applicable"] and gross <= Decimal("21000.00")) else Decimal("0.00")
            pt = Decimal("200.00") if gross >= Decimal("12000.00") else Decimal("0.00")
            net = gross - emp_epf - emp_esic - pt

            gross_total += gross
            epf_total += emp_epf
            esic_total += emp_esic
            pt_total += pt
            net_total += net

            payslips.append(
                {
                    "emp_code": emp["emp_code"],
                    "full_name": emp["full_name"],
                    "department": emp["department"],
                    "paid_days": round(effective_paid_days, 2),
                    "lop_days_deducted": round(lop_days, 2),
                    "overtime_hours": round(ot_hrs, 2),
                    "overtime_inr": str(overtime_inr),
                    "month_days": month_days,
                    "earned_basic_inr": str(earned_basic),
                    "earned_hra_inr": str(earned_hra),
                    "gross_inr": str(gross),
                    "epf_inr": str(emp_epf),
                    "pf_employer_inr": str(pf_employer),
                    "esic_inr": str(emp_esic),
                    "pt_inr": str(pt),
                    "net_payable_inr": str(net),
                }
            )

        run_id = f"PAY-{req.month_yyyy_mm.replace('-', '')}-{uuid.uuid4().hex[:6].upper()}"
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """
            INSERT INTO hrms_payroll_runs
            (run_id, workspace_id, month_yyyy_mm, employee_count, gross_total_inr, epf_total_inr, esic_total_inr, pt_total_inr, net_total_inr, payslips_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                req.workspace_id,
                req.month_yyyy_mm,
                len(payslips),
                str(gross_total),
                str(epf_total),
                str(esic_total),
                str(pt_total),
                str(net_total),
                json.dumps(payslips),
                now,
            ),
        )
        conn.commit()

    return {
        "run_id": run_id,
        "workspace_id": req.workspace_id,
        "month_yyyy_mm": req.month_yyyy_mm,
        "employee_count": len(payslips),
        "totals": {
            "gross_total_inr": str(gross_total),
            "epf_total_inr": str(epf_total),
            "esic_total_inr": str(esic_total),
            "pt_total_inr": str(pt_total),
            "net_total_inr": str(net_total),
        },
        "payslips": payslips,
    }


class LeaveCreateRequest(BaseModel):
    workspace_id: str = Field("demo_process_house", min_length=2, max_length=64)
    emp_code: str = Field(..., min_length=2, max_length=24)
    leave_type: str = Field("CASUAL", max_length=24)
    from_date: str = Field(..., min_length=8, max_length=20)
    to_date: str = Field(..., min_length=8, max_length=20)
    days_count: float = Field(1.0, gt=0.0, le=31.0)
    reason: str = Field("", max_length=240)


class LeaveDecisionRequest(BaseModel):
    workspace_id: str = Field("demo_process_house", min_length=2, max_length=64)
    status: str = Field(..., max_length=20)


@router.get("/leaves")
async def list_leaves(
    workspace_id: str = Query("demo_process_house", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_workspace(conn, workspace_id)
        rows = conn.execute(
            "SELECT * FROM hrms_leaves WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 50",
            (workspace_id,),
        ).fetchall()
    return {"workspace_id": workspace_id, "leaves": [dict(r) for r in rows]}


@router.post("/leaves")
async def create_leave_request(
    req: LeaveCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    code = req.emp_code.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    lid = f"LV-{uuid.uuid4().hex[:8].upper()}"
    with _connect() as conn:
        _ensure_workspace(conn, req.workspace_id)
        emp = conn.execute(
            "SELECT full_name FROM hrms_employees WHERE workspace_id = ? AND emp_code = ?",
            (req.workspace_id, code),
        ).fetchone()
        if not emp:
            raise HTTPException(status_code=404, detail=f"Employee {code} not found")
        conn.execute(
            """
            INSERT INTO hrms_leaves
            (leave_id, workspace_id, emp_code, emp_name, leave_type, from_date, to_date, days_count, reason, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)
            """,
            (lid, req.workspace_id, code, emp["full_name"], req.leave_type.strip().upper(), req.from_date.strip(), req.to_date.strip(), req.days_count, req.reason.strip(), now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM hrms_leaves WHERE leave_id = ?", (lid,)).fetchone()
    return {"created": True, "leave": dict(row)}


@router.patch("/leaves/{leave_id}")
async def update_leave_status(
    leave_id: str,
    req: LeaveDecisionRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    stg = req.status.strip().upper()
    if stg not in ("PENDING", "APPROVED", "REJECTED"):
        raise HTTPException(status_code=400, detail="status must be PENDING, APPROVED, or REJECTED")
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE hrms_leaves SET status = ? WHERE leave_id = ? AND workspace_id = ?",
            (stg, leave_id.strip().upper(), req.workspace_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Leave request not found")
        row = conn.execute("SELECT * FROM hrms_leaves WHERE leave_id = ?", (leave_id.strip().upper(),)).fetchone()
    return {"updated": True, "leave": dict(row)}


# ---------------------------------------------------------------------------
# Authenticated Cross-Device Portal State Auto-Sync (Phones <-> Desktop)
# ---------------------------------------------------------------------------

BUILTIN_PORTAL_CREDENTIALS = [
    {
        "roleKey": "developer",
        "roleLevel": 0,
        "roleLabel": "Developer (Platform Root)",
        "ids": ["developer@algorise-ai.com", "dev@algorise-ai.com", "developer", "dev"],
        "pass": "Dev@2026",
        "name": "Hardik Patel (Lead Developer)",
        "email": "developer@algorise-ai.com",
        "empCode": "EMP-001",
        "homePage": "index.html",
    },
    {
        "roleKey": "admin",
        "roleLevel": 1,
        "roleLabel": "Factory Owner (Admin)",
        "ids": ["owner@algorise-ai.com", "workspace@algorise-ai.com", "owner", "admin"],
        "pass": "Admin@1234",
        "name": "Factory Owner (Admin)",
        "email": "owner@algorise-ai.com",
        "empCode": "EMP-000",
        "homePage": "index.html",
    },
    {
        "roleKey": "manager",
        "roleLevel": 2,
        "roleLabel": "Senior Manager",
        "ids": ["anilraymanga@gmail.com", "anil", "anilraymanga", "manager@algorise-ai.com", "manager"],
        "pass": "Anil@1234",
        "passHash": "4741a3cecb32cdc3de7b3b543873c608a0a95c6ed1318a6638d7deb9875c4737",
        "name": "Anil Thakker (Senior Manager)",
        "email": "Anilraymanga@gmail.com",
        "empCode": "EMP-001",
        "homePage": "index.html",
    },
    {
        "roleKey": "incharge",
        "roleLevel": 3,
        "roleLabel": "Floor In-Charge",
        "ids": ["incharge@algorise-ai.com", "incharge"],
        "pass": "Incharge@123",
        "name": "Aman Sanjay Pandey (In-Charge)",
        "email": "incharge@algorise-ai.com",
        "empCode": "EMP-005",
        "homePage": "attendance.html",
    },
    {
        "roleKey": "supervisor",
        "roleLevel": 4,
        "roleLabel": "Shift Supervisor",
        "ids": ["supervisor", "superwisor", "supervisor@algorise-ai.com"],
        "pass": "123456",
        "name": "Diwakar Ray (Shift Supervisor)",
        "email": "supervisor",
        "empCode": "EMP-007",
        "homePage": "attendance.html",
    },
    {
        "roleKey": "employee",
        "roleLevel": 5,
        "roleLabel": "Employee Self-Service",
        "ids": ["employee@algorise-ai.com", "employee", "4829", "emp-002"],
        "pass": "Employee@123",
        "name": "Dheeraj Kumar Singh (Employee)",
        "email": "employee@algorise-ai.com",
        "empCode": "EMP-002",
        "homePage": "attendance-logs.html",
    },
    {
        "roleKey": "canteen",
        "roleLevel": 6,
        "roleLabel": "Canteen Operator",
        "ids": ["canteen@algorise-ai.com", "canteen"],
        "pass": "Canteen@123",
        "name": "Maheshbhai Counter #1 (Canteen)",
        "email": "canteen@algorise-ai.com",
        "empCode": "EMP-006",
        "homePage": "canteen.html",
    },
]

ROLE_HOME_MAP = {
    "developer": "index.html",
    "admin": "index.html",
    "manager": "index.html",
    "incharge": "attendance.html",
    "supervisor": "attendance.html",
    "employee": "attendance-logs.html",
    "canteen": "canteen.html",
}


class PortalAuthRequest(BaseModel):
    workspace_id: str = Field("jmfu2_process_house", min_length=2, max_length=64)
    user_id: str = Field(..., min_length=1, max_length=160)
    password: str = Field(..., min_length=1, max_length=160)


class PortalSyncPushRequest(BaseModel):
    workspace_id: str = Field("jmfu2_process_house", min_length=2, max_length=64)
    client_version: int = 0
    updated_by: str = Field("", max_length=120)
    skip_echo: bool = False
    state: Dict[str, Any] = Field(default_factory=dict)


def _portal_hmac_key() -> bytes:
    secret = str(get_settings().secret_key or "dev-secret-change-in-production")
    return hashlib.sha256(f"algorise-portal-sync:{secret}".encode("utf-8")).digest()


def _sign_portal_token(payload: Dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_portal_hmac_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def _verify_portal_token(token: str, expected_workspace: str) -> Optional[Dict[str, Any]]:
    try:
        parts = token.strip().split(".")
        if len(parts) != 2:
            return None
        b64, sig = parts
        expected_sig = hmac.new(_portal_hmac_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        pad = "=" * ((4 - len(b64) % 4) % 4)
        payload = json.loads(base64.urlsafe_b64decode(b64 + pad).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        if expected_workspace and payload.get("ws") != expected_workspace:
            return None
        return payload
    except Exception:
        return None


async def _authorize_portal_sync(workspace_id: str, authorization: str, x_algorise_key: str) -> Dict[str, Any]:
    clean_ws = (workspace_id or "jmfu2_process_house").strip()
    bearer = ""
    if authorization and authorization.lower().startswith("bearer "):
        bearer = authorization[7:].strip()
    if bearer:
        claims = _verify_portal_token(bearer, clean_ws)
        if claims:
            return claims
    if x_algorise_key:
        valid, _ = await verify_api_key(x_algorise_key)
        if valid:
            return {"ws": clean_ws, "roleKey": "admin", "roleLevel": 1, "uid": "api_key"}
    raise HTTPException(status_code=401, detail="Valid portal login session token required for sync")


def _rec_ts(rec: Dict[str, Any]) -> int:
    for k in ("_ts", "timestamp", "deletedAt"):
        v = rec.get(k)
        if isinstance(v, (int, float)) and v > 0:
            return int(v)
    for k in ("editedAt", "updatedAt", "aadhaarUploadedAt"):
        v = rec.get(k)
        if isinstance(v, str) and v:
            try:
                return int(datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp() * 1000)
            except Exception:
                pass
    return 0


def _merge_by_key(existing: List[Dict[str, Any]], incoming: List[Dict[str, Any]], key_field: str) -> List[Dict[str, Any]]:
    by_id: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for item in (existing or []):
        if not isinstance(item, dict):
            continue
        k = str(item.get(key_field) or "").strip()
        if not k:
            continue
        by_id[k] = dict(item)
        order.append(k)
    for item in (incoming or []):
        if not isinstance(item, dict):
            continue
        k = str(item.get(key_field) or "").strip()
        if not k:
            continue
        if k not in by_id:
            by_id[k] = dict(item)
            order.insert(0, k)
        else:
            cur = by_id[k]
            if _rec_ts(item) >= _rec_ts(cur):
                merged = dict(cur)
                merged.update(item)
                # Preserve existing photo unless explicitly cleared cleanly or replaced
                if "photoDataUrl" in item:
                    if item["photoDataUrl"] == "" and int(item.get("_photoTs", 0) or 0) < int(cur.get("_photoTs", 0) or 0):
                        merged["photoDataUrl"] = cur.get("photoDataUrl", "")
                elif cur.get("photoDataUrl"):
                    merged["photoDataUrl"] = cur["photoDataUrl"]
                by_id[k] = merged
    return [by_id[k] for k in order if k in by_id]


def _extract_tombstones(sources: List[Any]) -> Dict[str, int]:
    tomb_map: Dict[str, int] = {}
    for src in sources:
        if isinstance(src, dict):
            for tid, ts in src.items():
                tomb_map[str(tid)] = max(tomb_map.get(str(tid), 0), int(ts or 0))
        elif isinstance(src, list):
            for entry in src:
                if isinstance(entry, dict) and entry.get("id"):
                    tid = str(entry["id"])
                    tomb_map[tid] = max(tomb_map.get(tid, 0), int(entry.get("deletedAt", 0) or 0))
                elif isinstance(entry, str):
                    tomb_map[entry] = max(tomb_map.get(entry, 0), 1)
    return tomb_map


def _merge_portal_state(existing: Dict[str, Any], incoming: Dict[str, Any], role_key: str) -> Dict[str, Any]:
    out = dict(existing or {})
    inc = dict(incoming or {})
    is_privileged = role_key in ("developer", "admin", "manager")

    # Deletion tombstones for punches & master items so deletes propagate across all devices
    tomb_map = _extract_tombstones([out.get("deletedPunchIds") or [], inc.get("deletedPunchIds") or []])
    if tomb_map:
        out["deletedPunchIds"] = [{"id": k, "deletedAt": v} for k, v in list(tomb_map.items())[-500:]]

    master_tomb_map = _extract_tombstones([out.get("deletedMasterIds") or [], inc.get("deletedMasterIds") or []])
    if master_tomb_map:
        out["deletedMasterIds"] = [{"id": k, "deletedAt": v} for k, v in list(master_tomb_map.items())[-500:]]

    if "roster" in inc and isinstance(inc["roster"], list):
        out["roster"] = _merge_by_key(out.get("roster") or [], inc["roster"], "code")

    if "punches" in inc and isinstance(inc["punches"], list):
        merged_punches = _merge_by_key(out.get("punches") or [], inc["punches"], "id")
        merged_punches = [
            p for p in merged_punches
            if str(p.get("id") or "") not in tomb_map or _rec_ts(p) > tomb_map[str(p.get("id") or "")]
        ]
        merged_punches.sort(key=lambda x: int(x.get("timestamp") or 0), reverse=True)
        out["punches"] = merged_punches[:2000]
    elif tomb_map and isinstance(out.get("punches"), list):
        out["punches"] = [p for p in out["punches"] if str(p.get("id") or "") not in tomb_map]

    if "dailyMuster" in inc and isinstance(inc["dailyMuster"], dict):
        cur_muster = dict(out.get("dailyMuster") or {})
        for d_key, inc_rows in inc["dailyMuster"].items():
            if isinstance(inc_rows, list):
                cur_rows = cur_muster.get(d_key) or []
                cur_muster[str(d_key)] = _merge_by_key(cur_rows, inc_rows, "code")
        # Rolling 60-day retention cap so state_json never grows unboundedly
        iso_dates = [k for k in cur_muster.keys() if len(k) == 10 and k[4] == "-" and k[7] == "-"]
        if iso_dates:
            ref_date_str = max(max(iso_dates), datetime.now(timezone.utc).date().isoformat())
            try:
                cutoff = (datetime.fromisoformat(ref_date_str).date() - timedelta(days=60)).isoformat()
                cur_muster = {
                    k: v for k, v in cur_muster.items()
                    if not (len(k) == 10 and k[4] == "-" and k[7] == "-") or k >= cutoff
                }
            except Exception:
                pass
        if len(cur_muster) > 60:
            keep_keys = set(sorted(cur_muster.keys())[-60:])
            cur_muster = {k: v for k, v in cur_muster.items() if k in keep_keys}
        out["dailyMuster"] = cur_muster

    for arr_key, id_key in (
        ("shifts", "id"),
        ("companies", "id"),
        ("branches", "id"),
        ("departments", "id"),
        ("machines", "id"),
        ("designations", "id"),
        ("canteenLogs", "id"),
        ("leaves", "id"),
        ("stockInventory", "sku"),
        ("stockInward", "id"),
        ("stockOutward", "id"),
    ):
        is_master = arr_key in ("companies", "branches", "departments", "machines", "designations")
        if arr_key in inc and isinstance(inc[arr_key], list):
            merged_arr = _merge_by_key(out.get(arr_key) or [], inc[arr_key], id_key)
            if is_master and master_tomb_map:
                merged_arr = [
                    m for m in merged_arr
                    if str(m.get(id_key) or "") not in master_tomb_map
                    or _rec_ts(m) > master_tomb_map[str(m.get(id_key) or "")]
                ]
            out[arr_key] = merged_arr
        elif is_master and master_tomb_map and isinstance(out.get(arr_key), list):
            out[arr_key] = [
                m for m in out[arr_key]
                if str(m.get(id_key) or "") not in master_tomb_map
                or _rec_ts(m) > master_tomb_map[str(m.get(id_key) or "")]
            ]

    if is_privileged:
        if "userAccounts" in inc and isinstance(inc["userAccounts"], list):
            out["userAccounts"] = _merge_by_key(out.get("userAccounts") or [], inc["userAccounts"], "id")
        if "payrollRecords" in inc and isinstance(inc["payrollRecords"], list):
            out["payrollRecords"] = _merge_by_key(out.get("payrollRecords") or [], inc["payrollRecords"], "empCode")
        if "advances" in inc and isinstance(inc["advances"], list):
            out["advances"] = _merge_by_key(out.get("advances") or [], inc["advances"], "id")
        if "loans" in inc and isinstance(inc["loans"], list):
            out["loans"] = _merge_by_key(out.get("loans") or [], inc["loans"], "id")
        if "attendanceSettings" in inc and isinstance(inc["attendanceSettings"], dict):
            out["attendanceSettings"] = inc["attendanceSettings"]

    return out


def _scope_portal_state_for_role(state: Dict[str, Any], role_key: str) -> Dict[str, Any]:
    scoped = dict(state or {})
    if role_key not in ("developer", "admin", "manager"):
        scoped.pop("userAccounts", None)
        if role_key == "supervisor":
            scoped.pop("payrollRecords", None)
            scoped.pop("advances", None)
            scoped.pop("loans", None)
    return scoped


@router.post("/portal-auth")
async def portal_auth_login(req: PortalAuthRequest) -> Dict[str, Any]:
    ws = (req.workspace_id or "jmfu2_process_house").strip()
    norm_id = req.user_id.strip().lower()
    raw_pwd = req.password
    pwd_hash = hashlib.sha256(raw_pwd.encode("utf-8")).hexdigest()

    matched = None
    for acct in BUILTIN_PORTAL_CREDENTIALS:
        if norm_id in acct["ids"] and (raw_pwd == acct["pass"] or acct.get("passHash") == pwd_hash):
            matched = dict(acct)
            break

    if not matched:
        with _connect() as conn:
            row = conn.execute(
                "SELECT state_json FROM hrms_portal_sync WHERE workspace_id = ?",
                (ws,),
            ).fetchone()
        if row and row["state_json"]:
            try:
                saved_state = json.loads(row["state_json"])
                for dyn in saved_state.get("userAccounts") or []:
                    if dyn.get("active", True) is False:
                        continue
                    if str(dyn.get("email") or "").strip().lower() == norm_id and raw_pwd == str(dyn.get("pass") or ""):
                        rk = dyn.get("roleKey") or "employee"
                        matched = {
                            "roleKey": rk,
                            "roleLevel": int(dyn.get("roleLevel", 5)),
                            "roleLabel": dyn.get("roleLabel") or rk.title(),
                            "name": dyn.get("name") or norm_id,
                            "email": dyn.get("email"),
                            "empCode": dyn.get("empCode") or "EMP-002",
                            "homePage": ROLE_HOME_MAP.get(rk, "index.html"),
                        }
                        break
            except Exception:
                pass

    if not matched:
        is_emp_id = (norm_id.isdigit() and len(norm_id) in (4, 12)) or norm_id.startswith("emp-")
        if is_emp_id and raw_pwd == "Employee@123":
            matched = {
                "roleKey": "employee",
                "roleLevel": 5,
                "roleLabel": "Employee Self-Service",
                "name": f"Operator ({req.user_id.strip().upper()})",
                "email": req.user_id.strip().upper(),
                "empCode": req.user_id.strip().upper(),
                "homePage": "attendance-logs.html",
            }

    if not matched:
        raise HTTPException(status_code=401, detail="Invalid User ID or Password")

    exp = int(time.time()) + (30 * 24 * 3600)
    token = _sign_portal_token({
        "ws": ws,
        "roleKey": matched["roleKey"],
        "roleLevel": matched["roleLevel"],
        "uid": matched["email"],
        "exp": exp,
    })
    return {
        "authenticated": True,
        "workspace_id": ws,
        "sync_token": token,
        "expires_at": exp * 1000,
        "user": {
            "name": matched["name"],
            "email": matched["email"],
            "role": matched["roleLabel"],
            "roleKey": matched["roleKey"],
            "roleLevel": matched["roleLevel"],
            "roleLabel": matched["roleLabel"],
            "empCode": matched["empCode"],
            "homePage": matched["homePage"],
        },
    }


@router.get("/portal-sync")
async def pull_portal_sync(
    response: Response,
    workspace_id: str = Query("jmfu2_process_house", max_length=64),
    since_version: int = Query(0, ge=0),
    if_none_match: str = Header("", alias="If-None-Match"),
    authorization: str = Header("", alias="Authorization"),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Any:
    claims = await _authorize_portal_sync(workspace_id, authorization, x_algorise_key)
    ws = claims["ws"]
    role_key = claims.get("roleKey") or "employee"
    with _connect() as conn:
        if ws == "jmfu2_process_house":
            _ensure_workspace(conn, ws)
        row = conn.execute(
            "SELECT version, state_json, updated_by, updated_at FROM hrms_portal_sync WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
    if not row:
        return {"workspace_id": ws, "version": 0, "changed": False, "state": {}}
    ver = int(row["version"] or 1)
    etag = f'W/"{ws}-v{ver}-{role_key}"'
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "private, max-age=0, must-revalidate"
    if if_none_match and if_none_match.strip() == etag:
        return Response(
            status_code=304,
            headers={"ETag": etag, "Cache-Control": "private, max-age=0, must-revalidate"},
        )
    if since_version > 0 and ver <= since_version:
        return {"workspace_id": ws, "version": ver, "changed": False}
    try:
        parsed_state = json.loads(row["state_json"] or "{}")
    except Exception:
        parsed_state = {}
    return {
        "workspace_id": ws,
        "version": ver,
        "changed": True,
        "updated_by": row["updated_by"] or "",
        "updated_at": row["updated_at"],
        "state": _scope_portal_state_for_role(parsed_state, role_key),
    }


@router.post("/portal-sync")
async def push_portal_sync(
    req: PortalSyncPushRequest,
    skip_echo: bool = Query(False),
    authorization: str = Header("", alias="Authorization"),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    claims = await _authorize_portal_sync(req.workspace_id, authorization, x_algorise_key)
    ws = claims["ws"]
    role_key = claims.get("roleKey") or "employee"
    now = datetime.now(timezone.utc).isoformat()
    actor = req.updated_by.strip() or str(claims.get("uid") or role_key)
    want_skip_echo = bool(req.skip_echo or skip_echo)
    had_remote_updates = False
    with _connect() as conn:
        if ws == "jmfu2_process_house":
            _ensure_workspace(conn, ws)
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT version, state_json FROM hrms_portal_sync WHERE workspace_id = ?",
            (ws,),
        ).fetchone()
        if row:
            cur_ver = int(row["version"] or 1)
            had_remote_updates = cur_ver > int(req.client_version or 0)
            try:
                cur_state = json.loads(row["state_json"] or "{}")
            except Exception:
                cur_state = {}
            merged = _merge_portal_state(cur_state, req.state, role_key)
            new_ver = cur_ver + 1
            conn.execute(
                "UPDATE hrms_portal_sync SET version = ?, state_json = ?, updated_by = ?, updated_at = ? WHERE workspace_id = ?",
                (new_ver, json.dumps(merged, separators=(",", ":"), ensure_ascii=False), actor, now, ws),
            )
        else:
            merged = _merge_portal_state({}, req.state, role_key)
            new_ver = 1
            conn.execute(
                "INSERT INTO hrms_portal_sync (workspace_id, version, state_json, updated_by, updated_at) VALUES (?, ?, ?, ?, ?)",
                (ws, new_ver, json.dumps(merged, separators=(",", ":"), ensure_ascii=False), actor, now),
            )
        conn.commit()
    resp: Dict[str, Any] = {
        "ok": True,
        "workspace_id": ws,
        "version": new_ver,
        "updated_at": now,
    }
    if want_skip_echo and not had_remote_updates:
        resp["echo_skipped"] = True
    else:
        resp["state"] = _scope_portal_state_for_role(merged, role_key)
    return resp
