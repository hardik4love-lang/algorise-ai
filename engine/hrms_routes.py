"""
Algorise PeopleOS — HRMS, CCTV/Webcam Biometric Attendance, Godown Stock & Statutory Payroll API.

Mounted onto engine.main at /api/v1/hrms/* with multi-tenant SQLite WAL persistence
(respecting ALGORISE_DATA_DIR for Render persistent disks).
- Demo sandbox workspaces (`demo_*`) allow interactive live evaluation.
- Production workspaces require a valid `X-Algorise-Key`.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import os
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from engine.logging import get_logger
from engine.security import verify_api_key

logger = get_logger("algorise.hrms")
router = APIRouter(prefix="/api/v1/hrms", tags=["PeopleOS HRMS, CCTV & Stock"])

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("ALGORISE_DATA_DIR", str(ROOT_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
HRMS_DB_PATH = DATA_DIR / "hrms_people.db"

TWOPLACES = Decimal("0.01")


def _dec(val: Any) -> Decimal:
    return Decimal(str(val or "0")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def _connect() -> sqlite3.Connection:
    HRMS_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(HRMS_DB_PATH), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _init_hrms_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS hrms_workspaces (
                workspace_id TEXT PRIMARY KEY,
                company_name TEXT NOT NULL,
                branch_name TEXT NOT NULL DEFAULT 'Main Mill & Dispatch Unit',
                gstin TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS hrms_employees (
                emp_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                emp_code TEXT NOT NULL,
                full_name TEXT NOT NULL,
                department TEXT NOT NULL,
                designation TEXT NOT NULL,
                shift_name TEXT NOT NULL DEFAULT 'Day Shift A (08:30-19:00)',
                monthly_basic_inr TEXT NOT NULL,
                pf_applicable INTEGER NOT NULL DEFAULT 1,
                esic_applicable INTEGER NOT NULL DEFAULT 1,
                face_enrolled INTEGER NOT NULL DEFAULT 1,
                face_template_hash TEXT DEFAULT '',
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
            """
        )


_init_hrms_db()


async def _authorize_workspace(workspace_id: str, api_key: str) -> None:
    clean_ws = (workspace_id or "").strip()
    if clean_ws.startswith("demo_"):
        return
    if not api_key:
        raise HTTPException(status_code=401, detail="X-Algorise-Key required for production HRMS workspaces")
    valid, _ = await verify_api_key(api_key)
    if not valid:
        raise HTTPException(status_code=401, detail="Invalid X-Algorise-Key")


def _ensure_workspace(conn: sqlite3.Connection, workspace_id: str) -> None:
    existing = conn.execute(
        "SELECT workspace_id FROM hrms_workspaces WHERE workspace_id = ?",
        (workspace_id,),
    ).fetchone()
    if existing:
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


class EmployeeCreateRequest(BaseModel):
    workspace_id: str = Field("demo_process_house", min_length=2, max_length=64)
    emp_code: str = Field(..., min_length=2, max_length=24)
    full_name: str = Field(..., min_length=2, max_length=120)
    department: str = Field(..., min_length=2, max_length=64)
    designation: str = Field(..., min_length=2, max_length=64)
    shift_name: str = Field("Day Shift A (08:30-19:00)", max_length=64)
    monthly_basic_inr: float = Field(..., gt=0, le=5000000)
    pf_applicable: bool = True
    esic_applicable: bool = True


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
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(workspace_id, x_algorise_key)
    with _connect() as conn:
        _ensure_workspace(conn, workspace_id)
        ws = dict(conn.execute("SELECT * FROM hrms_workspaces WHERE workspace_id = ?", (workspace_id,)).fetchone())
        emp_count = conn.execute("SELECT COUNT(*) FROM hrms_employees WHERE workspace_id = ? AND status = 'ACTIVE'", (workspace_id,)).fetchone()[0]
        cam_online = conn.execute("SELECT COUNT(*) FROM hrms_cameras WHERE workspace_id = ? AND status = 'ONLINE'", (workspace_id,)).fetchone()[0]
        today = datetime.now(timezone.utc).date().isoformat()
        punches_today = conn.execute(
            "SELECT COUNT(DISTINCT emp_code) FROM hrms_punches WHERE workspace_id = ? AND punched_at LIKE ?",
            (workspace_id, f"{today}%"),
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
        },
        "reorder_recommendations": reorder_recs,
    }


@router.get("/employees")
async def list_employees(
    workspace_id: str = Query("demo_process_house", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(workspace_id, x_algorise_key)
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
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    now = datetime.now(timezone.utc).isoformat()
    emp_id = f"emp_{uuid.uuid4().hex[:10]}"
    code = req.emp_code.strip().upper()
    tpl_hash = hashlib.sha256(f"{req.workspace_id}:{code}".encode("utf-8")).hexdigest()[:16]
    basic = str(_dec(req.monthly_basic_inr))
    with _connect() as conn:
        _ensure_workspace(conn, req.workspace_id)
        try:
            conn.execute(
                """
                INSERT INTO hrms_employees
                (emp_id, workspace_id, emp_code, full_name, department, designation, shift_name,
                 monthly_basic_inr, pf_applicable, esic_applicable, face_enrolled, face_template_hash, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 'ACTIVE', ?)
                """,
                (
                    emp_id,
                    req.workspace_id,
                    code,
                    req.full_name.strip(),
                    req.department.strip(),
                    req.designation.strip(),
                    req.shift_name.strip(),
                    basic,
                    1 if req.pf_applicable else 0,
                    1 if req.esic_applicable else 0,
                    tpl_hash,
                    now,
                ),
            )
            conn.commit()
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail=f"Employee code {code} already exists") from exc
        row = conn.execute("SELECT * FROM hrms_employees WHERE emp_id = ?", (emp_id,)).fetchone()
    return {"created": True, "employee": dict(row)}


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
            "SELECT emp_id, emp_code, full_name FROM hrms_employees WHERE workspace_id = ? AND emp_code = ?",
            (req.workspace_id, code),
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
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    """Computes deterministic statutory Indian payroll (Basic+HRA, EPF 12% cap 15k, ESIC 0.75%, PT 200)."""
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    year, month = (int(x) for x in req.month_yyyy_mm.split("-"))
    month_days = calendar.monthrange(year, month)[1]

    with _connect() as conn:
        _ensure_workspace(conn, req.workspace_id)
        emps = conn.execute(
            "SELECT * FROM hrms_employees WHERE workspace_id = ? AND status = 'ACTIVE' ORDER BY emp_code ASC",
            (req.workspace_id,),
        ).fetchall()
        if not emps:
            raise HTTPException(status_code=400, detail="No active employees in workspace")

        payslips: List[Dict[str, Any]] = []
        gross_total = Decimal("0.00")
        epf_total = Decimal("0.00")
        esic_total = Decimal("0.00")
        pt_total = Decimal("0.00")
        net_total = Decimal("0.00")

        for emp in emps:
            punch_days = conn.execute(
                "SELECT COUNT(DISTINCT substr(punched_at, 1, 10)) FROM hrms_punches WHERE workspace_id = ? AND emp_code = ? AND punched_at LIKE ?",
                (req.workspace_id, emp["emp_code"], f"{req.month_yyyy_mm}%"),
            ).fetchone()[0]
            leave_rows = conn.execute(
                "SELECT leave_type, days_count FROM hrms_leaves WHERE workspace_id = ? AND emp_code = ? AND status = 'APPROVED' AND from_date LIKE ?",
                (req.workspace_id, emp["emp_code"], f"{req.month_yyyy_mm}%"),
            ).fetchall()
            paid_leave_days = sum(float(lv["days_count"] or 0.0) for lv in leave_rows if str(lv["leave_type"] or "").upper() not in ("UNPAID", "LOP"))
            lop_days = sum(float(lv["days_count"] or 0.0) for lv in leave_rows if str(lv["leave_type"] or "").upper() in ("UNPAID", "LOP"))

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

            ot_hrs = max(0.0, float(req.overtime_hours_by_emp.get(emp["emp_code"], 0.0) or 0.0))
            hourly_rate = basic_full / Decimal("208")
            overtime_inr = (hourly_rate * Decimal("1.5") * Decimal(str(ot_hrs))).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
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
