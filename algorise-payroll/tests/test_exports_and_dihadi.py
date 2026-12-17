"""
Unit Tests for Daily Wage (Dihadi) and Compliance Export Engines
Verifies EPFO ECR format, ESIC format, Tally XML, and contract labour calculations.
"""

import pytest
from app.services.daily_wage_engine import DailyWageCalculationEngine
from app.services.compliance_export_engine import ComplianceExportEngine


def test_dihadi_calculation_with_kharchi_and_bocw():
    """
    Test daily wage calculation for construction / factory workers with kharchi deductions.
    """
    res = DailyWageCalculationEngine.calculate_dihadi_payout(
        worker_id="LABOUR-101",
        worker_name="Ramesh Kumar",
        daily_rate=700.0,
        full_days_worked=24.0,
        half_days_worked=2.0,  # 24 + 1 = 25 effective days
        overtime_hours=10.0,
        kharchi_advances_drawn=2000.0,
        bocw_cess_applicable=True,
        food_allowance_daily=50.0
    )
    # Effective days = 25.0
    assert res["muster_summary"]["effective_payable_days"] == 25.0
    # Base wage = 25 * 700 = 17,500
    assert res["earnings"]["base_wage"] == 17500.0
    # Overtime hourly = 700 / 8 = 87.5; 10 hrs * 1.5 * 87.5 = 1,312.50
    assert res["earnings"]["overtime_pay"] == 1312.50
    # Food allowance = 25 * 50 = 1,250
    assert res["earnings"]["food_allowance"] == 1250.0
    # Gross = 17500 + 1312.5 + 1250 = 20,062.50
    assert res["earnings"]["gross_dihadi_total"] == 20062.50
    # BOCW 1% = 200.62; Kharchi = 2000; Total = 2,200.62
    assert res["deductions"]["bocw_welfare"] == 200.62
    # Net = 20062.50 - 2200.62 = 17861.88
    assert abs(res["net_dihadi_payout"] - 17861.88) < 0.1


def test_epfo_ecr_format_generation():
    """
    Test generation of official #~# delimited EPFO ECR text format.
    """
    records = [
        {
            "uan": "100123456789",
            "name": "Rahul Sharma",
            "gross_wages": 45000,
            "epf_wages": 15000,
            "eps_wages": 15000,
            "edli_wages": 15000,
            "ee_pf": 1800,
            "er_eps": 1250,
            "er_pf": 550,
            "lop_days": 1
        }
    ]
    ecr_txt = ComplianceExportEngine.generate_epfo_ecr_txt(records)
    expected_line = "100123456789#~#Rahul Sharma#~#45000#~#15000#~#15000#~#15000#~#1800#~#1250#~#550#~#1#~#0"
    assert ecr_txt == expected_line


def test_tally_and_bank_exports():
    """
    Test Tally XML and Bank CSV export generation.
    """
    records = [
        {"account_number": "50100012345678", "net_pay": 59722.15, "name": "Rahul Sharma", "ifsc": "HDFC0000001"}
    ]
    bank_csv = ComplianceExportEngine.generate_bank_salary_file(records, bank="HDFC")
    assert "HDFC0000001" in bank_csv
    assert "59722.15" in bank_csv

    tally_xml = ComplianceExportEngine.generate_tally_payroll_xml(records)
    assert "<TALLYREQUEST>Import Data</TALLYREQUEST>" in tally_xml
    assert "-59722.15" in tally_xml


def test_ecr_name_sanitization_esic_reason_blanking_and_textile_piece_rate():
    """Verify EPFO ECR name sanitization, ESIC Last Working Day blanking for active code 0, and 2x Factory OT piece-rate."""
    ecr = ComplianceExportEngine.generate_epfo_ecr_txt([
        {"uan": "1012-3456-7890", "name": "Ramesh, Patel (Unit-2)!", "gross_wages": 18500, "epf_wages": 15000, "eps_wages": 15000, "edli_wages": 15000, "ee_pf": 1800, "er_eps": 1250, "er_pf": 550, "lop_days": 2.4}
    ], strict_uan=True)
    assert ecr == "101234567890#~#Ramesh Patel Unit#~#18500#~#15000#~#15000#~#15000#~#1800#~#1250#~#550#~#2#~#0"

    esic_csv = ComplianceExportEngine.generate_esic_monthly_csv([
        {"esic_number": "3712345678", "name": "Sonu Kaushal", "payable_days": 26, "gross_wages": 15800, "reason_code": "0", "last_working_day": "30/10/2026"}
    ])
    assert '"3712345678","Sonu Kaushal",26,15800,0,""' in esic_csv

    piece = DailyWageCalculationEngine.calculate_textile_piece_rate_payout(
        worker_id="FLD-01",
        worker_name="Sonu Kaushal",
        units_completed=2000,
        rate_per_unit=3.0,
        shifts_worked=26,
        min_daily_wage=475.0,
        overtime_hours=8.0,
        kharchi_advances=1500.0,
        pt_deduction=0.0
    )
    assert piece["piece_earned"] == 6000.0
    assert piece["floor_applied"] is True
    assert piece["overtime_pay_2x"] == 950.0  # (475/8) * 2 * 8 = 950
    assert piece["net_payable"] == (12350.0 + 950.0 - 1500.0)
