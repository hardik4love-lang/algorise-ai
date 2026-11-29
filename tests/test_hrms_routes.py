"""Tests for Algorise PeopleOS HRMS, CCTV Kiosk Attendance, Stock & Payroll (/api/v1/hrms/*)."""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture
def hrms_client(tmp_path, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("MIGRATE_ON_START", "false")
    monkeypatch.setenv("REDIS_REQUIRED", "false")
    monkeypatch.setenv("ENABLE_EMBEDDED_SCHEDULER", "false")

    import engine.hrms_routes as hr

    monkeypatch.setattr(hr, "HRMS_DB_PATH", tmp_path / "hrms_test.db")
    hr._init_hrms_db()

    from engine.main import app

    with TestClient(app) as client:
        yield client


def test_hrms_summary_employees_and_cameras(hrms_client):
    summary = hrms_client.get("/api/v1/hrms/summary?workspace_id=demo_unit_1").json()
    assert summary["kpis"]["active_employees"] == 5
    assert summary["kpis"]["cameras_online"] == 3
    assert summary["kpis"]["stock_skus"] == 4

    # Add a new employee and register a new CCTV node
    emp = hrms_client.post(
        "/api/v1/hrms/employees",
        json={
            "workspace_id": "demo_unit_1",
            "emp_code": "EMP-106",
            "full_name": "Suresh Patel",
            "department": "Weaving",
            "designation": "Loom Technician",
            "monthly_basic_inr": 15000.0,
            "pf_applicable": True,
            "esic_applicable": True,
        },
    )
    assert emp.status_code == 200
    assert emp.json()["employee"]["emp_code"] == "EMP-106"

    cam = hrms_client.post(
        "/api/v1/hrms/cameras",
        json={
            "workspace_id": "demo_unit_1",
            "camera_id": "CAM-WEAVE-04",
            "label": "Weaving Floor Kiosk",
            "zone": "Loom Wing C",
        },
    )
    assert cam.status_code == 200
    assert cam.json()["camera"]["status"] == "ONLINE"


def test_hrms_biometric_punch_stock_and_payroll(hrms_client):
    punch = hrms_client.post(
        "/api/v1/hrms/attendance/punch",
        json={
            "workspace_id": "demo_unit_2",
            "emp_code": "EMP-102",
            "punch_type": "IN",
            "camera_id": "CAM-GATE-01",
            "source": "WEBCAM_KIOSK",
            "frame_digest_or_data": "data:image/jpeg;base64,/9j/4AAQSkZJRg==",
            "confidence_pct": 99.1,
        },
    )
    assert punch.status_code == 200
    pdata = punch.json()["punch"]
    assert pdata["emp_code"] == "EMP-102"
    assert len(pdata["frame_sha256"]) == 64

    # Inward GRN adds quantity accurately
    inw = hrms_client.post(
        "/api/v1/hrms/stock/movement",
        json={
            "workspace_id": "demo_unit_2",
            "sku": "SKU-DYE-R12",
            "mv_type": "INWARD_GRN",
            "qty": 60,
            "party_or_dept": "Navkar Dyechem",
            "ref_doc": "GRN-402",
        },
    )
    assert inw.status_code == 200
    assert inw.json()["new_balance"] == "400.00"

    # Outward gatepass exceeding available stock MUST fail with 400
    over = hrms_client.post(
        "/api/v1/hrms/stock/movement",
        json={
            "workspace_id": "demo_unit_2",
            "sku": "SKU-DYE-R12",
            "mv_type": "OUTWARD_GATEPASS",
            "qty": 5000,
        },
    )
    assert over.status_code == 400

    # Statutory payroll computation returns deterministic EPF/ESIC/PT totals
    pay = hrms_client.post(
        "/api/v1/hrms/payroll/run",
        json={"workspace_id": "demo_unit_2", "month_yyyy_mm": "2026-11", "default_present_days": 30},
    )
    assert pay.status_code == 200
    body = pay.json()
    assert body["employee_count"] == 5
    assert float(body["totals"]["net_total_inr"]) > 50000
    # Verify non-demo production workspace requires API key
    unauth = hrms_client.get("/api/v1/hrms/summary?workspace_id=prod_acme")
    assert unauth.status_code == 401

    # Leave request lifecycle
    lv = hrms_client.post(
        "/api/v1/hrms/leaves",
        json={
            "workspace_id": "demo_unit_2",
            "emp_code": "EMP-102",
            "leave_type": "CASUAL",
            "from_date": "2026-12-01",
            "to_date": "2026-12-02",
            "days_count": 2.0,
            "reason": "Family event",
        },
    )
    assert lv.status_code == 200
    lid = lv.json()["leave"]["leave_id"]
    dec = hrms_client.patch(
        f"/api/v1/hrms/leaves/{lid}",
        json={"workspace_id": "demo_unit_2", "status": "APPROVED"},
    )
    assert dec.status_code == 200
    assert dec.json()["leave"]["status"] == "APPROVED"

    # Unpaid LOP leave & Overtime adjustment inside payroll
    lop = hrms_client.post(
        "/api/v1/hrms/leaves",
        json={
            "workspace_id": "demo_unit_2",
            "emp_code": "EMP-102",
            "leave_type": "LOP",
            "from_date": "2026-11-10",
            "to_date": "2026-11-12",
            "days_count": 3.0,
            "reason": "Unpaid absence",
        },
    ).json()["leave"]["leave_id"]
    hrms_client.patch(f"/api/v1/hrms/leaves/{lop}", json={"workspace_id": "demo_unit_2", "status": "APPROVED"})

    pay_lop = hrms_client.post(
        "/api/v1/hrms/payroll/run",
        json={
            "workspace_id": "demo_unit_2",
            "month_yyyy_mm": "2026-11",
            "default_present_days": 26,
            "overtime_hours_by_emp": {"EMP-102": 10.0},
        },
    ).json()
    emp_102 = next(p for p in pay_lop["payslips"] if p["emp_code"] == "EMP-102")
    assert emp_102["lop_days_deducted"] == 3.0
    assert emp_102["paid_days"] == 23.0
    assert float(emp_102["overtime_inr"]) > 0
    assert "reorder_recommendations" in hrms_client.get("/api/v1/hrms/summary?workspace_id=demo_unit_2").json()
