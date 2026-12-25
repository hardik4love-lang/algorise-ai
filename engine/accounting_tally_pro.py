"""
Algorise BooksOS TallyPro Engine — Complete Tally.ERP 9 (Rel 6.6) & TallyPrime (1.0–6.0) Parity.

Adds all enterprise modules cleanly on top of `books_os.db`:
- 28 Official Tally Accounting Groups & Custom Sub-Groups
- Voucher Alteration with MCA Rule 11(g) Field/Line Diffs, Optional/Memorandum/Reversing Scenarios
- F11 Controls, Period Lock (`books_locked_before`), Financial Year Split & Balance Carry-Forward
- Bill-by-Bill Tracking (`New Ref`/`Agst Ref`/`Advance`), Overdue Interest Calculation & Posting
- Multi-Currency Masters, Daily Exchange Rates, Realized & AS-11 Unrealized Forex Gain/Loss
- Cost Categories & Cost Centres Profitability, Budgets & Variance Analysis
- Banking: Bank Reconciliation Statement (BRS), CSV Bank Feed Auto-Match, Cheque Books/Register/Print, PDC Maturity
- Warehousing & Manufacturing: Unlimited Godowns, Stock Journal (`Alt+F7`), Batch/Mfg/Expiry Alerts,
  Price Levels, Bill of Materials (BOM) & Manufacturing Journal, Physical Stock Verification,
  Complete Order Cycle (`PO`/`SO`/`GRN`/`Delivery Note`/`Rejection In-Out`), Inventory Analytics
- Statutory India: TDS (`194C/194J/194H/194I/194Q/206AA`) + Form 26Q + ITNS 281 Challan, TCS `206C(1H)`,
  GST RCM, Composition `CMP-08`, Rule 88A GST Set-off, HSN Table 12, NIC E-Way Bill JSON
- Native BooksOS Payroll: Employees, Pay Heads, Attendance, EPF/ESI/PT/TDS Computation, Payslips & Journal Posting
- Complete Financial Statements: Trading & P&L, Vertical/Horizontal Balance Sheet, Cash Flow, Funds Flow,
  Financial Ratios, AR/AP Ageing, Filtered Day Book, UTF-8 BOM Excel CSV Exporter
- Multi-User RBAC (`OWNER`, `ACCOUNTANT`, `DATA_ENTRY`, `CA_AUDITOR`), WhatsApp Quick-Share & Sample Seeder
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import secrets
import sqlite3
import urllib.parse
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple

from engine.accounting import (
    TWOPLACES,
    ZERO,
    AccountingError,
    AccountingStore,
    STANDARD_TALLY_GROUPS,
    _parse_iso_date,
    to_decimal,
)
from engine.accounting_commercial import _hash_pin, _verify_pin, ensure_commercial_schema

# 28 Official Tally Groups (15 Primary + 13 Secondary)
TALLY_28_GROUP_META: List[Dict[str, Any]] = [
    # 15 Primary
    {"name": "Branch / Divisions", "parent": "", "nature": "LIABILITY", "primary": 1, "gp": 0, "sched": "Reserves & Surplus / Branch"},
    {"name": "Capital Account", "parent": "", "nature": "LIABILITY", "primary": 1, "gp": 0, "sched": "Shareholders Funds"},
    {"name": "Current Assets", "parent": "", "nature": "ASSET", "primary": 1, "gp": 0, "sched": "Current Assets"},
    {"name": "Current Liabilities", "parent": "", "nature": "LIABILITY", "primary": 1, "gp": 0, "sched": "Current Liabilities"},
    {"name": "Direct Expenses", "parent": "", "nature": "EXPENSE", "primary": 1, "gp": 1, "sched": "Cost of Materials / Direct"},
    {"name": "Direct Incomes", "parent": "", "nature": "INCOME", "primary": 1, "gp": 1, "sched": "Other Operating Revenue"},
    {"name": "Fixed Assets", "parent": "", "nature": "ASSET", "primary": 1, "gp": 0, "sched": "Property, Plant & Equipment"},
    {"name": "Indirect Expenses", "parent": "", "nature": "EXPENSE", "primary": 1, "gp": 0, "sched": "Other Expenses"},
    {"name": "Indirect Incomes", "parent": "", "nature": "INCOME", "primary": 1, "gp": 0, "sched": "Other Income"},
    {"name": "Investments", "parent": "", "nature": "ASSET", "primary": 1, "gp": 0, "sched": "Non-Current / Current Investments"},
    {"name": "Loans (Liability)", "parent": "", "nature": "LIABILITY", "primary": 1, "gp": 0, "sched": "Borrowings"},
    {"name": "Misc. Expenses (ASSET)", "parent": "", "nature": "ASSET", "primary": 1, "gp": 0, "sched": "Other Non-Current Assets"},
    {"name": "Purchase Accounts", "parent": "", "nature": "EXPENSE", "primary": 1, "gp": 1, "sched": "Purchases of Stock-in-Trade"},
    {"name": "Sales Accounts", "parent": "", "nature": "INCOME", "primary": 1, "gp": 1, "sched": "Revenue from Operations"},
    {"name": "Suspense A/c", "parent": "", "nature": "LIABILITY", "primary": 1, "gp": 0, "sched": "Suspense / Unclassified"},
    # 13 Secondary
    {"name": "Reserves & Surplus", "parent": "Capital Account", "nature": "LIABILITY", "primary": 0, "gp": 0, "sched": "Reserves & Surplus"},
    {"name": "Bank OD A/c", "parent": "Loans (Liability)", "nature": "LIABILITY", "primary": 0, "gp": 0, "sched": "Short-Term Borrowings"},
    {"name": "Secured Loans", "parent": "Loans (Liability)", "nature": "LIABILITY", "primary": 0, "gp": 0, "sched": "Long-Term Borrowings"},
    {"name": "Unsecured Loans", "parent": "Loans (Liability)", "nature": "LIABILITY", "primary": 0, "gp": 0, "sched": "Unsecured Borrowings"},
    {"name": "Duties & Taxes", "parent": "Current Liabilities", "nature": "LIABILITY", "primary": 0, "gp": 0, "sched": "Statutory Payables"},
    {"name": "Provisions", "parent": "Current Liabilities", "nature": "LIABILITY", "primary": 0, "gp": 0, "sched": "Short-Term Provisions"},
    {"name": "Sundry Creditors", "parent": "Current Liabilities", "nature": "LIABILITY", "primary": 0, "gp": 0, "sched": "Trade Payables"},
    {"name": "Bank Accounts", "parent": "Current Assets", "nature": "ASSET", "primary": 0, "gp": 0, "sched": "Cash & Cash Equivalents"},
    {"name": "Cash-in-Hand", "parent": "Current Assets", "nature": "ASSET", "primary": 0, "gp": 0, "sched": "Cash & Cash Equivalents"},
    {"name": "Deposits (Asset)", "parent": "Current Assets", "nature": "ASSET", "primary": 0, "gp": 0, "sched": "Security Deposits"},
    {"name": "Loans & Advances (Asset)", "parent": "Current Assets", "nature": "ASSET", "primary": 0, "gp": 0, "sched": "Short-Term Loans & Advances"},
    {"name": "Stock-in-Hand", "parent": "Current Assets", "nature": "ASSET", "primary": 0, "gp": 0, "sched": "Inventories"},
    {"name": "Sundry Debtors", "parent": "Current Assets", "nature": "ASSET", "primary": 0, "gp": 0, "sched": "Trade Receivables"},
]

TDS_SECTIONS_PRO: Dict[str, Dict[str, Any]] = {
    "194C_1": {"label": "Sec 194C — Contractor (Individual/HUF)", "rate": Decimal("1.00"), "nopan_rate": Decimal("20.00"), "single_limit": Decimal("30000.00"), "agg_limit": Decimal("100000.00")},
    "194C_2": {"label": "Sec 194C — Contractor (Company/Firm)", "rate": Decimal("2.00"), "nopan_rate": Decimal("20.00"), "single_limit": Decimal("30000.00"), "agg_limit": Decimal("100000.00")},
    "194J_PROF": {"label": "Sec 194J(b) — Professional Fees", "rate": Decimal("10.00"), "nopan_rate": Decimal("20.00"), "single_limit": Decimal("30000.00"), "agg_limit": Decimal("30000.00")},
    "194J_TECH": {"label": "Sec 194J(a) — Technical Services / Royalty", "rate": Decimal("2.00"), "nopan_rate": Decimal("20.00"), "single_limit": Decimal("30000.00"), "agg_limit": Decimal("30000.00")},
    "194H": {"label": "Sec 194H — Commission / Brokerage", "rate": Decimal("5.00"), "nopan_rate": Decimal("20.00"), "single_limit": Decimal("15000.00"), "agg_limit": Decimal("15000.00")},
    "194I_PLANT": {"label": "Sec 194I(a) — Rent Plant & Machinery", "rate": Decimal("2.00"), "nopan_rate": Decimal("20.00"), "single_limit": Decimal("240000.00"), "agg_limit": Decimal("240000.00")},
    "194I_LAND": {"label": "Sec 194I(b) — Rent Land & Building", "rate": Decimal("10.00"), "nopan_rate": Decimal("20.00"), "single_limit": Decimal("240000.00"), "agg_limit": Decimal("240000.00")},
    "194Q": {"label": "Sec 194Q — Purchase of Goods > 50L", "rate": Decimal("0.10"), "nopan_rate": Decimal("5.00"), "single_limit": Decimal("5000000.00"), "agg_limit": Decimal("5000000.00")},
    "206AA": {"label": "Sec 206AA — No PAN Higher Deduction", "rate": Decimal("20.00"), "nopan_rate": Decimal("20.00"), "single_limit": Decimal("0.00"), "agg_limit": Decimal("0.00")},
}

VALID_RBAC_ROLES = {"OWNER", "ACCOUNTANT", "DATA_ENTRY", "CA_AUDITOR"}

RBAC_FORBIDDEN_BY_ROLE: Dict[str, set] = {
    "OWNER": set(),
    "ACCOUNTANT": {"controls_write", "split_fy", "users_manage", "billing_write"},
    "DATA_ENTRY": {
        "controls_write", "split_fy", "users_manage", "billing_write",
        "voucher_alter", "voucher_cancel", "regularize", "tds_challan",
        "payroll_run", "payroll_post", "brs_reconcile",
    },
    "CA_AUDITOR": {
        "controls_write", "split_fy", "users_manage", "billing_write",
        "voucher_create", "voucher_alter", "voucher_cancel", "regularize",
        "master_write", "tds_post", "tds_challan", "tcs_post",
        "payroll_write", "payroll_run", "payroll_post", "brs_reconcile",
        "inventory_write", "order_write", "seed_sample",
    },
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _q2(val: Any) -> Decimal:
    return to_decimal(val).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def _q4(val: Any) -> Decimal:
    if isinstance(val, Decimal):
        return val.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    cleaned = str(val or "0").replace(",", "").strip()
    return Decimal(cleaned or "0").quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _fiscal_quarter(iso_dt: str) -> str:
    d = _parse_iso_date(iso_dt)
    if 4 <= d.month <= 6:
        return "Q1"
    if 7 <= d.month <= 9:
        return "Q2"
    if 10 <= d.month <= 12:
        return "Q3"
    return "Q4"


def _add_cols_if_missing(conn: sqlite3.Connection, table: str, cols: Tuple[Tuple[str, str], ...]) -> None:
    existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for col_name, col_def in cols:
        if col_name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")


def ensure_tally_pro_schema(store: AccountingStore) -> None:
    """Idempotently create all TallyPro tables and extend legacy columns safely."""
    ensure_commercial_schema(store)
    db_key = str(store.db_path)
    if getattr(store, "_tpro_schema_ready_path", None) == db_key:
        return
    with store._connect() as conn:
        _add_cols_if_missing(conn, "ledgers", (
            ("parent_group_id", "INTEGER DEFAULT 0"),
            ("credit_days", "INTEGER DEFAULT 30"),
            ("credit_limit", "TEXT DEFAULT '0.00'"),
            ("pan", "TEXT DEFAULT ''"),
            ("tds_applicable", "INTEGER DEFAULT 0"),
            ("tds_default_section", "TEXT DEFAULT 'NONE'"),
            ("tcs_applicable", "INTEGER DEFAULT 0"),
            ("price_level", "TEXT DEFAULT 'STANDARD'"),
            ("currency_code", "TEXT DEFAULT 'INR'"),
            ("interest_enabled", "INTEGER DEFAULT 0"),
        ))
        _add_cols_if_missing(conn, "stock_items", (
            ("stock_category", "TEXT DEFAULT 'Primary'"),
            ("alt_unit", "TEXT DEFAULT ''"),
            ("unit_conversion_factor", "TEXT DEFAULT '1.0000'"),
            ("reorder_level", "TEXT DEFAULT '0.00'"),
            ("min_order_qty", "TEXT DEFAULT '0.00'"),
            ("valuation_method", "TEXT DEFAULT 'WEIGHTED_AVG'"),
            ("enable_batches", "INTEGER DEFAULT 0"),
        ))
        _add_cols_if_missing(conn, "stock_movements", (
            ("godown", "TEXT DEFAULT 'Main Location'"),
            ("batch_no", "TEXT DEFAULT ''"),
            ("mfg_date", "TEXT DEFAULT ''"),
            ("expiry_date", "TEXT DEFAULT ''"),
            ("alt_qty", "TEXT DEFAULT '0.00'"),
            ("discount_pct", "TEXT DEFAULT '0.00'"),
            ("discount_amt", "TEXT DEFAULT '0.00'"),
        ))
        _add_cols_if_missing(conn, "invoice_items", (
            ("godown", "TEXT DEFAULT 'Main Location'"),
            ("batch_no", "TEXT DEFAULT ''"),
            ("discount_pct", "TEXT DEFAULT '0.00'"),
            ("discount_amt", "TEXT DEFAULT '0.00'"),
            ("alt_qty", "TEXT DEFAULT '0.00'"),
            ("alt_unit", "TEXT DEFAULT ''"),
        ))
        _add_cols_if_missing(conn, "einvoices", (
            ("transporter_id", "TEXT DEFAULT ''"),
            ("transporter_name", "TEXT DEFAULT ''"),
            ("transport_mode", "TEXT DEFAULT '1'"),
            ("vehicle_no", "TEXT DEFAULT ''"),
            ("vehicle_type", "TEXT DEFAULT 'R'"),
            ("distance_km", "INTEGER DEFAULT 0"),
            ("supply_type", "TEXT DEFAULT 'O'"),
            ("sub_supply_type", "TEXT DEFAULT '1'"),
        ))
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS books_tally_groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                name TEXT NOT NULL,
                parent_group TEXT DEFAULT '',
                nature TEXT NOT NULL,
                is_primary INTEGER NOT NULL DEFAULT 0,
                is_reserved INTEGER NOT NULL DEFAULT 1,
                affects_gross_profit INTEGER NOT NULL DEFAULT 0,
                schedule_iii_head TEXT DEFAULT '',
                UNIQUE(company_id, name)
            );
            CREATE TABLE IF NOT EXISTS books_tally_company_controls (
                company_id TEXT PRIMARY KEY,
                books_locked_before TEXT DEFAULT '',
                fy_start TEXT DEFAULT '2026-04-01',
                fy_end TEXT DEFAULT '2027-03-31',
                base_currency TEXT DEFAULT 'INR',
                gst_reg_type TEXT DEFAULT 'REGULAR',
                composition_rate_pct TEXT DEFAULT '1.00',
                tds_enabled INTEGER NOT NULL DEFAULT 1,
                tan_number TEXT DEFAULT '',
                deductor_type TEXT DEFAULT 'COMPANY',
                tcs_enabled INTEGER NOT NULL DEFAULT 0,
                enable_godowns INTEGER NOT NULL DEFAULT 1,
                enable_batches INTEGER NOT NULL DEFAULT 1,
                enable_cost_centres INTEGER NOT NULL DEFAULT 1,
                enable_multi_currency INTEGER NOT NULL DEFAULT 1,
                enable_payroll INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS books_tally_bill_allocations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                voucher_id TEXT NOT NULL,
                ledger_name TEXT NOT NULL,
                bill_ref TEXT NOT NULL,
                bill_type TEXT NOT NULL,
                dr_cr TEXT NOT NULL,
                amount TEXT NOT NULL,
                currency_code TEXT DEFAULT 'INR',
                exchange_rate TEXT DEFAULT '1.000000',
                bill_date TEXT NOT NULL,
                credit_days INTEGER NOT NULL DEFAULT 30,
                due_date TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS books_tally_interest_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                ledger_name TEXT NOT NULL,
                rate_pct_pa TEXT NOT NULL DEFAULT '18.00',
                interest_style TEXT NOT NULL DEFAULT '365_DAY',
                balance_type TEXT NOT NULL DEFAULT 'DEBIT_ONLY',
                applicability TEXT NOT NULL DEFAULT 'PAST_DUE_DATE',
                grace_days INTEGER NOT NULL DEFAULT 0,
                compound_freq TEXT NOT NULL DEFAULT 'NONE',
                UNIQUE(company_id, ledger_name)
            );
            CREATE TABLE IF NOT EXISTS books_tally_currencies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                code TEXT NOT NULL,
                symbol TEXT NOT NULL,
                formal_name TEXT DEFAULT '',
                decimal_places INTEGER NOT NULL DEFAULT 2,
                is_base INTEGER NOT NULL DEFAULT 0,
                UNIQUE(company_id, code)
            );
            CREATE TABLE IF NOT EXISTS books_tally_forex_rates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                currency_code TEXT NOT NULL,
                rate_date TEXT NOT NULL,
                std_rate TEXT NOT NULL,
                buying_rate TEXT NOT NULL,
                selling_rate TEXT NOT NULL,
                UNIQUE(company_id, currency_code, rate_date)
            );
            CREATE TABLE IF NOT EXISTS books_tally_cost_categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                name TEXT NOT NULL,
                allocate_revenue INTEGER NOT NULL DEFAULT 1,
                allocate_non_revenue INTEGER NOT NULL DEFAULT 0,
                UNIQUE(company_id, name)
            );
            CREATE TABLE IF NOT EXISTS books_tally_cost_centres (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                category_name TEXT NOT NULL DEFAULT 'Primary Cost Category',
                name TEXT NOT NULL,
                parent_centre TEXT DEFAULT '',
                UNIQUE(company_id, name)
            );
            CREATE TABLE IF NOT EXISTS books_tally_cost_allocations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                voucher_id TEXT NOT NULL,
                entry_index INTEGER NOT NULL DEFAULT 0,
                ledger_name TEXT NOT NULL,
                category_name TEXT NOT NULL,
                centre_name TEXT NOT NULL,
                dr_cr TEXT NOT NULL,
                amount TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS books_tally_budgets (
                budget_id TEXT PRIMARY KEY,
                company_id TEXT NOT NULL,
                name TEXT NOT NULL,
                period_from TEXT NOT NULL,
                period_to TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(company_id, name)
            );
            CREATE TABLE IF NOT EXISTS books_tally_budget_lines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                budget_id TEXT NOT NULL,
                company_id TEXT NOT NULL,
                target_type TEXT NOT NULL,
                target_name TEXT NOT NULL,
                budget_type TEXT NOT NULL DEFAULT 'ON_NET_TXNS',
                amount TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS books_tally_bank_reconciliation (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                voucher_id TEXT NOT NULL,
                bank_ledger TEXT NOT NULL,
                dr_cr TEXT NOT NULL,
                amount TEXT NOT NULL,
                voucher_date TEXT NOT NULL,
                instrument_type TEXT DEFAULT 'NEFT',
                instrument_no TEXT DEFAULT '',
                instrument_date TEXT DEFAULT '',
                bank_date TEXT DEFAULT '',
                matched_feed_id INTEGER DEFAULT 0,
                reconciled_by TEXT DEFAULT '',
                reconciled_at TEXT DEFAULT '',
                UNIQUE(company_id, voucher_id, bank_ledger)
            );
            CREATE TABLE IF NOT EXISTS books_tally_bank_feed_lines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                bank_ledger TEXT NOT NULL,
                txn_date TEXT NOT NULL,
                narration TEXT DEFAULT '',
                ref_no TEXT DEFAULT '',
                withdrawal TEXT DEFAULT '0.00',
                deposit TEXT DEFAULT '0.00',
                balance TEXT DEFAULT '0.00',
                matched_voucher_id TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'UNMATCHED',
                uploaded_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS books_tally_cheque_books (
                book_id TEXT PRIMARY KEY,
                company_id TEXT NOT NULL,
                bank_ledger TEXT NOT NULL,
                cheque_from INTEGER NOT NULL,
                cheque_to INTEGER NOT NULL,
                book_name TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS books_tally_cheque_register (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                book_id TEXT NOT NULL,
                bank_ledger TEXT NOT NULL,
                cheque_no INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'AVAILABLE',
                voucher_id TEXT DEFAULT '',
                payee_name TEXT DEFAULT '',
                cheque_date TEXT DEFAULT '',
                amount TEXT DEFAULT '0.00',
                printed_at TEXT DEFAULT '',
                UNIQUE(company_id, bank_ledger, cheque_no)
            );
            CREATE TABLE IF NOT EXISTS books_tally_godowns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                name TEXT NOT NULL,
                parent_godown TEXT DEFAULT '',
                address TEXT DEFAULT '',
                is_default INTEGER NOT NULL DEFAULT 0,
                UNIQUE(company_id, name)
            );
            CREATE TABLE IF NOT EXISTS books_tally_batches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                item_name TEXT NOT NULL,
                godown TEXT NOT NULL DEFAULT 'Main Location',
                batch_no TEXT NOT NULL,
                mfg_date TEXT DEFAULT '',
                expiry_date TEXT DEFAULT '',
                opening_qty TEXT DEFAULT '0.00',
                cost_rate TEXT DEFAULT '0.00',
                mrp TEXT DEFAULT '0.00',
                UNIQUE(company_id, item_name, godown, batch_no)
            );
            CREATE TABLE IF NOT EXISTS books_tally_price_levels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                level_name TEXT NOT NULL,
                item_name TEXT NOT NULL,
                from_qty TEXT DEFAULT '0.00',
                to_qty TEXT DEFAULT '9999999.00',
                rate TEXT NOT NULL,
                discount_pct TEXT DEFAULT '0.00',
                effective_from TEXT DEFAULT '2026-04-01',
                UNIQUE(company_id, level_name, item_name, from_qty, effective_from)
            );
            CREATE TABLE IF NOT EXISTS books_tally_boms (
                bom_id TEXT PRIMARY KEY,
                company_id TEXT NOT NULL,
                bom_name TEXT NOT NULL,
                finished_item_name TEXT NOT NULL,
                finished_qty TEXT NOT NULL DEFAULT '1.00',
                finished_unit TEXT DEFAULT 'Nos',
                default_godown TEXT DEFAULT 'Main Location',
                created_at TEXT NOT NULL,
                UNIQUE(company_id, finished_item_name, bom_name)
            );
            CREATE TABLE IF NOT EXISTS books_tally_bom_components (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                bom_id TEXT NOT NULL,
                company_id TEXT NOT NULL,
                component_item TEXT NOT NULL,
                qty_per_unit TEXT NOT NULL,
                unit TEXT DEFAULT 'Nos',
                godown TEXT DEFAULT 'Main Location',
                is_scrap_byproduct INTEGER NOT NULL DEFAULT 0,
                scrap_recovery_pct TEXT DEFAULT '0.00'
            );
            CREATE TABLE IF NOT EXISTS books_tally_orders (
                order_id TEXT PRIMARY KEY,
                company_id TEXT NOT NULL,
                order_type TEXT NOT NULL,
                doc_no TEXT NOT NULL,
                doc_date TEXT NOT NULL,
                due_date TEXT DEFAULT '',
                party_name TEXT NOT NULL,
                party_gstin TEXT DEFAULT '',
                linked_order_id TEXT DEFAULT '',
                converted_voucher_id TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'OPEN',
                total_amount TEXT NOT NULL DEFAULT '0.00',
                narration TEXT DEFAULT '',
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS books_tally_order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id TEXT NOT NULL,
                company_id TEXT NOT NULL,
                item_name TEXT NOT NULL,
                godown TEXT DEFAULT 'Main Location',
                batch_no TEXT DEFAULT '',
                hsn_code TEXT DEFAULT '',
                ordered_qty TEXT NOT NULL,
                fulfilled_qty TEXT NOT NULL DEFAULT '0.00',
                pending_qty TEXT NOT NULL,
                unit TEXT DEFAULT 'Nos',
                rate TEXT NOT NULL,
                discount_pct TEXT DEFAULT '0.00',
                gst_rate TEXT DEFAULT '0.00',
                line_total TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS books_tally_tds_entries (
                tds_id TEXT PRIMARY KEY,
                company_id TEXT NOT NULL,
                voucher_id TEXT NOT NULL,
                deductee_ledger TEXT NOT NULL,
                deductee_pan TEXT DEFAULT '',
                deductee_type TEXT DEFAULT 'COMPANY',
                section_code TEXT NOT NULL,
                gross_amount TEXT NOT NULL,
                tds_rate_pct TEXT NOT NULL,
                tds_amount TEXT NOT NULL,
                deduction_date TEXT NOT NULL,
                quarter TEXT NOT NULL,
                challan_id TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'DEDUCTED',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS books_tally_tds_challans (
                challan_id TEXT PRIMARY KEY,
                company_id TEXT NOT NULL,
                bsr_code TEXT NOT NULL,
                challan_date TEXT NOT NULL,
                challan_serial_no TEXT NOT NULL,
                section_code TEXT NOT NULL,
                quarter TEXT NOT NULL,
                tax_amount TEXT NOT NULL,
                interest_amount TEXT DEFAULT '0.00',
                late_fee TEXT DEFAULT '0.00',
                total_paid TEXT NOT NULL,
                voucher_id TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS books_tally_tcs_entries (
                tcs_id TEXT PRIMARY KEY,
                company_id TEXT NOT NULL,
                voucher_id TEXT NOT NULL,
                buyer_ledger TEXT NOT NULL,
                buyer_pan TEXT DEFAULT '',
                section_code TEXT NOT NULL DEFAULT '206C(1H)',
                receipt_amount TEXT NOT NULL,
                tcs_rate_pct TEXT NOT NULL,
                tcs_amount TEXT NOT NULL,
                collection_date TEXT NOT NULL,
                quarter TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'COLLECTED',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS books_tally_employees (
                emp_id TEXT PRIMARY KEY,
                company_id TEXT NOT NULL,
                emp_code TEXT NOT NULL,
                full_name TEXT NOT NULL,
                department TEXT DEFAULT 'General',
                designation TEXT DEFAULT 'Staff',
                doj TEXT DEFAULT '',
                pan TEXT DEFAULT '',
                uan TEXT DEFAULT '',
                esic_no TEXT DEFAULT '',
                bank_account TEXT DEFAULT '',
                ifsc TEXT DEFAULT '',
                basic_pay TEXT NOT NULL,
                hra TEXT DEFAULT '0.00',
                conveyance TEXT DEFAULT '0.00',
                special_allowance TEXT DEFAULT '0.00',
                pf_applicable INTEGER NOT NULL DEFAULT 1,
                esi_applicable INTEGER NOT NULL DEFAULT 1,
                pt_state TEXT DEFAULT 'GJ',
                tds_monthly TEXT DEFAULT '0.00',
                status TEXT NOT NULL DEFAULT 'ACTIVE',
                created_at TEXT NOT NULL,
                UNIQUE(company_id, emp_code)
            );
            CREATE TABLE IF NOT EXISTS books_tally_pay_heads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                name TEXT NOT NULL,
                head_type TEXT NOT NULL,
                calc_basis TEXT NOT NULL DEFAULT 'FLAT',
                mapped_ledger TEXT NOT NULL,
                rate_or_amount TEXT DEFAULT '0.00',
                UNIQUE(company_id, name)
            );
            CREATE TABLE IF NOT EXISTS books_tally_attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                emp_code TEXT NOT NULL,
                month_yyyy_mm TEXT NOT NULL,
                calendar_days INTEGER NOT NULL DEFAULT 30,
                present_days TEXT NOT NULL DEFAULT '30.0',
                paid_leave_days TEXT NOT NULL DEFAULT '0.0',
                lop_days TEXT NOT NULL DEFAULT '0.0',
                overtime_hours TEXT NOT NULL DEFAULT '0.0',
                UNIQUE(company_id, emp_code, month_yyyy_mm)
            );
            CREATE TABLE IF NOT EXISTS books_tally_payroll_runs (
                run_id TEXT PRIMARY KEY,
                company_id TEXT NOT NULL,
                month_yyyy_mm TEXT NOT NULL,
                employee_count INTEGER NOT NULL,
                gross_total TEXT NOT NULL,
                epf_ee_total TEXT NOT NULL,
                epf_er_total TEXT NOT NULL,
                eps_er_total TEXT NOT NULL,
                esi_ee_total TEXT NOT NULL,
                esi_er_total TEXT NOT NULL,
                pt_total TEXT NOT NULL,
                tds_total TEXT NOT NULL,
                net_payable_total TEXT NOT NULL,
                payslips_json TEXT NOT NULL,
                posted_voucher_id TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(company_id, month_yyyy_mm)
            );
            CREATE TABLE IF NOT EXISTS books_tally_users (
                user_id TEXT PRIMARY KEY,
                company_id TEXT NOT NULL,
                username TEXT NOT NULL,
                email TEXT NOT NULL,
                role TEXT NOT NULL,
                pin_hash TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                UNIQUE(company_id, email)
            );
            CREATE TABLE IF NOT EXISTS books_tally_staff_sessions (
                token_hash TEXT PRIMARY KEY,
                company_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                role TEXT NOT NULL,
                username TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_bt_bills ON books_tally_bill_allocations(company_id, ledger_name, bill_ref);
            CREATE INDEX IF NOT EXISTS idx_bt_cost ON books_tally_cost_allocations(company_id, voucher_id, centre_name);
            CREATE INDEX IF NOT EXISTS idx_bt_brs ON books_tally_bank_reconciliation(company_id, bank_ledger, bank_date);
            CREATE INDEX IF NOT EXISTS idx_bt_orders ON books_tally_orders(company_id, order_type, status);
            CREATE INDEX IF NOT EXISTS idx_bt_order_items_oid ON books_tally_order_items(order_id);
            CREATE INDEX IF NOT EXISTS idx_bt_bom_comp_bid ON books_tally_bom_components(bom_id);
            CREATE INDEX IF NOT EXISTS idx_bt_bdg_lines_bid ON books_tally_budget_lines(budget_id, company_id);
            CREATE INDEX IF NOT EXISTS idx_bt_feed_comp_bank ON books_tally_bank_feed_lines(company_id, bank_ledger, txn_date DESC, id DESC);
            CREATE INDEX IF NOT EXISTS idx_bt_tds_ch_comp ON books_tally_tds_challans(company_id, challan_date DESC);
            CREATE INDEX IF NOT EXISTS idx_bt_tcs_comp ON books_tally_tcs_entries(company_id, collection_date DESC);
            CREATE INDEX IF NOT EXISTS idx_bt_tds ON books_tally_tds_entries(company_id, quarter, section_code);
            CREATE INDEX IF NOT EXISTS idx_stock_mov_comp_batch ON stock_movements(company_id, batch_no);
            """
        )
    store._tpro_schema_ready_path = db_key


def ensure_company_tally_defaults(store: AccountingStore, company_id: str) -> None:
    """Seed all 28 groups, default controls, INR currency, Main Location godown, Primary Cost Category."""
    ensure_tally_pro_schema(store)
    defaults_set = getattr(store, "_tpro_defaults_ready", None)
    if defaults_set is None:
        defaults_set = set()
        store._tpro_defaults_ready = defaults_set
    cache_key = (str(store.db_path), company_id)
    if cache_key in defaults_set:
        return
    store.ensure_company(company_id)
    now = _now_iso()
    with store._connect() as conn:
        for g in TALLY_28_GROUP_META:
            conn.execute(
                """
                INSERT OR IGNORE INTO books_tally_groups
                (company_id, name, parent_group, nature, is_primary, is_reserved, affects_gross_profit, schedule_iii_head)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (company_id, g["name"], g["parent"], g["nature"], g["primary"], g["gp"], g["sched"]),
            )
        conn.execute(
            """
            INSERT OR IGNORE INTO books_tally_company_controls (company_id, updated_at)
            VALUES (?, ?)
            """,
            (company_id, now),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO books_tally_currencies
            (company_id, code, symbol, formal_name, decimal_places, is_base)
            VALUES (?, 'INR', 'Rs.', 'Indian Rupees', 2, 1)
            """,
            (company_id,),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO books_tally_godowns (company_id, name, address, is_default)
            VALUES (?, 'Main Location', 'Primary Warehouse', 1)
            """,
            (company_id,),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO books_tally_cost_categories (company_id, name, allocate_revenue, allocate_non_revenue)
            VALUES (?, 'Primary Cost Category', 1, 0)
            """,
            (company_id,),
        )
        for head_name, htype, cbasis, mled, rate in (
            ("Basic Salary", "EARNING", "FLAT", "Salary Expense", "0.00"),
            ("House Rent Allowance", "EARNING", "FLAT", "Salary Expense", "0.00"),
            ("Conveyance Allowance", "EARNING", "FLAT", "Salary Expense", "0.00"),
            ("EPF Employee (12%)", "DEDUCTION_STATUTORY", "STATUTORY_RULE", "EPF Payable", "12.00"),
            ("ESI Employee (0.75%)", "DEDUCTION_STATUTORY", "STATUTORY_RULE", "ESI Payable", "0.75"),
            ("Professional Tax", "DEDUCTION_STATUTORY", "STATUTORY_RULE", "Professional Tax Payable", "200.00"),
        ):
            conn.execute(
                """
                INSERT OR IGNORE INTO books_tally_pay_heads
                (company_id, name, head_type, calc_basis, mapped_ledger, rate_or_amount)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (company_id, head_name, htype, cbasis, mled, rate),
            )
    defaults_set.add(cache_key)


def _upsert_ledger(
    conn: sqlite3.Connection,
    company_id: str,
    name: str,
    parent_group: str = "Indirect Expenses",
    nature: Optional[str] = None,
    opening_balance: Any = "0.00",
    opening_dr_cr: str = "DR",
) -> None:
    clean_name = name.strip()
    if not clean_name:
        return
    row = conn.execute("SELECT 1 FROM ledgers WHERE company_id = ? AND name = ?", (company_id, clean_name)).fetchone()
    if row:
        return
    nat = nature or STANDARD_TALLY_GROUPS.get(parent_group) or "ASSET"
    if parent_group in {"Direct Expenses", "Indirect Expenses", "Purchase Accounts"}:
        nat = "EXPENSE"
    elif parent_group in {"Direct Incomes", "Indirect Incomes", "Sales Accounts"}:
        nat = "INCOME"
    elif parent_group in {"Capital Account", "Reserves & Surplus", "Loans (Liability)", "Secured Loans", "Unsecured Loans", "Bank OD A/c", "Current Liabilities", "Sundry Creditors", "Duties & Taxes", "Provisions", "Branch / Divisions", "Suspense A/c"}:
        nat = "LIABILITY"
    conn.execute(
        """
        INSERT INTO ledgers (company_id, name, parent_group, nature, opening_balance, opening_dr_cr, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (company_id, clean_name, parent_group, nat, str(abs(_q2(opening_balance))), opening_dr_cr, _now_iso()),
    )


def _record_bill_lines(
    conn: sqlite3.Connection,
    company_id: str,
    voucher_id: str,
    voucher_date: str,
    lines: List[Dict[str, Any]],
    currency_code: str = "INR",
    exchange_rate: Any = "1.000000",
) -> None:
    conn.execute("DELETE FROM books_tally_bill_allocations WHERE company_id = ? AND voucher_id = ?", (company_id, voucher_id))
    now = _now_iso()
    for line in lines:
        b_ref = str(line.get("bill_ref") or "").strip()
        if not b_ref:
            continue
        led_row = conn.execute(
            "SELECT credit_days FROM ledgers WHERE company_id = ? AND name = ?",
            (company_id, line["ledger_name"]),
        ).fetchone()
        c_days = int((led_row["credit_days"] if led_row else None) or line.get("credit_days") or 30)
        b_dt = _parse_iso_date(voucher_date)
        due_dt = (b_dt + timedelta(days=c_days)).isoformat()
        conn.execute(
            """
            INSERT INTO books_tally_bill_allocations
            (company_id, voucher_id, ledger_name, bill_ref, bill_type, dr_cr, amount,
             currency_code, exchange_rate, bill_date, credit_days, due_date, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                company_id,
                voucher_id,
                line["ledger_name"],
                b_ref,
                str(line.get("bill_type") or "New Ref"),
                str(line["dr_cr"]),
                str(_q2(line["amount"])),
                currency_code or "INR",
                str(exchange_rate or "1.000000"),
                b_dt.isoformat(),
                c_days,
                due_dt,
                now,
            ),
        )


def _sync_bank_brs_rows(conn: sqlite3.Connection, company_id: str, voucher_id: str) -> None:
    v_row = conn.execute("SELECT * FROM vouchers WHERE company_id = ? AND voucher_id = ?", (company_id, voucher_id)).fetchone()
    if not v_row or v_row["status"] != "POSTED" or int(v_row["is_pdc"] or 0) == 1:
        return
    if int(v_row["is_optional"] or 0) == 1 or int(v_row["is_memorandum"] or 0) == 1:
        return
    bank_entries = conn.execute(
        """
        SELECT ve.ledger_name, ve.dr_cr, ve.amount, l.parent_group
        FROM voucher_entries ve
        JOIN ledgers l ON l.company_id = ve.company_id AND l.name = ve.ledger_name
        WHERE ve.company_id = ? AND ve.voucher_id = ?
          AND l.parent_group IN ('Bank Accounts', 'Bank OD A/c')
        """,
        (company_id, voucher_id),
    ).fetchall()
    for be in bank_entries:
        conn.execute(
            """
            INSERT OR IGNORE INTO books_tally_bank_reconciliation
            (company_id, voucher_id, bank_ledger, dr_cr, amount, voucher_date)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (company_id, voucher_id, be["ledger_name"], be["dr_cr"], str(_q2(be["amount"])), v_row["voucher_date"]),
        )


# ---------------------------------------------------------------------------
# 1. Groups, Controls, Period Lock, Scenarios, Voucher Alter & Audit Diffs
# ---------------------------------------------------------------------------


def list_company_groups(store: AccountingStore, company_id: str) -> List[Dict[str, Any]]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM books_tally_groups WHERE company_id = ? ORDER BY is_primary DESC, name",
            (company_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def create_custom_group(
    store: AccountingStore,
    company_id: str,
    name: str,
    parent_group: str,
    affects_gross_profit: bool = False,
    actor: str = "accountant",
) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    clean_name = name.strip()
    if not clean_name:
        raise AccountingError("Group name cannot be empty")
    with store._connect() as conn:
        parent = conn.execute(
            "SELECT * FROM books_tally_groups WHERE company_id = ? AND name = ?",
            (company_id, parent_group.strip()),
        ).fetchone()
        if not parent:
            raise AccountingError(f"Parent group not found: {parent_group}")
        conn.execute(
            """
            INSERT INTO books_tally_groups
            (company_id, name, parent_group, nature, is_primary, is_reserved, affects_gross_profit, schedule_iii_head)
            VALUES (?, ?, ?, ?, 0, 0, ?, ?)
            """,
            (company_id, clean_name, parent["name"], parent["nature"], 1 if affects_gross_profit else 0, parent["schedule_iii_head"]),
        )
        created = dict(conn.execute("SELECT * FROM books_tally_groups WHERE company_id = ? AND name = ?", (company_id, clean_name)).fetchone())
        store._append_audit_block(conn, company_id, actor, "CREATE_GROUP", "GROUP", clean_name, {}, created)
        return created


def get_company_controls(store: AccountingStore, company_id: str) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        row = conn.execute("SELECT * FROM books_tally_company_controls WHERE company_id = ?", (company_id,)).fetchone()
        return dict(row) if row else {}


def update_company_controls(store: AccountingStore, company_id: str, updates: Dict[str, Any], actor: str = "owner") -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    allowed_fields = {
        "books_locked_before", "fy_start", "fy_end", "base_currency",
        "gst_reg_type", "composition_rate_pct", "tds_enabled", "tan_number",
        "deductor_type", "tcs_enabled", "enable_godowns", "enable_batches",
        "enable_cost_centres", "enable_multi_currency", "enable_payroll",
    }
    with store._connect() as conn:
        before = dict(conn.execute("SELECT * FROM books_tally_company_controls WHERE company_id = ?", (company_id,)).fetchone())
        sets = []
        vals: List[Any] = []
        for k, v in updates.items():
            if k in allowed_fields:
                if k == "books_locked_before" and v:
                    v = _parse_iso_date(str(v)).isoformat()
                sets.append(f"{k} = ?")
                vals.append(int(bool(v)) if isinstance(v, bool) else v)
        if sets:
            sets.append("updated_at = ?")
            vals.append(_now_iso())
            vals.append(company_id)
            conn.execute(f"UPDATE books_tally_company_controls SET {', '.join(sets)} WHERE company_id = ?", vals)
        after = dict(conn.execute("SELECT * FROM books_tally_company_controls WHERE company_id = ?", (company_id,)).fetchone())
        store._append_audit_block(conn, company_id, actor, "UPDATE_CONTROLS", "COMPANY", company_id, before, after)
        return after


def post_voucher_pro(
    store: AccountingStore,
    company_id: str,
    voucher_type: str,
    voucher_date: Optional[str],
    entries: List[Dict[str, Any]],
    voucher_no: Optional[str] = None,
    narration: str = "",
    is_pdc: bool = False,
    pdc_date: str = "",
    is_optional: bool = False,
    is_memorandum: bool = False,
    is_reversing: bool = False,
    effective_upto_date: str = "",
    currency_code: str = "INR",
    exchange_rate: Any = "1.000000",
    is_rcm: bool = False,
    party_gstin: str = "",
    has_written_agreement: bool = False,
    agreed_credit_days: int = 15,
    cost_allocations: Optional[List[Dict[str, Any]]] = None,
    actor: str = "accountant",
) -> Dict[str, Any]:
    """Post a TallyPro voucher with Scenario flags, Multi-Currency, Bill-by-Bill, Cost Centres & BRS hooks."""
    ensure_company_tally_defaults(store, company_id)
    v_res = store.post_voucher(
        company_id=company_id,
        voucher_type=voucher_type,
        voucher_date=voucher_date,
        entries=entries,
        voucher_no=voucher_no,
        narration=narration,
        is_pdc=is_pdc,
        pdc_date=pdc_date,
        party_gstin=party_gstin,
        has_written_agreement=has_written_agreement,
        agreed_credit_days=agreed_credit_days,
        actor=actor,
    )
    vid = v_res["voucher_id"]
    with store._connect() as conn:
        conn.execute(
            """
            UPDATE vouchers
            SET is_optional=?, is_memorandum=?, is_reversing=?, effective_upto_date=?,
                currency_code=?, exchange_rate=?, is_rcm=?
            WHERE company_id=? AND voucher_id=?
            """,
            (
                1 if is_optional else 0,
                1 if is_memorandum else 0,
                1 if is_reversing else 0,
                effective_upto_date or "",
                (currency_code or "INR").upper().strip(),
                str(exchange_rate or "1.000000"),
                1 if is_rcm else 0,
                company_id,
                vid,
            ),
        )
        _record_bill_lines(conn, company_id, vid, v_res["voucher_date"], entries, currency_code, exchange_rate)
        if cost_allocations:
            _save_cost_allocations(conn, company_id, vid, entries, cost_allocations)
        _sync_bank_brs_rows(conn, company_id, vid)
    v_res["is_optional"] = bool(is_optional)
    v_res["is_memorandum"] = bool(is_memorandum)
    v_res["is_reversing"] = bool(is_reversing)
    v_res["is_rcm"] = bool(is_rcm)
    v_res["currency_code"] = (currency_code or "INR").upper().strip()
    return v_res


def _save_cost_allocations(
    conn: sqlite3.Connection,
    company_id: str,
    voucher_id: str,
    entries: List[Dict[str, Any]],
    allocations: List[Dict[str, Any]],
) -> None:
    conn.execute("DELETE FROM books_tally_cost_allocations WHERE company_id = ? AND voucher_id = ?", (company_id, voucher_id))
    alloc_sum = ZERO
    for a in allocations:
        amt = _q2(a.get("amount"))
        if amt <= ZERO:
            raise AccountingError("Cost allocation amount must be positive")
        alloc_sum += amt
        cat = str(a.get("category_name") or "Primary Cost Category").strip()
        cen = str(a.get("centre_name") or "").strip()
        if not cen:
            raise AccountingError("Cost centre name cannot be empty")
        conn.execute(
            "INSERT OR IGNORE INTO books_tally_cost_categories (company_id, name) VALUES (?, ?)",
            (company_id, cat),
        )
        conn.execute(
            "INSERT OR IGNORE INTO books_tally_cost_centres (company_id, category_name, name) VALUES (?, ?, ?)",
            (company_id, cat, cen),
        )
        conn.execute(
            """
            INSERT INTO books_tally_cost_allocations
            (company_id, voucher_id, entry_index, ledger_name, category_name, centre_name, dr_cr, amount)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                company_id,
                voucher_id,
                int(a.get("entry_index") or 0),
                str(a.get("ledger_name") or (entries[0]["ledger_name"] if entries else "")),
                cat,
                cen,
                str(a.get("dr_cr") or "DR").upper(),
                str(amt),
            ),
        )


def alter_voucher(
    store: AccountingStore,
    company_id: str,
    voucher_id: str,
    payload: Dict[str, Any],
    actor: str = "accountant",
) -> Dict[str, Any]:
    """Atomically alter an existing posted voucher and record full before/after Rule 11(g) audit block."""
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        row = conn.execute("SELECT * FROM vouchers WHERE company_id = ? AND voucher_id = ?", (company_id, voucher_id)).fetchone()
        if not row:
            raise AccountingError(f"Voucher not found: {voucher_id}")
        if row["status"] == "CANCELLED":
            raise AccountingError("Cancelled voucher cannot be altered (MCA Rule 11(g))")
        before_entries = [dict(r) for r in conn.execute("SELECT ledger_name, dr_cr, amount, bill_ref, bill_type FROM voucher_entries WHERE voucher_id = ?", (voucher_id,)).fetchall()]
        before_obj = dict(row)
        before_obj["entries"] = before_entries

        store._assert_period_unlocked(conn, company_id, str(row["voucher_date"]))
        new_date = _parse_iso_date(payload.get("voucher_date") or row["voucher_date"]).isoformat()
        store._assert_period_unlocked(conn, company_id, new_date)

        new_type = str(payload.get("voucher_type") or row["voucher_type"]).upper().strip()
        new_entries = payload.get("entries") or before_entries
        if len(new_entries) < 2:
            raise AccountingError("Double-entry alteration requires at least 2 entries")
        dr_tot, cr_tot = ZERO, ZERO
        norm_lines = []
        for l in new_entries:
            amt = _q2(l.get("amount"))
            drcr = str(l.get("dr_cr") or "").upper().strip()
            if amt <= ZERO or drcr not in {"DR", "CR"}:
                raise AccountingError("Invalid voucher line amount or Dr/Cr flag")
            if drcr == "DR":
                dr_tot += amt
            else:
                cr_tot += amt
            lname = str(l.get("ledger_name") or "").strip()
            _upsert_ledger(conn, company_id, lname)
            norm_lines.append({
                "ledger_name": lname,
                "dr_cr": drcr,
                "amount": str(amt),
                "bill_ref": str(l.get("bill_ref") or ""),
                "bill_type": str(l.get("bill_type") or "New Ref"),
            })
        if dr_tot != cr_tot:
            raise AccountingError(f"Double-entry imbalance on alter: Dr {dr_tot} != Cr {cr_tot}")

        new_no = str(payload.get("voucher_no") or row["voucher_no"]).strip()
        reason = str(payload.get("reason") or "Authorized alteration").strip()
        narr = str(payload.get("narration") if payload.get("narration") is not None else row["narration"])
        is_pdc = int(bool(payload.get("is_pdc", bool(row["is_pdc"]))))
        pdc_date = str(payload.get("pdc_date", row["pdc_date"] or ""))
        is_opt = int(bool(payload.get("is_optional", bool(row["is_optional"]))))
        is_memo = int(bool(payload.get("is_memorandum", bool(row["is_memorandum"]))))
        is_rev = int(bool(payload.get("is_reversing", bool(row["is_reversing"]))))
        is_rcm = int(bool(payload.get("is_rcm", bool(row["is_rcm"]))))
        cur_code = str(payload.get("currency_code") or row["currency_code"] or "INR").upper()
        ex_rate = str(payload.get("exchange_rate") or row["exchange_rate"] or "1.000000")
        now = _now_iso()
        new_ver = int(row["edit_version"] or 1) + 1

        conn.execute(
            """
            UPDATE vouchers
            SET voucher_type=?, voucher_no=?, voucher_date=?, narration=?, is_pdc=?, pdc_date=?,
                is_optional=?, is_memorandum=?, is_reversing=?, currency_code=?, exchange_rate=?,
                is_rcm=?, total_amount=?, edit_version=?, updated_at=?
            WHERE company_id=? AND voucher_id=?
            """,
            (new_type, new_no, new_date, narr, is_pdc, pdc_date, is_opt, is_memo, is_rev, cur_code, ex_rate, is_rcm, str(dr_tot), new_ver, now, company_id, voucher_id),
        )
        conn.execute("DELETE FROM voucher_entries WHERE voucher_id = ? AND company_id = ?", (voucher_id, company_id))
        for nl in norm_lines:
            conn.execute(
                """
                INSERT INTO voucher_entries (voucher_id, company_id, ledger_name, dr_cr, amount, bill_ref, bill_type)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (voucher_id, company_id, nl["ledger_name"], nl["dr_cr"], nl["amount"], nl["bill_ref"], nl["bill_type"]),
            )
        _record_bill_lines(conn, company_id, voucher_id, new_date, norm_lines, cur_code, ex_rate)
        if payload.get("cost_allocations") is not None:
            _save_cost_allocations(conn, company_id, voucher_id, norm_lines, payload["cost_allocations"])
        conn.execute("DELETE FROM books_tally_bank_reconciliation WHERE company_id = ? AND voucher_id = ?", (company_id, voucher_id))
        _sync_bank_brs_rows(conn, company_id, voucher_id)

        after_obj = dict(conn.execute("SELECT * FROM vouchers WHERE voucher_id = ?", (voucher_id,)).fetchone())
        after_obj["entries"] = norm_lines
        after_obj["alter_reason"] = reason
        bhash = store._append_audit_block(conn, company_id, actor, "ALTER_VOUCHER", "VOUCHER", voucher_id, before_obj, after_obj)
        after_obj["audit_hash"] = bhash
        return after_obj


def regularize_voucher(
    store: AccountingStore,
    company_id: str,
    voucher_id: str,
    clearance_date: Optional[str] = None,
    actor: str = "accountant",
) -> Dict[str, Any]:
    """Convert Optional voucher OR mature a PDC into live posted accounting books."""
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        row = conn.execute("SELECT * FROM vouchers WHERE company_id = ? AND voucher_id = ?", (company_id, voucher_id)).fetchone()
        if not row:
            raise AccountingError(f"Voucher not found: {voucher_id}")
        before = dict(row)
        clr_dt = _parse_iso_date(clearance_date or row["pdc_date"] or row["voucher_date"]).isoformat()
        store._assert_period_unlocked(conn, company_id, clr_dt)
        conn.execute(
            """
            UPDATE vouchers
            SET is_pdc=0, is_optional=0, is_memorandum=0, voucher_date=?, updated_at=?, edit_version=COALESCE(edit_version,1)+1
            WHERE company_id=? AND voucher_id=?
            """,
            (clr_dt, _now_iso(), company_id, voucher_id),
        )
        _sync_bank_brs_rows(conn, company_id, voucher_id)
        after = dict(conn.execute("SELECT * FROM vouchers WHERE voucher_id = ?", (voucher_id,)).fetchone())
        bhash = store._append_audit_block(conn, company_id, actor, "REGULARIZE_VOUCHER", "VOUCHER", voucher_id, before, after)
        after["audit_hash"] = bhash
        return after


def compute_audit_diffs(
    store: AccountingStore,
    company_id: str,
    entity_id: Optional[str] = None,
    action: Optional[str] = None,
    limit: int = 100,
) -> List[Dict[str, Any]]:
    """Return Rule 11(g) Edit Log blocks with field-level before/after diffs."""
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        q = "SELECT * FROM audit_blocks WHERE company_id = ?"
        params: List[Any] = [company_id]
        if entity_id:
            q += " AND entity_id = ?"
            params.append(entity_id)
        if action:
            q += " AND action = ?"
            params.append(action.upper().strip())
        q += " ORDER BY block_index DESC LIMIT ?"
        params.append(int(limit))
        rows = conn.execute(q, params).fetchall()

    ignore_keys = {"updated_at", "audit_hash"}
    out = []
    for r in rows:
        before = json.loads(r["before_json"] or "{}")
        after = json.loads(r["after_json"] or "{}")
        all_keys = sorted((set(before.keys()) | set(after.keys())) - ignore_keys - {"entries"})
        changed = []
        for k in all_keys:
            if before.get(k) != after.get(k):
                changed.append({"field": k, "before": before.get(k), "after": after.get(k)})
        line_diffs = []
        if "entries" in before or "entries" in after:
            b_lines = before.get("entries") or []
            a_lines = after.get("entries") or []
            if b_lines != a_lines:
                line_diffs = {"before_lines": b_lines, "after_lines": a_lines}
        out.append({
            "block_index": r["block_index"],
            "timestamp_utc": r["timestamp_utc"],
            "actor": r["actor"],
            "action": r["action"],
            "entity_type": r["entity_type"],
            "entity_id": r["entity_id"],
            "changed_fields": changed,
            "line_diffs": line_diffs,
            "block_hash": r["block_hash"],
            "prev_hash": r["prev_hash"],
        })
    return out


def split_financial_year(
    store: AccountingStore,
    company_id: str,
    split_date: str,
    new_company_name: str,
    new_fy_start: Optional[str] = None,
    new_fy_end: Optional[str] = None,
    actor: str = "owner",
) -> Dict[str, Any]:
    """Tally Split Company Data: carries forward BS closing balances, Net Profit, open bills & closing stock."""
    ensure_company_tally_defaults(store, company_id)
    split_iso = _parse_iso_date(split_date).isoformat()
    fy_s = new_fy_start or split_iso
    fy_s_dt = _parse_iso_date(fy_s)
    fy_e = new_fy_end or date(fy_s_dt.year + 1, fy_s_dt.month, fy_s_dt.day).isoformat()
    prefix = "demo_fy_" if company_id.startswith("demo_") else "fy_"
    new_cid = f"{prefix}{uuid.uuid4().hex[:8]}"

    with store._connect() as conn:
        src_comp = conn.execute("SELECT * FROM companies WHERE company_id = ?", (company_id,)).fetchone()
        if not src_comp:
            raise AccountingError("Source company not found")
        ensure_company_tally_defaults(store, new_cid)
        store.ensure_company(new_cid, name=new_company_name or f"{src_comp['name']} (FY {fy_s[:4]})", gstin=src_comp["gstin"], state_code=src_comp["state_code"])
        src_acct = conn.execute("SELECT * FROM books_accounts WHERE company_id = ?", (company_id,)).fetchone()
        if src_acct:
            bank_meta: Dict[str, Any] = {}
            try:
                bank_meta = json.loads(src_acct["bank_details_json"] or "{}") if src_acct["bank_details_json"] else {}
            except Exception:
                bank_meta = {}
            if new_fy_start or fy_e:
                bank_meta["fy_start"] = fy_s
                bank_meta["fy_end"] = fy_e
            conn.execute(
                """
                INSERT OR REPLACE INTO books_accounts
                (company_id, business_name, owner_name, email, phone, pin_hash, gstin, state_code, fy_start,
                 plan_tier, license_status, valid_until, ca_partner_id, upi_vpa, invoice_prefix, bank_details_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_cid,
                    new_company_name or f"{src_acct['business_name']} (FY {fy_s[:4]})",
                    src_acct["owner_name"],
                    src_acct["email"],
                    src_acct["phone"],
                    src_acct["pin_hash"],
                    src_acct["gstin"],
                    src_acct["state_code"],
                    fy_s,
                    src_acct["plan_tier"],
                    src_acct["license_status"],
                    src_acct["valid_until"],
                    src_acct["ca_partner_id"],
                    src_acct["upi_vpa"],
                    src_acct["invoice_prefix"],
                    json.dumps(bank_meta),
                    _now_iso(),
                ),
            )

    pnl = get_full_profit_and_loss(store, company_id, date_to=(_parse_iso_date(split_iso) - timedelta(days=1)).isoformat())
    net_profit = _q2(pnl["net_profit"])
    tb = store.get_trial_balance(company_id)
    stock_report = get_inventory_reports(store, company_id, "summary")

    carried_ledgers = 0
    carried_dr = ZERO
    carried_cr = ZERO
    with store._connect() as conn:
        for row in tb["ledgers"]:
            if row["nature"] in {"ASSET", "LIABILITY"}:
                dr = _q2(row["closing_debit"])
                cr = _q2(row["closing_credit"])
                amt = dr if dr > ZERO else cr
                drcr = "DR" if dr > ZERO else "CR"
                if amt > ZERO:
                    if drcr == "DR":
                        carried_dr += amt
                    else:
                        carried_cr += amt
                    old_led = conn.execute("SELECT * FROM ledgers WHERE company_id = ? AND name = ?", (company_id, row["ledger_name"])).fetchone()
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO ledgers
                        (company_id, name, parent_group, nature, gstin, msme_category, udyam_no, opening_balance, opening_dr_cr, phone, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_cid,
                            row["ledger_name"],
                            row["parent_group"],
                            row["nature"],
                            (old_led["gstin"] if old_led else ""),
                            (old_led["msme_category"] if old_led else "NONE"),
                            (old_led["udyam_no"] if old_led else ""),
                            str(amt),
                            drcr,
                            (old_led["phone"] if old_led else ""),
                            _now_iso(),
                        ),
                    )
                    carried_ledgers += 1
        retained_ledger_profit = _q2(carried_dr - carried_cr)
        if retained_ledger_profit != ZERO:
            res_row = conn.execute("SELECT opening_balance, opening_dr_cr FROM ledgers WHERE company_id = ? AND name = 'Reserves & Surplus'", (new_cid,)).fetchone()
            existing_net = ZERO
            if res_row:
                ob = _q2(res_row["opening_balance"])
                existing_net = ob if res_row["opening_dr_cr"] == "CR" else -ob
            total_res = existing_net + retained_ledger_profit
            res_drcr = "CR" if total_res >= ZERO else "DR"
            conn.execute("DELETE FROM ledgers WHERE company_id = ? AND name = 'Reserves & Surplus'", (new_cid,))
            _upsert_ledger(conn, new_cid, "Reserves & Surplus", "Reserves & Surplus", "LIABILITY", str(abs(total_res)), res_drcr)
            carried_ledgers += 1

        carried_items = 0
        for item in stock_report.get("items", []):
            qty = _q2(item["closing_qty"])
            val = _q2(item["closing_value"])
            if qty != ZERO or val != ZERO:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO stock_items
                    (company_id, name, stock_group, base_unit, hsn_code, gst_rate, opening_qty, opening_value, godown, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (new_cid, item["name"], item["stock_group"], item["base_unit"], item["hsn_code"], item["gst_rate"], str(qty), str(val), item["godown"], _now_iso()),
                )
                carried_items += 1

        # Lock prior FY up to day before split
        prev_day = (_parse_iso_date(split_iso) - timedelta(days=1)).isoformat()
        conn.execute(
            "UPDATE books_tally_company_controls SET books_locked_before = ?, updated_at = ? WHERE company_id = ?",
            (prev_day, _now_iso(), company_id),
        )
        conn.execute(
            "UPDATE books_tally_company_controls SET fy_start = ?, fy_end = ?, updated_at = ? WHERE company_id = ?",
            (fy_s, fy_e, _now_iso(), new_cid),
        )
        store._append_audit_block(conn, company_id, actor, "SPLIT_FY", "COMPANY", new_cid, {"split_date": split_iso}, {"new_company_id": new_cid, "net_profit_carried": str(retained_ledger_profit), "pnl_net_profit": str(net_profit)})

    new_tb = store.get_trial_balance(new_cid)
    return {
        "source_company_id": company_id,
        "source_locked_until": prev_day,
        "new_company_id": new_cid,
        "new_company_name": new_company_name,
        "net_profit_carried": str(retained_ledger_profit),
        "pnl_net_profit": str(net_profit),
        "carried_ledgers": carried_ledgers,
        "carried_stock_items": carried_items,
        "new_trial_balance_parity": {"is_balanced": new_tb["is_balanced"], "variance": new_tb["variance"]},
    }


# ---------------------------------------------------------------------------
# 2. Bill-by-Bill, Overdue Interest, Multi-Currency, Cost Centres & Budgets
# ---------------------------------------------------------------------------


def get_bill_outstanding(
    store: AccountingStore,
    company_id: str,
    ledger_name: Optional[str] = None,
    side: str = "ALL",
    as_of: Optional[str] = None,
) -> Dict[str, Any]:
    """Compute live Bill-by-Bill pending amounts, due dates & overdue aging."""
    ensure_company_tally_defaults(store, company_id)
    as_of_dt = _parse_iso_date(as_of) if as_of else date.today()
    with store._connect() as conn:
        led_meta = {
            r["name"]: dict(r)
            for r in conn.execute("SELECT name, parent_group, msme_category, credit_days FROM ledgers WHERE company_id = ?", (company_id,)).fetchall()
        }
        q = """
            SELECT ve.ledger_name, ve.bill_ref, ve.bill_type, ve.dr_cr, ve.amount,
                   v.voucher_id, v.voucher_type, v.voucher_no, v.voucher_date, v.agreed_credit_days,
                   v.currency_code, v.exchange_rate
            FROM voucher_entries ve
            JOIN vouchers v ON v.voucher_id = ve.voucher_id
            WHERE ve.company_id = ? AND v.status = 'POSTED' AND v.is_pdc = 0
              AND COALESCE(v.is_optional,0) = 0 AND COALESCE(v.is_memorandum,0) = 0
              AND ve.bill_ref != ''
        """
        params: List[Any] = [company_id]
        if ledger_name:
            q += " AND ve.ledger_name = ?"
            params.append(ledger_name.strip())
        q += " ORDER BY v.voucher_date ASC, v.created_at ASC"
        rows = conn.execute(q, params).fetchall()

    bills: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in rows:
        lname = r["ledger_name"]
        bref = r["bill_ref"]
        meta = led_meta.get(lname, {})
        grp = meta.get("parent_group", "")
        is_debtor = grp == "Sundry Debtors" or (r["voucher_type"] == "SALES" and r["dr_cr"] == "DR")
        is_creditor = grp == "Sundry Creditors" or (r["voucher_type"] == "PURCHASE" and r["dr_cr"] == "CR")
        if not (is_debtor or is_creditor):
            continue
        key = (lname, bref)
        amt = _q2(r["amount"])
        if key not in bills:
            c_days = int(r["agreed_credit_days"] or meta.get("credit_days") or 30)
            b_dt = _parse_iso_date(r["voucher_date"])
            bills[key] = {
                "ledger_name": lname,
                "parent_group": grp or ("Sundry Debtors" if is_debtor else "Sundry Creditors"),
                "side": "RECEIVABLE" if is_debtor else "PAYABLE",
                "msme_category": meta.get("msme_category", "NONE"),
                "bill_ref": bref,
                "bill_date": b_dt.isoformat(),
                "credit_days": c_days,
                "due_date": (b_dt + timedelta(days=c_days)).isoformat(),
                "currency_code": r["currency_code"] or "INR",
                "orig_dr": ZERO,
                "orig_cr": ZERO,
            }
        if r["dr_cr"] == "DR":
            bills[key]["orig_dr"] += amt
        else:
            bills[key]["orig_cr"] += amt

    open_bills = []
    tot_rec = ZERO
    tot_pay = ZERO
    for b in bills.values():
        if b["side"] == "RECEIVABLE":
            orig = b["orig_dr"]
            settled = b["orig_cr"]
            pending = _q2(orig - settled)
        else:
            orig = b["orig_cr"]
            settled = b["orig_dr"]
            pending = _q2(orig - settled)
        if pending <= ZERO:
            continue
        if side.upper() in {"RECEIVABLE", "PAYABLE"} and b["side"] != side.upper():
            continue
        due_dt = _parse_iso_date(b["due_date"])
        overdue = max(0, (as_of_dt - due_dt).days)
        if b["side"] == "RECEIVABLE":
            tot_rec += pending
        else:
            tot_pay += pending
        open_bills.append({
            "ledger_name": b["ledger_name"],
            "parent_group": b["parent_group"],
            "side": b["side"],
            "msme_category": b["msme_category"],
            "bill_ref": b["bill_ref"],
            "bill_date": b["bill_date"],
            "due_date": b["due_date"],
            "credit_days": b["credit_days"],
            "currency_code": b["currency_code"],
            "original_amount": str(_q2(orig)),
            "settled_amount": str(_q2(settled)),
            "pending_amount": str(pending),
            "overdue_days": overdue,
        })
    open_bills.sort(key=lambda x: (-x["overdue_days"], x["due_date"]))
    return {
        "company_id": company_id,
        "as_of": as_of_dt.isoformat(),
        "total_receivable": str(_q2(tot_rec)),
        "total_payable": str(_q2(tot_pay)),
        "open_bill_count": len(open_bills),
        "bills": open_bills,
    }


def upsert_interest_rule(store: AccountingStore, company_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    lname = str(payload.get("ledger_name") or "").strip()
    if not lname:
        raise AccountingError("ledger_name is required for interest rule")
    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO books_tally_interest_rules
            (company_id, ledger_name, rate_pct_pa, interest_style, balance_type, applicability, grace_days, compound_freq)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id, ledger_name) DO UPDATE SET
                rate_pct_pa=excluded.rate_pct_pa,
                interest_style=excluded.interest_style,
                balance_type=excluded.balance_type,
                applicability=excluded.applicability,
                grace_days=excluded.grace_days,
                compound_freq=excluded.compound_freq
            """,
            (
                company_id,
                lname,
                str(_q2(payload.get("rate_pct_pa", "18.00"))),
                str(payload.get("interest_style") or "365_DAY"),
                str(payload.get("balance_type") or "DEBIT_ONLY"),
                str(payload.get("applicability") or "PAST_DUE_DATE"),
                int(payload.get("grace_days") or 0),
                str(payload.get("compound_freq") or "NONE"),
            ),
        )
        conn.execute("UPDATE ledgers SET interest_enabled = 1 WHERE company_id = ? AND name = ?", (company_id, lname))
        return dict(conn.execute("SELECT * FROM books_tally_interest_rules WHERE company_id = ? AND ledger_name = ?", (company_id, lname)).fetchone())


def calculate_overdue_interest(
    store: AccountingStore,
    company_id: str,
    as_of: Optional[str] = None,
    ledger_name: Optional[str] = None,
) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    as_of_dt = _parse_iso_date(as_of) if as_of else date.today()
    with store._connect() as conn:
        rules = {
            r["ledger_name"]: dict(r)
            for r in conn.execute("SELECT * FROM books_tally_interest_rules WHERE company_id = ?", (company_id,)).fetchall()
        }
    outstanding = get_bill_outstanding(store, company_id, ledger_name=ledger_name, as_of=as_of_dt.isoformat())
    items = []
    tot_rec_int = ZERO
    tot_pay_int = ZERO
    for b in outstanding["bills"]:
        rule = rules.get(b["ledger_name"], {"rate_pct_pa": "18.00", "interest_style": "365_DAY", "grace_days": 0, "applicability": "PAST_DUE_DATE"})
        if b["ledger_name"] not in rules and b["overdue_days"] <= 0:
            continue
        grace = int(rule.get("grace_days") or 0)
        eff_days = (b["overdue_days"] - grace) if rule.get("applicability") == "PAST_DUE_DATE" else (as_of_dt - _parse_iso_date(b["bill_date"])).days
        if eff_days <= 0:
            continue
        principal = _q2(b["pending_amount"])
        rate_pa = _q2(rule.get("rate_pct_pa", "18.00"))
        denom = Decimal("360") if rule.get("interest_style") == "30_DAY" else Decimal("365")
        interest = (principal * (rate_pa / Decimal("100")) * (Decimal(eff_days) / denom)).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        if interest <= ZERO:
            continue
        if b["side"] == "RECEIVABLE":
            tot_rec_int += interest
        else:
            tot_pay_int += interest
        items.append({
            **b,
            "rate_pct_pa": str(rate_pa),
            "chargeable_days": eff_days,
            "interest_amount": str(interest),
        })
    return {
        "company_id": company_id,
        "as_of": as_of_dt.isoformat(),
        "total_receivable_interest": str(_q2(tot_rec_int)),
        "total_payable_interest": str(_q2(tot_pay_int)),
        "items": items,
    }


def post_interest_voucher(
    store: AccountingStore,
    company_id: str,
    ledger_name: str,
    amount: Any,
    side: str = "RECEIVABLE",
    voucher_date: Optional[str] = None,
    actor: str = "accountant",
) -> Dict[str, Any]:
    amt = _q2(amount)
    if amt <= ZERO:
        raise AccountingError("Interest amount must be positive")
    ensure_company_tally_defaults(store, company_id)
    v_dt = _parse_iso_date(voucher_date).isoformat() if voucher_date else date.today().isoformat()
    with store._connect() as conn:
        if side.upper() == "RECEIVABLE":
            _upsert_ledger(conn, company_id, "Interest Received", "Indirect Incomes", "INCOME")
            vtype = "DEBIT_NOTE"
            entries = [
                {"ledger_name": ledger_name, "dr_cr": "DR", "amount": str(amt), "bill_ref": f"INT-{v_dt}"},
                {"ledger_name": "Interest Received", "dr_cr": "CR", "amount": str(amt)},
            ]
        else:
            _upsert_ledger(conn, company_id, "Interest Paid", "Indirect Expenses", "EXPENSE")
            vtype = "CREDIT_NOTE"
            entries = [
                {"ledger_name": "Interest Paid", "dr_cr": "DR", "amount": str(amt)},
                {"ledger_name": ledger_name, "dr_cr": "CR", "amount": str(amt), "bill_ref": f"INT-{v_dt}"},
            ]
    return post_voucher_pro(store, company_id, vtype, v_dt, entries, narration=f"Overdue interest accrued as of {v_dt}", actor=actor)


def upsert_currency_rate(store: AccountingStore, company_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    code = str(payload.get("code") or "USD").upper().strip()
    symbol = str(payload.get("symbol") or "$").strip()
    formal = str(payload.get("formal_name") or code).strip()
    rate_dt = _parse_iso_date(payload.get("rate_date")).isoformat() if payload.get("rate_date") else date.today().isoformat()
    std_r = _q4(payload.get("std_rate") or payload.get("rate") or "84.50")
    buy_r = _q4(payload.get("buying_rate") or std_r)
    sell_r = _q4(payload.get("selling_rate") or std_r)
    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO books_tally_currencies (company_id, code, symbol, formal_name, is_base)
            VALUES (?, ?, ?, ?, 0)
            ON CONFLICT(company_id, code) DO UPDATE SET symbol=excluded.symbol, formal_name=excluded.formal_name
            """,
            (company_id, code, symbol, formal),
        )
        conn.execute(
            """
            INSERT INTO books_tally_forex_rates (company_id, currency_code, rate_date, std_rate, buying_rate, selling_rate)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id, currency_code, rate_date) DO UPDATE SET
                std_rate=excluded.std_rate, buying_rate=excluded.buying_rate, selling_rate=excluded.selling_rate
            """,
            (company_id, code, rate_dt, str(std_r), str(buy_r), str(sell_r)),
        )
        return {"code": code, "symbol": symbol, "formal_name": formal, "rate_date": rate_dt, "std_rate": str(std_r), "buying_rate": str(buy_r), "selling_rate": str(sell_r)}


def list_currencies(store: AccountingStore, company_id: str) -> List[Dict[str, Any]]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        curs = [dict(r) for r in conn.execute("SELECT * FROM books_tally_currencies WHERE company_id = ? ORDER BY is_base DESC, code", (company_id,)).fetchall()]
        rates_by_code: Dict[str, Any] = {}
        for fr in conn.execute(
            "SELECT * FROM books_tally_forex_rates WHERE company_id = ? ORDER BY rate_date DESC, id DESC",
            (company_id,),
        ).fetchall():
            if fr["currency_code"] not in rates_by_code:
                rates_by_code[fr["currency_code"]] = dict(fr)
        for c in curs:
            c["latest_rate"] = rates_by_code.get(c["code"])
        return curs


def post_forex_settlement(
    store: AccountingStore,
    company_id: str,
    party_ledger: str,
    bank_ledger: str,
    bill_ref: str,
    fcy_amount: Any,
    currency_code: str,
    invoice_rate: Any,
    settlement_rate: Any,
    voucher_date: Optional[str] = None,
    direction: str = "RECEIPT",
    actor: str = "accountant",
) -> Dict[str, Any]:
    """Settle a foreign currency bill in INR & auto-post Realized Forex Gain/Loss."""
    ensure_company_tally_defaults(store, company_id)
    fcy = _q2(fcy_amount)
    inv_r = _q4(invoice_rate)
    set_r = _q4(settlement_rate)
    if fcy <= ZERO or inv_r <= ZERO or set_r <= ZERO:
        raise AccountingError("Foreign amount and exchange rates must be positive")
    book_inr = (fcy * inv_r).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    bank_inr = (fcy * set_r).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    diff = (bank_inr - book_inr).quantize(TWOPLACES, rounding=ROUND_HALF_UP)

    with store._connect() as conn:
        _upsert_ledger(conn, company_id, "Foreign Exchange Gain/Loss", "Indirect Incomes", "INCOME")
    vdt = _parse_iso_date(voucher_date).isoformat() if voucher_date else date.today().isoformat()
    dir_up = direction.upper().strip()
    entries: List[Dict[str, Any]]
    if dir_up == "RECEIPT":
        entries = [
            {"ledger_name": bank_ledger, "dr_cr": "DR", "amount": str(bank_inr)},
            {"ledger_name": party_ledger, "dr_cr": "CR", "amount": str(book_inr), "bill_ref": bill_ref, "bill_type": "Agst Ref"},
        ]
        if diff > ZERO:
            entries.append({"ledger_name": "Foreign Exchange Gain/Loss", "dr_cr": "CR", "amount": str(diff)})
        elif diff < ZERO:
            entries.append({"ledger_name": "Foreign Exchange Gain/Loss", "dr_cr": "DR", "amount": str(abs(diff))})
        vtype = "RECEIPT"
        realized = diff
    else:
        entries = [
            {"ledger_name": party_ledger, "dr_cr": "DR", "amount": str(book_inr), "bill_ref": bill_ref, "bill_type": "Agst Ref"},
            {"ledger_name": bank_ledger, "dr_cr": "CR", "amount": str(bank_inr)},
        ]
        if diff > ZERO:
            entries.append({"ledger_name": "Foreign Exchange Gain/Loss", "dr_cr": "DR", "amount": str(diff)})
        elif diff < ZERO:
            entries.append({"ledger_name": "Foreign Exchange Gain/Loss", "dr_cr": "CR", "amount": str(abs(diff))})
        vtype = "PAYMENT"
        realized = -diff

    res = post_voucher_pro(
        store, company_id, vtype, vdt, entries,
        narration=f"Forex {dir_up} {currency_code} {fcy} @ {set_r} vs book {inv_r} (Bill {bill_ref})",
        currency_code=currency_code, exchange_rate=str(set_r), actor=actor,
    )
    res["realized_forex_gain_loss"] = str(realized)
    return res


def get_forex_restatement(store: AccountingStore, company_id: str) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    curs = {c["code"]: c for c in list_currencies(store, company_id)}
    realized = ZERO
    with store._connect() as conn:
        rows = conn.execute(
            """
            SELECT ve.dr_cr, ve.amount
            FROM voucher_entries ve
            JOIN vouchers v ON v.voucher_id = ve.voucher_id
            WHERE ve.company_id = ? AND ve.ledger_name = 'Foreign Exchange Gain/Loss'
              AND v.status = 'POSTED' AND v.is_pdc = 0
            """,
            (company_id,),
        ).fetchall()
    for r in rows:
        amt = _q2(r["amount"])
        realized += amt if r["dr_cr"] == "CR" else -amt
    return {"company_id": company_id, "currencies": list(curs.values()), "realized_forex_net": str(_q2(realized))}


def create_cost_centre(store: AccountingStore, company_id: str, category_name: str, name: str, parent_centre: str = "") -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    cat = (category_name or "Primary Cost Category").strip()
    cen = name.strip()
    if not cen:
        raise AccountingError("Cost centre name cannot be empty")
    with store._connect() as conn:
        conn.execute("INSERT OR IGNORE INTO books_tally_cost_categories (company_id, name) VALUES (?, ?)", (company_id, cat))
        conn.execute(
            "INSERT OR IGNORE INTO books_tally_cost_centres (company_id, category_name, name, parent_centre) VALUES (?, ?, ?, ?)",
            (company_id, cat, cen, parent_centre.strip()),
        )
        return dict(conn.execute("SELECT * FROM books_tally_cost_centres WHERE company_id = ? AND name = ?", (company_id, cen)).fetchone())


def get_cost_centre_report(store: AccountingStore, company_id: str, date_from: Optional[str] = None, date_to: Optional[str] = None) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        centres = [dict(r) for r in conn.execute("SELECT * FROM books_tally_cost_centres WHERE company_id = ? ORDER BY category_name, name", (company_id,)).fetchall()]
        q = """
            SELECT ca.category_name, ca.centre_name, ca.dr_cr, ca.amount, l.nature
            FROM books_tally_cost_allocations ca
            JOIN vouchers v ON v.voucher_id = ca.voucher_id
            LEFT JOIN ledgers l ON l.company_id = ca.company_id AND l.name = ca.ledger_name
            WHERE ca.company_id = ? AND v.status = 'POSTED' AND v.is_pdc = 0
        """
        params: List[Any] = [company_id]
        if date_from:
            q += " AND v.voucher_date >= ?"
            params.append(date_from)
        if date_to:
            q += " AND v.voucher_date <= ?"
            params.append(date_to)
        rows = conn.execute(q, params).fetchall()

    agg: Dict[str, Dict[str, Any]] = {}
    for c in centres:
        agg[c["name"]] = {"category_name": c["category_name"], "centre_name": c["name"], "income": ZERO, "expense": ZERO, "net_profit": ZERO}
    for r in rows:
        cen = r["centre_name"]
        if cen not in agg:
            agg[cen] = {"category_name": r["category_name"], "centre_name": cen, "income": ZERO, "expense": ZERO, "net_profit": ZERO}
        amt = _q2(r["amount"])
        if r["dr_cr"] == "CR":
            agg[cen]["income"] += amt
        else:
            agg[cen]["expense"] += amt
    out = []
    for item in agg.values():
        net = item["income"] - item["expense"]
        out.append({
            "category_name": item["category_name"],
            "centre_name": item["centre_name"],
            "income": str(_q2(item["income"])),
            "expense": str(_q2(item["expense"])),
            "net_profit": str(_q2(net)),
        })
    return {"company_id": company_id, "centres": out}


def create_budget(
    store: AccountingStore,
    company_id: str,
    name: str,
    period_from: str,
    period_to: str,
    lines: List[Dict[str, Any]],
) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    bid = f"BDG-{uuid.uuid4().hex[:8].upper()}"
    pf = _parse_iso_date(period_from).isoformat()
    pt = _parse_iso_date(period_to).isoformat()
    with store._connect() as conn:
        conn.execute("DELETE FROM books_tally_budgets WHERE company_id = ? AND name = ?", (company_id, name.strip()))
        conn.execute(
            "INSERT INTO books_tally_budgets (budget_id, company_id, name, period_from, period_to, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (bid, company_id, name.strip(), pf, pt, _now_iso()),
        )
        for ln in lines:
            conn.execute(
                """
                INSERT INTO books_tally_budget_lines (budget_id, company_id, target_type, target_name, budget_type, amount)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (bid, company_id, str(ln["target_type"]).upper(), str(ln["target_name"]).strip(), str(ln.get("budget_type") or "ON_NET_TXNS").upper(), str(_q2(ln["amount"]))),
            )
    return get_budget_variance(store, company_id, bid)


def get_budget_variance(store: AccountingStore, company_id: str, budget_id: str) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        b = conn.execute("SELECT * FROM books_tally_budgets WHERE company_id = ? AND budget_id = ?", (company_id, budget_id)).fetchone()
        if not b:
            raise AccountingError(f"Budget not found: {budget_id}")
        lines = conn.execute("SELECT * FROM books_tally_budget_lines WHERE budget_id = ? AND company_id = ?", (budget_id, company_id)).fetchall()
        cc_rep = get_cost_centre_report(store, company_id, b["period_from"], b["period_to"])
        cc_map = {c["centre_name"]: _q2(c["expense"]) for c in cc_rep["centres"]}

        rows_out = []
        for ln in lines:
            ttype = ln["target_type"]
            tname = ln["target_name"]
            budget_amt = _q2(ln["amount"])
            actual = ZERO
            if ttype == "COST_CENTRE":
                actual = cc_map.get(tname, ZERO)
            elif ttype == "LEDGER":
                r = conn.execute(
                    """
                    SELECT ve.dr_cr, ve.amount
                    FROM voucher_entries ve
                    JOIN vouchers v ON v.voucher_id = ve.voucher_id
                    WHERE ve.company_id = ? AND ve.ledger_name = ? AND v.status = 'POSTED' AND v.is_pdc = 0
                      AND v.voucher_date >= ? AND v.voucher_date <= ?
                    """,
                    (company_id, tname, b["period_from"], b["period_to"]),
                ).fetchall()
                for x in r:
                    actual += _q2(x["amount"]) if x["dr_cr"] == "DR" else -_q2(x["amount"])
                actual = abs(actual)
            else:
                r = conn.execute(
                    """
                    SELECT ve.dr_cr, ve.amount
                    FROM voucher_entries ve
                    JOIN vouchers v ON v.voucher_id = ve.voucher_id
                    JOIN ledgers l ON l.company_id = ve.company_id AND l.name = ve.ledger_name
                    WHERE ve.company_id = ? AND l.parent_group = ? AND v.status = 'POSTED' AND v.is_pdc = 0
                      AND v.voucher_date >= ? AND v.voucher_date <= ?
                    """,
                    (company_id, tname, b["period_from"], b["period_to"]),
                ).fetchall()
                for x in r:
                    actual += _q2(x["amount"]) if x["dr_cr"] == "DR" else -_q2(x["amount"])
                actual = abs(actual)
            variance = _q2(budget_amt - actual)
            var_pct = ((variance / budget_amt) * Decimal("100")).quantize(TWOPLACES, rounding=ROUND_HALF_UP) if budget_amt > ZERO else ZERO
            rows_out.append({
                "target_type": ttype,
                "target_name": tname,
                "budget_amount": str(budget_amt),
                "actual_amount": str(_q2(actual)),
                "variance": str(variance),
                "variance_pct": str(var_pct),
                "status": "WITHIN_BUDGET" if variance >= ZERO else "OVER_BUDGET",
            })
    return {
        "budget_id": b["budget_id"],
        "name": b["name"],
        "period_from": b["period_from"],
        "period_to": b["period_to"],
        "lines": rows_out,
    }


# ---------------------------------------------------------------------------
# 3. Banking: BRS, Bank Feed CSV Auto-Match, Cheque Books & Cheque Print
# ---------------------------------------------------------------------------


def _backfill_bank_brs(conn: sqlite3.Connection, company_id: str, bank_ledger: Optional[str] = None) -> None:
    q = """
        SELECT v.voucher_id, v.voucher_date, ve.ledger_name, ve.dr_cr, ve.amount
        FROM vouchers v
        JOIN voucher_entries ve ON ve.voucher_id = v.voucher_id
        JOIN ledgers l ON l.company_id = ve.company_id AND l.name = ve.ledger_name
        WHERE v.company_id = ? AND v.status = 'POSTED' AND v.is_pdc = 0
          AND COALESCE(v.is_optional,0) = 0 AND COALESCE(v.is_memorandum,0) = 0
          AND l.parent_group IN ('Bank Accounts', 'Bank OD A/c')
    """
    params: List[Any] = [company_id]
    if bank_ledger:
        q += " AND ve.ledger_name = ?"
        params.append(bank_ledger)
    for r in conn.execute(q, params).fetchall():
        conn.execute(
            """
            INSERT OR IGNORE INTO books_tally_bank_reconciliation
            (company_id, voucher_id, bank_ledger, dr_cr, amount, voucher_date)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (company_id, r["voucher_id"], r["ledger_name"], r["dr_cr"], str(_q2(r["amount"])), r["voucher_date"]),
        )


def get_brs_statement(store: AccountingStore, company_id: str, bank_ledger: str, date_from: Optional[str] = None, date_to: Optional[str] = None) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        _backfill_bank_brs(conn, company_id, bank_ledger)
        led = conn.execute("SELECT opening_balance, opening_dr_cr FROM ledgers WHERE company_id = ? AND name = ?", (company_id, bank_ledger)).fetchone()
        ob = _q2(led["opening_balance"]) if led else ZERO
        signed_ob = ob if (not led or led["opening_dr_cr"] == "DR") else -ob

        q = """
            SELECT br.*, v.voucher_type, v.voucher_no, v.narration
            FROM books_tally_bank_reconciliation br
            JOIN vouchers v ON v.voucher_id = br.voucher_id
            WHERE br.company_id = ? AND br.bank_ledger = ? AND v.status = 'POSTED'
        """
        params: List[Any] = [company_id, bank_ledger]
        if date_from:
            q += " AND br.voucher_date >= ?"
            params.append(date_from)
        if date_to:
            q += " AND br.voucher_date <= ?"
            params.append(date_to)
        q += " ORDER BY br.voucher_date ASC, br.id ASC"
        rows = conn.execute(q, params).fetchall()

        unreconciled_feed = [
            dict(r) for r in conn.execute(
                "SELECT * FROM books_tally_bank_feed_lines WHERE company_id = ? AND bank_ledger = ? ORDER BY txn_date DESC, id DESC LIMIT 100",
                (company_id, bank_ledger),
            ).fetchall()
        ]

    book_net = signed_ob
    unpresented_cr = ZERO  # Issued payments not reflected in bank (+ back to bank balance)
    uncleared_dr = ZERO    # Deposited cheques/receipts not cleared in bank (- from bank balance)
    items = []
    for r in rows:
        amt = _q2(r["amount"])
        if r["dr_cr"] == "DR":
            book_net += amt
        else:
            book_net -= amt
        reconciled = bool((r["bank_date"] or "").strip())
        if not reconciled:
            if r["dr_cr"] == "CR":
                unpresented_cr += amt
            else:
                uncleared_dr += amt
        items.append({**dict(r), "reconciled": reconciled})

    bank_balance = (book_net + unpresented_cr - uncleared_dr).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    return {
        "company_id": company_id,
        "bank_ledger": bank_ledger,
        "book_balance": str(_q2(book_net)),
        "unpresented_payments": str(_q2(unpresented_cr)),
        "uncleared_receipts": str(_q2(uncleared_dr)),
        "bank_balance": str(bank_balance),
        "items": items,
        "bank_feed_lines": unreconciled_feed,
    }


def mark_brs_dates(store: AccountingStore, company_id: str, bank_ledger: str, updates: List[Dict[str, Any]], actor: str = "accountant") -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    now = _now_iso()
    updated = 0
    with store._connect() as conn:
        for u in updates:
            vid = str(u.get("voucher_id") or "").strip()
            bdate = _parse_iso_date(u["bank_date"]).isoformat() if u.get("bank_date") else ""
            res = conn.execute(
                """
                UPDATE books_tally_bank_reconciliation
                SET bank_date=?, instrument_type=?, instrument_no=?, instrument_date=?, reconciled_by=?, reconciled_at=?
                WHERE company_id=? AND voucher_id=? AND bank_ledger=?
                """,
                (
                    bdate,
                    str(u.get("instrument_type") or "NEFT"),
                    str(u.get("instrument_no") or ""),
                    str(u.get("instrument_date") or ""),
                    actor,
                    now,
                    company_id,
                    vid,
                    bank_ledger,
                ),
            )
            updated += res.rowcount
    res_brs = get_brs_statement(store, company_id, bank_ledger)
    res_brs["updated_count"] = updated
    return res_brs


def auto_match_brs_csv(store: AccountingStore, company_id: str, bank_ledger: str, csv_text: str, actor: str = "accountant") -> Dict[str, Any]:
    """Parse uploaded Bank CSV and auto-reconcile matching book vouchers by ref or amount+date window."""
    ensure_company_tally_defaults(store, company_id)
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    if not reader.fieldnames:
        raise AccountingError("Bank CSV is empty or missing header row")

    def _pick(row: Dict[str, Any], candidates: Tuple[str, ...]) -> str:
        lower = {str(k).lower().strip(): str(v or "").strip() for k, v in row.items() if k}
        for c in candidates:
            for k, val in lower.items():
                if c in k and val:
                    return val
        return ""

    matched_count = 0
    unmatched = []
    now = _now_iso()
    with store._connect() as conn:
        _backfill_bank_brs(conn, company_id, bank_ledger)
        open_book = [
            dict(r) for r in conn.execute(
                "SELECT * FROM books_tally_bank_reconciliation WHERE company_id = ? AND bank_ledger = ? AND (bank_date IS NULL OR bank_date = '')",
                (company_id, bank_ledger),
            ).fetchall()
        ]
        used_vids = set()
        for raw_row in reader:
            raw_dt = _pick(raw_row, ("txn date", "date", "value date"))
            if not raw_dt:
                continue
            txn_iso = _parse_iso_date(raw_dt).isoformat()
            narr = _pick(raw_row, ("narration", "description", "particulars", "remarks"))
            ref_no = _pick(raw_row, ("ref", "chq", "cheque", "utr", "instrument"))
            w_val = _q2(_pick(raw_row, ("withdrawal", "debit", "dr")) or "0")
            d_val = _q2(_pick(raw_row, ("deposit", "credit", "cr")) or "0")
            bal_val = _q2(_pick(raw_row, ("balance", "closing")) or "0")
            if w_val <= ZERO and d_val <= ZERO:
                continue
            book_drcr = "CR" if w_val > ZERO else "DR"
            target_amt = w_val if w_val > ZERO else d_val

            match_vid = ""
            # Pass 1: exact ref or narration token + exact amount
            for ob in open_book:
                if ob["voucher_id"] in used_vids or ob["dr_cr"] != book_drcr:
                    continue
                if _q2(ob["amount"]) == target_amt and (
                    (ref_no and (ref_no in (ob["instrument_no"] or "") or ref_no in narr))
                    or abs((_parse_iso_date(txn_iso) - _parse_iso_date(ob["voucher_date"])).days) <= 5
                ):
                    match_vid = ob["voucher_id"]
                    break

            cur = conn.execute(
                """
                INSERT INTO books_tally_bank_feed_lines
                (company_id, bank_ledger, txn_date, narration, ref_no, withdrawal, deposit, balance, matched_voucher_id, status, uploaded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (company_id, bank_ledger, txn_iso, narr, ref_no, str(w_val), str(d_val), str(bal_val), match_vid, "MATCHED" if match_vid else "UNMATCHED", now),
            )
            feed_id = cur.lastrowid
            if match_vid:
                used_vids.add(match_vid)
                matched_count += 1
                conn.execute(
                    """
                    UPDATE books_tally_bank_reconciliation
                    SET bank_date=?, instrument_no=?, matched_feed_id=?, reconciled_by=?, reconciled_at=?
                    WHERE company_id=? AND voucher_id=? AND bank_ledger=?
                    """,
                    (txn_iso, ref_no, feed_id, f"auto_csv:{actor}", now, company_id, match_vid, bank_ledger),
                )
            else:
                unmatched.append({"feed_id": feed_id, "txn_date": txn_iso, "narration": narr, "ref_no": ref_no, "withdrawal": str(w_val), "deposit": str(d_val)})

    return {"bank_ledger": bank_ledger, "matched_count": matched_count, "unmatched_count": len(unmatched), "unmatched_feed_rows": unmatched}


def create_voucher_from_bank_feed(store: AccountingStore, company_id: str, feed_id: int, contra_ledger: str, actor: str = "accountant") -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        f = conn.execute("SELECT * FROM books_tally_bank_feed_lines WHERE company_id = ? AND id = ?", (company_id, feed_id)).fetchone()
        if not f:
            raise AccountingError(f"Bank feed row #{feed_id} not found")
        if f["status"] != "UNMATCHED":
            raise AccountingError("Bank feed line is already matched/posted")
    w_amt = _q2(f["withdrawal"])
    d_amt = _q2(f["deposit"])
    bank_led = f["bank_ledger"]
    if w_amt > ZERO:
        vtype = "PAYMENT"
        entries = [
            {"ledger_name": contra_ledger, "dr_cr": "DR", "amount": str(w_amt)},
            {"ledger_name": bank_led, "dr_cr": "CR", "amount": str(w_amt)},
        ]
    else:
        vtype = "RECEIPT"
        entries = [
            {"ledger_name": bank_led, "dr_cr": "DR", "amount": str(d_amt)},
            {"ledger_name": contra_ledger, "dr_cr": "CR", "amount": str(d_amt)},
        ]
    v = post_voucher_pro(store, company_id, vtype, f["txn_date"], entries, narration=f"Bank Feed: {f['narration']} Ref {f['ref_no']}", actor=actor)
    mark_brs_dates(store, company_id, bank_led, [{"voucher_id": v["voucher_id"], "bank_date": f["txn_date"], "instrument_no": f["ref_no"]}], actor=actor)
    with store._connect() as conn:
        conn.execute("UPDATE books_tally_bank_feed_lines SET matched_voucher_id = ?, status = 'VOUCHER_CREATED' WHERE id = ?", (v["voucher_id"], feed_id))
    return v


def create_cheque_book(store: AccountingStore, company_id: str, bank_ledger: str, cheque_from: int, cheque_to: int, book_name: str = "") -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    if cheque_to < cheque_from or (cheque_to - cheque_from) > 500:
        raise AccountingError("Cheque book range invalid (max 500 leaves per book)")
    bid = f"CHQ-{uuid.uuid4().hex[:8].upper()}"
    now = _now_iso()
    with store._connect() as conn:
        conn.execute(
            "INSERT INTO books_tally_cheque_books (book_id, company_id, bank_ledger, cheque_from, cheque_to, book_name, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (bid, company_id, bank_ledger, int(cheque_from), int(cheque_to), book_name or f"{bank_ledger} ({cheque_from}-{cheque_to})", now),
        )
        for num in range(int(cheque_from), int(cheque_to) + 1):
            conn.execute(
                "INSERT INTO books_tally_cheque_register (company_id, book_id, bank_ledger, cheque_no, status) VALUES (?, ?, ?, ?, 'AVAILABLE')",
                (company_id, bid, bank_ledger, num),
            )
    return {"book_id": bid, "bank_ledger": bank_ledger, "cheque_from": cheque_from, "cheque_to": cheque_to, "leaves": cheque_to - cheque_from + 1}


def list_cheque_register(store: AccountingStore, company_id: str, bank_ledger: Optional[str] = None) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        books = [dict(r) for r in conn.execute("SELECT * FROM books_tally_cheque_books WHERE company_id = ? ORDER BY created_at DESC", (company_id,)).fetchall()]
        q = "SELECT * FROM books_tally_cheque_register WHERE company_id = ?"
        params: List[Any] = [company_id]
        if bank_ledger:
            q += " AND bank_ledger = ?"
            params.append(bank_ledger)
        q += " ORDER BY bank_ledger, cheque_no ASC LIMIT 250"
        leaves = [dict(r) for r in conn.execute(q, params).fetchall()]
    return {"company_id": company_id, "books": books, "leaves": leaves}


def update_cheque_status(store: AccountingStore, company_id: str, bank_ledger: str, cheque_no: int, payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    st = str(payload.get("status") or "ISSUED").upper().strip()
    if st not in {"AVAILABLE", "ISSUED", "PDC", "CLEARED", "CANCELLED", "BLANK", "BOUNCED"}:
        raise AccountingError(f"Unsupported cheque status: {st}")
    with store._connect() as conn:
        row = conn.execute(
            "SELECT * FROM books_tally_cheque_register WHERE company_id = ? AND bank_ledger = ? AND cheque_no = ?",
            (company_id, bank_ledger, int(cheque_no)),
        ).fetchone()
        if not row:
            raise AccountingError(f"Cheque #{cheque_no} not found for {bank_ledger}")
        conn.execute(
            """
            UPDATE books_tally_cheque_register
            SET status=?, payee_name=?, cheque_date=?, amount=?, voucher_id=?, printed_at=?
            WHERE company_id=? AND bank_ledger=? AND cheque_no=?
            """,
            (
                st,
                str(payload.get("payee_name") or row["payee_name"]),
                str(payload.get("cheque_date") or row["cheque_date"]),
                str(_q2(payload.get("amount") if payload.get("amount") is not None else row["amount"])),
                str(payload.get("voucher_id") or row["voucher_id"]),
                _now_iso() if st == "ISSUED" else row["printed_at"],
                company_id,
                bank_ledger,
                int(cheque_no),
            ),
        )
        return dict(conn.execute("SELECT * FROM books_tally_cheque_register WHERE id = ?", (row["id"],)).fetchone())


# ---------------------------------------------------------------------------
# 4. Warehousing, Batches, Price Levels, BOM, Manufacturing & Order Cycle
# ---------------------------------------------------------------------------


def upsert_godown(store: AccountingStore, company_id: str, name: str, parent_godown: str = "", address: str = "") -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    clean = name.strip()
    if not clean:
        raise AccountingError("Godown name cannot be empty")
    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO books_tally_godowns (company_id, name, parent_godown, address)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(company_id, name) DO UPDATE SET parent_godown=excluded.parent_godown, address=excluded.address
            """,
            (company_id, clean, parent_godown.strip(), address.strip()),
        )
        return dict(conn.execute("SELECT * FROM books_tally_godowns WHERE company_id = ? AND name = ?", (company_id, clean)).fetchone())


def upsert_batch(store: AccountingStore, company_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    item = str(payload.get("item_name") or "").strip()
    batch_no = str(payload.get("batch_no") or "").strip()
    godown = str(payload.get("godown") or "Main Location").strip()
    if not item or not batch_no:
        raise AccountingError("item_name and batch_no are required")
    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO books_tally_batches
            (company_id, item_name, godown, batch_no, mfg_date, expiry_date, opening_qty, cost_rate, mrp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id, item_name, godown, batch_no) DO UPDATE SET
                mfg_date=excluded.mfg_date, expiry_date=excluded.expiry_date,
                opening_qty=excluded.opening_qty, cost_rate=excluded.cost_rate, mrp=excluded.mrp
            """,
            (
                company_id, item, godown, batch_no,
                str(payload.get("mfg_date") or ""),
                str(payload.get("expiry_date") or ""),
                str(_q2(payload.get("opening_qty", "0"))),
                str(_q2(payload.get("cost_rate", "0"))),
                str(_q2(payload.get("mrp", "0"))),
            ),
        )
        conn.execute("UPDATE stock_items SET enable_batches = 1 WHERE company_id = ? AND name = ?", (company_id, item))
        return dict(conn.execute("SELECT * FROM books_tally_batches WHERE company_id=? AND item_name=? AND godown=? AND batch_no=?", (company_id, item, godown, batch_no)).fetchone())


def get_batch_expiry_alerts(store: AccountingStore, company_id: str, within_days: int = 30, as_of: Optional[str] = None) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    ref_dt = _parse_iso_date(as_of) if as_of else date.today()
    with store._connect() as conn:
        batches = conn.execute("SELECT * FROM books_tally_batches WHERE company_id = ? ORDER BY expiry_date ASC", (company_id,)).fetchall()
        mvs = conn.execute(
            """
            SELECT item_name, COALESCE(godown,'Main Location') AS godown, batch_no, direction, qty
            FROM stock_movements WHERE company_id = ? AND batch_no != ''
            """,
            (company_id,),
        ).fetchall()
    net_qty: Dict[Tuple[str, str, str], Decimal] = {}
    for b in batches:
        net_qty[(b["item_name"], b["godown"], b["batch_no"])] = _q2(b["opening_qty"])
    for m in mvs:
        k = (m["item_name"], m["godown"], m["batch_no"])
        cur = net_qty.get(k, ZERO)
        q = _q2(m["qty"])
        net_qty[k] = cur + q if m["direction"] == "IN" else cur - q

    alerts = []
    for b in batches:
        qty_rem = _q2(net_qty.get((b["item_name"], b["godown"], b["batch_no"]), ZERO))
        exp = (b["expiry_date"] or "").strip()
        days_left = None
        exp_status = "OK"
        if exp:
            days_left = (_parse_iso_date(exp) - ref_dt).days
            if days_left < 0:
                exp_status = "EXPIRED"
            elif days_left <= int(within_days):
                exp_status = "NEAR_EXPIRY"
        alerts.append({**dict(b), "balance_qty": str(qty_rem), "days_to_expiry": days_left, "expiry_status": exp_status})
    return {"company_id": company_id, "as_of": ref_dt.isoformat(), "batches": alerts}


def post_stock_journal(
    store: AccountingStore,
    company_id: str,
    voucher_date: str,
    source_lines: List[Dict[str, Any]],
    dest_lines: List[Dict[str, Any]],
    voucher_no: Optional[str] = None,
    narration: str = "",
    actor: str = "accountant",
) -> Dict[str, Any]:
    """Tally Alt+F7 Stock Journal (Inter-Godown Transfer / Repacking)."""
    ensure_company_tally_defaults(store, company_id)
    v_id = f"SJ-{uuid.uuid4().hex[:10].upper()}"
    v_no = voucher_no or f"SJ-{uuid.uuid4().hex[:6].upper()}"
    v_dt = _parse_iso_date(voucher_date).isoformat()
    now = _now_iso()

    def _line_val(lines: List[Dict[str, Any]]) -> Decimal:
        tot = ZERO
        for ln in lines:
            q = _q2(ln.get("qty"))
            r = _q2(ln.get("rate") or 0)
            tot += (q * r).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        return tot

    tot_val = max(_line_val(dest_lines), _line_val(source_lines), Decimal("0.01"))
    with store._connect() as conn:
        store._assert_period_unlocked(conn, company_id, v_dt)
        conn.execute(
            """
            INSERT INTO vouchers
            (voucher_id, company_id, voucher_type, voucher_no, voucher_date, narration, status, is_pdc, total_amount, created_by, created_at, updated_at)
            VALUES (?, ?, 'STOCK_JOURNAL', ?, ?, ?, 'POSTED', 0, ?, ?, ?, ?)
            """,
            (v_id, company_id, v_no, v_dt, narration or "Inter-Godown Stock Transfer (Alt+F7)", str(tot_val), actor, now, now),
        )
        for sl in source_lines:
            q = _q2(sl["qty"])
            r = _q2(sl.get("rate") or 0)
            gd = str(sl.get("godown") or "Main Location").strip()
            conn.execute("INSERT OR IGNORE INTO books_tally_godowns (company_id, name) VALUES (?, ?)", (company_id, gd))
            conn.execute(
                """
                INSERT INTO stock_movements (company_id, voucher_id, item_name, direction, qty, unit, rate, taxable_value, gst_rate, hsn_code, godown, batch_no, created_at)
                VALUES (?, ?, ?, 'OUT', ?, ?, ?, ?, '0.00', '', ?, ?, ?)
                """,
                (company_id, v_id, sl["item_name"], str(q), sl.get("unit") or "Nos", str(r), str((q * r).quantize(TWOPLACES)), gd, str(sl.get("batch_no") or ""), now),
            )
        for dl in dest_lines:
            q = _q2(dl["qty"])
            r = _q2(dl.get("rate") or 0)
            gd = str(dl.get("godown") or "Main Location").strip()
            conn.execute("INSERT OR IGNORE INTO books_tally_godowns (company_id, name) VALUES (?, ?)", (company_id, gd))
            bno = str(dl.get("batch_no") or "").strip()
            if bno:
                conn.execute(
                    "INSERT OR IGNORE INTO books_tally_batches (company_id, item_name, godown, batch_no, mfg_date, expiry_date, cost_rate) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (company_id, dl["item_name"], gd, bno, str(dl.get("mfg_date") or ""), str(dl.get("expiry_date") or ""), str(r)),
                )
            conn.execute(
                """
                INSERT INTO stock_movements (company_id, voucher_id, item_name, direction, qty, unit, rate, taxable_value, gst_rate, hsn_code, godown, batch_no, mfg_date, expiry_date, created_at)
                VALUES (?, ?, ?, 'IN', ?, ?, ?, ?, '0.00', '', ?, ?, ?, ?, ?)
                """,
                (company_id, v_id, dl["item_name"], str(q), dl.get("unit") or "Nos", str(r), str((q * r).quantize(TWOPLACES)), gd, bno, str(dl.get("mfg_date") or ""), str(dl.get("expiry_date") or ""), now),
            )
        store._append_audit_block(conn, company_id, actor, "CREATE_VOUCHER", "VOUCHER", v_id, {}, {"voucher_id": v_id, "type": "STOCK_JOURNAL", "out": source_lines, "in": dest_lines})
    return {"voucher_id": v_id, "voucher_type": "STOCK_JOURNAL", "voucher_no": v_no, "voucher_date": v_dt, "status": "POSTED"}


def upsert_price_level(store: AccountingStore, company_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    lvl = str(payload.get("level_name") or "Wholesale").strip()
    item = str(payload.get("item_name") or "").strip()
    if not item:
        raise AccountingError("item_name is required")
    fq = str(_q2(payload.get("from_qty", "0")))
    tq = str(_q2(payload.get("to_qty", "9999999")))
    rt = str(_q2(payload.get("rate")))
    disc = str(_q2(payload.get("discount_pct", "0")))
    eff = str(payload.get("effective_from") or "2026-04-01")
    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO books_tally_price_levels (company_id, level_name, item_name, from_qty, to_qty, rate, discount_pct, effective_from)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id, level_name, item_name, from_qty, effective_from) DO UPDATE SET
                to_qty=excluded.to_qty, rate=excluded.rate, discount_pct=excluded.discount_pct
            """,
            (company_id, lvl, item, fq, tq, rt, disc, eff),
        )
        return dict(conn.execute("SELECT * FROM books_tally_price_levels WHERE company_id=? AND level_name=? AND item_name=? AND from_qty=? AND effective_from=?", (company_id, lvl, item, fq, eff)).fetchone())


def resolve_item_price(store: AccountingStore, company_id: str, level_name: str, item_name: str, qty: Any = 1) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    q = _q2(qty)
    with store._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM books_tally_price_levels WHERE company_id = ? AND level_name = ? AND item_name = ? ORDER BY CAST(from_qty AS REAL) DESC",
            (company_id, level_name, item_name),
        ).fetchall()
        for r in rows:
            if _q2(r["from_qty"]) <= q <= _q2(r["to_qty"]):
                return {"item_name": item_name, "level_name": level_name, "rate": r["rate"], "discount_pct": r["discount_pct"]}
        item = conn.execute("SELECT selling_rate FROM stock_items WHERE company_id = ? AND name = ?", (company_id, item_name)).fetchone()
        return {"item_name": item_name, "level_name": "STANDARD", "rate": str(item["selling_rate"] if item else "0.00"), "discount_pct": "0.00"}


def create_bom(store: AccountingStore, company_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    bom_name = str(payload.get("bom_name") or "").strip()
    fg = str(payload.get("finished_item_name") or "").strip()
    if not bom_name or not fg:
        raise AccountingError("bom_name and finished_item_name are required")
    comps = payload.get("components") or []
    if not comps:
        raise AccountingError("At least one raw material component is required")
    bid = f"BOM-{uuid.uuid4().hex[:8].upper()}"
    with store._connect() as conn:
        conn.execute("DELETE FROM books_tally_boms WHERE company_id = ? AND finished_item_name = ? AND bom_name = ?", (company_id, fg, bom_name))
        conn.execute(
            """
            INSERT INTO books_tally_boms (bom_id, company_id, bom_name, finished_item_name, finished_qty, finished_unit, default_godown, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (bid, company_id, bom_name, fg, str(_q2(payload.get("finished_qty", "1"))), str(payload.get("finished_unit") or "Nos"), str(payload.get("default_godown") or "Main Location"), _now_iso()),
        )
        for c in comps:
            conn.execute(
                """
                INSERT INTO books_tally_bom_components
                (bom_id, company_id, component_item, qty_per_unit, unit, godown, is_scrap_byproduct, scrap_recovery_pct)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (bid, company_id, str(c["component_item"]).strip(), str(_q4(c["qty_per_unit"])), str(c.get("unit") or "Nos"), str(c.get("godown") or "Main Location"), 1 if c.get("is_scrap_byproduct") else 0, str(_q2(c.get("scrap_recovery_pct", "0")))),
            )
    return list_boms(store, company_id, bid)[0]


def list_boms(store: AccountingStore, company_id: str, bom_id: Optional[str] = None) -> List[Dict[str, Any]]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        q = "SELECT * FROM books_tally_boms WHERE company_id = ?"
        params: List[Any] = [company_id]
        if bom_id:
            q += " AND bom_id = ?"
            params.append(bom_id)
        rows = [dict(r) for r in conn.execute(q, params).fetchall()]
        if not rows:
            return []
        bids = [b["bom_id"] for b in rows]
        ph = ",".join("?" for _ in bids)
        comp_by_bid: Dict[str, List[Dict[str, Any]]] = {}
        for cr in conn.execute(f"SELECT * FROM books_tally_bom_components WHERE bom_id IN ({ph})", bids).fetchall():
            comp_by_bid.setdefault(cr["bom_id"], []).append(dict(cr))
        for b in rows:
            b["components"] = comp_by_bid.get(b["bom_id"], [])
        return rows


def _item_avg_rate(conn: sqlite3.Connection, company_id: str, item_name: str) -> Decimal:
    mv = conn.execute(
        "SELECT direction, qty, rate, taxable_value FROM stock_movements WHERE company_id = ? AND item_name = ? AND direction = 'IN'",
        (company_id, item_name),
    ).fetchall()
    tot_q, tot_v = ZERO, ZERO
    for r in mv:
        tot_q += _q2(r["qty"])
        tot_v += _q2(r["taxable_value"] or (_q2(r["qty"]) * _q2(r["rate"])))
    if tot_q > ZERO and tot_v > ZERO:
        return (tot_v / tot_q).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    si = conn.execute("SELECT opening_qty, opening_value, purchase_rate FROM stock_items WHERE company_id = ? AND name = ?", (company_id, item_name)).fetchone()
    if si:
        oq = _q2(si["opening_qty"])
        ov = _q2(si["opening_value"])
        if oq > ZERO and ov > ZERO:
            return (ov / oq).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        if _q2(si["purchase_rate"]) > ZERO:
            return _q2(si["purchase_rate"])
    return Decimal("100.00")


def post_manufacturing_journal(
    store: AccountingStore,
    company_id: str,
    bom_id: str,
    voucher_date: str,
    qty_produced: Any,
    target_godown: str = "Main Location",
    batch_no: str = "",
    mfg_date: str = "",
    expiry_date: str = "",
    additional_costs: Optional[List[Dict[str, Any]]] = None,
    scrap_lines: Optional[List[Dict[str, Any]]] = None,
    actor: str = "accountant",
) -> Dict[str, Any]:
    """Produce finished goods from a BOM, consume components, allocate costs & deduct scrap."""
    ensure_company_tally_defaults(store, company_id)
    boms = list_boms(store, company_id, bom_id=bom_id)
    if not boms:
        raise AccountingError(f"BOM not found: {bom_id}")
    bom = boms[0]
    prod_qty = _q2(qty_produced)
    if prod_qty <= ZERO:
        raise AccountingError("qty_produced must be positive")
    base_bom_qty = _q4(bom["finished_qty"]) or Decimal("1")
    scale = (prod_qty / base_bom_qty).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    v_id = f"MFG-{uuid.uuid4().hex[:10].upper()}"
    v_no = f"MFG-{uuid.uuid4().hex[:6].upper()}"
    v_dt = _parse_iso_date(voucher_date).isoformat()
    now = _now_iso()

    raw_cost = ZERO
    add_cost = ZERO
    scrap_credit = ZERO
    for ac in (additional_costs or []):
        add_cost += _q2(ac.get("amount"))
    for sc in (scrap_lines or []):
        scrap_credit += (_q2(sc.get("qty")) * _q2(sc.get("rate"))).quantize(TWOPLACES, rounding=ROUND_HALF_UP)

    with store._connect() as conn:
        store._assert_period_unlocked(conn, company_id, v_dt)
        consumed_summary = []
        for comp in bom["components"]:
            c_qty = (_q4(comp["qty_per_unit"]) * scale).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
            rate = _item_avg_rate(conn, company_id, comp["component_item"])
            c_val = (c_qty * rate).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
            raw_cost += c_val
            gd = comp.get("godown") or "Main Location"
            conn.execute(
                """
                INSERT INTO stock_movements (company_id, voucher_id, item_name, direction, qty, unit, rate, taxable_value, gst_rate, hsn_code, godown, created_at)
                VALUES (?, ?, ?, 'OUT', ?, ?, ?, ?, '0.00', '', ?, ?)
                """,
                (company_id, v_id, comp["component_item"], str(c_qty), comp["unit"], str(rate), str(c_val), gd, now),
            )
            consumed_summary.append({"component": comp["component_item"], "qty": str(c_qty), "rate": str(rate), "value": str(c_val)})

        for sc in (scrap_lines or []):
            sq = _q2(sc.get("qty"))
            sr = _q2(sc.get("rate"))
            s_val = (sq * sr).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
            conn.execute(
                """
                INSERT INTO stock_movements (company_id, voucher_id, item_name, direction, qty, unit, rate, taxable_value, gst_rate, hsn_code, godown, created_at)
                VALUES (?, ?, ?, 'IN', ?, 'Kg', ?, ?, '0.00', '', ?, ?)
                """,
                (company_id, v_id, sc["item_name"], str(sq), str(sr), str(s_val), str(sc.get("godown") or target_godown), now),
            )

        effective_total_cost = max(ZERO, (raw_cost + add_cost - scrap_credit).quantize(TWOPLACES, rounding=ROUND_HALF_UP))
        eff_unit_cost = (effective_total_cost / prod_qty).quantize(TWOPLACES, rounding=ROUND_HALF_UP)

        conn.execute(
            """
            INSERT INTO stock_movements
            (company_id, voucher_id, item_name, direction, qty, unit, rate, taxable_value, gst_rate, hsn_code, godown, batch_no, mfg_date, expiry_date, created_at)
            VALUES (?, ?, ?, 'IN', ?, ?, ?, ?, '0.00', '', ?, ?, ?, ?, ?)
            """,
            (company_id, v_id, bom["finished_item_name"], str(prod_qty), bom["finished_unit"], str(eff_unit_cost), str(effective_total_cost), target_godown, batch_no, mfg_date, expiry_date, now),
        )
        if batch_no:
            conn.execute(
                "INSERT OR IGNORE INTO books_tally_batches (company_id, item_name, godown, batch_no, mfg_date, expiry_date, cost_rate) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (company_id, bom["finished_item_name"], target_godown, batch_no, mfg_date, expiry_date, str(eff_unit_cost)),
            )

        conn.execute(
            """
            INSERT INTO vouchers
            (voucher_id, company_id, voucher_type, voucher_no, voucher_date, narration, status, is_pdc, total_amount, created_by, created_at, updated_at)
            VALUES (?, ?, 'MANUFACTURING_JOURNAL', ?, ?, ?, 'POSTED', 0, ?, ?, ?, ?)
            """,
            (v_id, company_id, v_no, v_dt, f"Mfg BOM {bom['bom_name']}: {prod_qty} {bom['finished_unit']} {bom['finished_item_name']}", str(effective_total_cost), actor, now, now),
        )
        store._append_audit_block(conn, company_id, actor, "MANUFACTURING_JOURNAL", "VOUCHER", v_id, {}, {"bom_id": bom_id, "produced": str(prod_qty), "effective_unit_cost": str(eff_unit_cost)})

    return {
        "voucher_id": v_id,
        "voucher_type": "MANUFACTURING_JOURNAL",
        "voucher_no": v_no,
        "finished_item_name": bom["finished_item_name"],
        "qty_produced": str(prod_qty),
        "raw_material_cost": str(_q2(raw_cost)),
        "additional_cost": str(_q2(add_cost)),
        "scrap_credit": str(_q2(scrap_credit)),
        "effective_total_cost": str(effective_total_cost),
        "effective_unit_cost": str(eff_unit_cost),
        "consumed": consumed_summary,
    }


def post_physical_stock(
    store: AccountingStore,
    company_id: str,
    voucher_date: str,
    godown: str,
    counts: List[Dict[str, Any]],
    actor: str = "accountant",
) -> Dict[str, Any]:
    """Record Physical Stock Verification and post inventory variance movements."""
    ensure_company_tally_defaults(store, company_id)
    v_id = f"PHY-{uuid.uuid4().hex[:10].upper()}"
    v_dt = _parse_iso_date(voucher_date).isoformat()
    now = _now_iso()
    summary = get_inventory_reports(store, company_id, "summary", godown=godown)
    book_by_item = {i["name"]: _q2(i["closing_qty"]) for i in summary["items"]}
    deltas = []
    tot_val = ZERO
    with store._connect() as conn:
        store._assert_period_unlocked(conn, company_id, v_dt)
        for c in counts:
            iname = str(c["item_name"]).strip()
            phys = _q2(c["physical_qty"])
            book = book_by_item.get(iname, ZERO)
            diff = _q2(phys - book)
            rate = _item_avg_rate(conn, company_id, iname)
            val = (abs(diff) * rate).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
            tot_val += val
            if diff != ZERO:
                conn.execute(
                    """
                    INSERT INTO stock_movements (company_id, voucher_id, item_name, direction, qty, unit, rate, taxable_value, gst_rate, hsn_code, godown, batch_no, created_at)
                    VALUES (?, ?, ?, ?, ?, 'Nos', ?, ?, '0.00', '', ?, ?, ?)
                    """,
                    (company_id, v_id, iname, "IN" if diff > ZERO else "OUT", str(abs(diff)), str(rate), str(val), godown or "Main Location", str(c.get("batch_no") or ""), now),
                )
            deltas.append({"item_name": iname, "book_qty": str(book), "physical_qty": str(phys), "variance_qty": str(diff), "variance_value": str(val)})
        conn.execute(
            """
            INSERT INTO vouchers (voucher_id, company_id, voucher_type, voucher_no, voucher_date, narration, status, is_pdc, total_amount, created_by, created_at, updated_at)
            VALUES (?, ?, 'PHYSICAL_STOCK', ?, ?, ?, 'POSTED', 0, ?, ?, ?, ?)
            """,
            (v_id, company_id, v_id, v_dt, f"Physical Stock Verification ({godown})", str(max(tot_val, Decimal("0.01"))), actor, now, now),
        )
        store._append_audit_block(conn, company_id, actor, "PHYSICAL_STOCK", "VOUCHER", v_id, {}, {"godown": godown, "deltas": deltas})
    return {"voucher_id": v_id, "godown": godown, "voucher_date": v_dt, "deltas": deltas}


def create_inventory_order(store: AccountingStore, company_id: str, payload: Dict[str, Any], actor: str = "accountant") -> Dict[str, Any]:
    """Create PO, SO, Receipt Note (GRN), Delivery Note (Challan), Rejection Out/In."""
    ensure_company_tally_defaults(store, company_id)
    otype = str(payload.get("order_type") or "SALES_ORDER").upper().strip()
    valid_types = {"QUOTATION", "PURCHASE_ORDER", "SALES_ORDER", "RECEIPT_NOTE", "DELIVERY_NOTE", "REJECTION_OUT", "REJECTION_IN"}
    if otype not in valid_types:
        raise AccountingError(f"Unsupported order_type: {otype}")
    items = payload.get("items") or []
    if not items:
        raise AccountingError("Order requires at least 1 line item")
    oid = f"ORD-{uuid.uuid4().hex[:10].upper()}"
    doc_no = str(payload.get("doc_no") or f"{otype[:2]}-{uuid.uuid4().hex[:6].upper()}").strip()
    doc_dt = _parse_iso_date(payload.get("doc_date")).isoformat() if payload.get("doc_date") else date.today().isoformat()
    due_dt = str(payload.get("due_date") or doc_dt)
    party = str(payload.get("party_name") or "").strip()
    if not party:
        raise AccountingError("party_name is required")
    linked = str(payload.get("linked_order_id") or "").strip()
    now = _now_iso()

    tot = ZERO
    with store._connect() as conn:
        store._assert_period_unlocked(conn, company_id, doc_dt)
        lines_to_insert = []
        for it in items:
            qty = _q2(it["qty"])
            rate = _q2(it["rate"])
            disc = _q2(it.get("discount_pct") or 0)
            tax_pct = _q2(it.get("gst_rate") or 0)
            gross = (qty * rate).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
            net_taxable = (gross * (Decimal("100") - disc) / Decimal("100")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
            line_tot = (net_taxable * (Decimal("100") + tax_pct) / Decimal("100")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
            tot += line_tot
            in_name = str(it["item_name"]).strip()
            gd_val = str(it.get("godown") or "").strip()
            if not gd_val:
                si_gd = conn.execute("SELECT godown FROM stock_items WHERE company_id = ? AND name = ?", (company_id, in_name)).fetchone()
                gd_val = (si_gd["godown"] if si_gd and si_gd["godown"] else "Main Location")
            lines_to_insert.append({
                "item_name": in_name,
                "godown": gd_val,
                "batch_no": str(it.get("batch_no") or "").strip(),
                "hsn_code": str(it.get("hsn_code") or "").strip(),
                "ordered_qty": str(qty),
                "unit": str(it.get("unit") or "Nos"),
                "rate": str(rate),
                "discount_pct": str(disc),
                "gst_rate": str(tax_pct),
                "line_total": str(line_tot),
                "net_taxable": str(net_taxable),
            })

        conn.execute(
            """
            INSERT INTO books_tally_orders
            (order_id, company_id, order_type, doc_no, doc_date, due_date, party_name, party_gstin,
             linked_order_id, status, total_amount, narration, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?, ?, ?)
            """,
            (oid, company_id, otype, doc_no, doc_dt, due_dt, party, str(payload.get("party_gstin") or ""), linked, str(_q2(tot)), str(payload.get("narration") or ""), actor, now),
        )
        for l in lines_to_insert:
            conn.execute(
                """
                INSERT INTO books_tally_order_items
                (order_id, company_id, item_name, godown, batch_no, hsn_code, ordered_qty, fulfilled_qty, pending_qty, unit, rate, discount_pct, gst_rate, line_total)
                VALUES (?, ?, ?, ?, ?, ?, ?, '0.00', ?, ?, ?, ?, ?, ?)
                """,
                (oid, company_id, l["item_name"], l["godown"], l["batch_no"], l["hsn_code"], l["ordered_qty"], l["ordered_qty"], l["unit"], l["rate"], l["discount_pct"], l["gst_rate"], l["line_total"]),
            )
            # Only Receipt Note, Delivery Note & Rejections physically move stock (Orders do NOT affect stock until Challan/GRN/Bill!)
            if otype in {"RECEIPT_NOTE", "REJECTION_IN"}:
                conn.execute(
                    "INSERT INTO stock_movements (company_id, voucher_id, item_name, direction, qty, unit, rate, taxable_value, gst_rate, hsn_code, godown, batch_no, created_at) VALUES (?, ?, ?, 'IN', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (company_id, oid, l["item_name"], l["ordered_qty"], l["unit"], l["rate"], l["net_taxable"], l["gst_rate"], l["hsn_code"], l["godown"], l["batch_no"], now),
                )
            elif otype in {"DELIVERY_NOTE", "REJECTION_OUT"}:
                conn.execute(
                    "INSERT INTO stock_movements (company_id, voucher_id, item_name, direction, qty, unit, rate, taxable_value, gst_rate, hsn_code, godown, batch_no, created_at) VALUES (?, ?, ?, 'OUT', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (company_id, oid, l["item_name"], l["ordered_qty"], l["unit"], l["rate"], l["net_taxable"], l["gst_rate"], l["hsn_code"], l["godown"], l["batch_no"], now),
                )
        if linked:
            conn.execute("UPDATE books_tally_orders SET status = 'COMPLETED' WHERE company_id = ? AND order_id = ?", (company_id, linked))
        store._append_audit_block(conn, company_id, actor, f"CREATE_{otype}", "ORDER", oid, {}, {"doc_no": doc_no, "total_amount": str(_q2(tot))})
    return list_inventory_orders(store, company_id, order_id=oid)[0]


def list_inventory_orders(store: AccountingStore, company_id: str, order_type: Optional[str] = None, order_id: Optional[str] = None) -> List[Dict[str, Any]]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        q = "SELECT * FROM books_tally_orders WHERE company_id = ?"
        params: List[Any] = [company_id]
        if order_type:
            q += " AND order_type = ?"
            params.append(order_type.upper().strip())
        if order_id:
            q += " AND order_id = ?"
            params.append(order_id)
        q += " ORDER BY doc_date DESC, created_at DESC"
        rows = [dict(r) for r in conn.execute(q, params).fetchall()]
        if not rows:
            return []
        oids = [o["order_id"] for o in rows]
        ph = ",".join("?" for _ in oids)
        items_by_oid: Dict[str, List[Dict[str, Any]]] = {}
        for ir in conn.execute(f"SELECT * FROM books_tally_order_items WHERE order_id IN ({ph})", oids).fetchall():
            items_by_oid.setdefault(ir["order_id"], []).append(dict(ir))
        for o in rows:
            o["items"] = items_by_oid.get(o["order_id"], [])
        return rows


def convert_order_to_voucher(store: AccountingStore, company_id: str, order_id: str, payload: Dict[str, Any], actor: str = "accountant") -> Dict[str, Any]:
    """Convert PO -> GRN -> Purchase OR SO -> Delivery Note -> Sales without double-counting stock!"""
    orders = list_inventory_orders(store, company_id, order_id=order_id)
    if not orders:
        raise AccountingError(f"Order not found: {order_id}")
    ord_obj = orders[0]
    if ord_obj["status"] == "COMPLETED":
        raise AccountingError("Order/Note has already been converted")
    target = str(payload.get("target_type") or ("PURCHASE" if ord_obj["order_type"] in {"PURCHASE_ORDER", "RECEIPT_NOTE"} else "SALES")).upper().strip()
    doc_dt = _parse_iso_date(payload.get("doc_date")).isoformat() if payload.get("doc_date") else date.today().isoformat()
    doc_no = str(payload.get("doc_no") or f"{target[:3]}-{uuid.uuid4().hex[:6].upper()}").strip()

    raw_items = [
        {
            "item_name": i["item_name"],
            "qty": i["pending_qty"],
            "rate": i["rate"],
            "discount_pct": i["discount_pct"],
            "gst_rate": i["gst_rate"],
            "hsn_code": i["hsn_code"],
            "unit": i["unit"],
            "godown": i["godown"],
            "batch_no": i["batch_no"],
        }
        for i in ord_obj["items"] if _q2(i["pending_qty"]) > ZERO
    ]
    if target in {"RECEIPT_NOTE", "DELIVERY_NOTE"}:
        created = create_inventory_order(
            store, company_id,
            {"order_type": target, "doc_no": doc_no, "doc_date": doc_dt, "party_name": ord_obj["party_name"], "party_gstin": ord_obj["party_gstin"], "linked_order_id": order_id, "items": raw_items},
            actor=actor,
        )
        return {"converted_to": target, "order": created}

    # Converting to Accounting Invoice (SALES / PURCHASE)
    # CRITICAL TALLY RULE: If coming from DELIVERY_NOTE or RECEIPT_NOTE, stock ALREADY moved! Do NOT duplicate stock_movements!
    already_moved_stock = ord_obj["order_type"] in {"DELIVERY_NOTE", "RECEIPT_NOTE"}
    from engine.accounting_commercial import post_itemized_voucher
    # Calculate financial entries identically; temporarily record itemized voucher if direct from PO/SO, or post double-entry only if GRN/Challan
    with store._connect() as conn:
        comp = conn.execute("SELECT state_code FROM companies WHERE company_id = ?", (company_id,)).fetchone()
    comp_state = (comp["state_code"] if comp else "24") or "24"
    pgst = ord_obj["party_gstin"] or ""
    is_inter = bool(pgst and len(pgst) >= 2 and pgst[:2] != comp_state)

    taxable_sum, cgst_sum, sgst_sum, igst_sum = ZERO, ZERO, ZERO, ZERO
    for it in raw_items:
        q = _q2(it["qty"])
        r = _q2(it["rate"])
        disc = _q2(it["discount_pct"])
        tv = (q * r * (Decimal("100") - disc) / Decimal("100")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        tr = _q2(it["gst_rate"])
        tax = (tv * tr / Decimal("100")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        taxable_sum += tv
        if is_inter:
            igst_sum += tax
        else:
            half = (tax / Decimal("2")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
            cgst_sum += half
            sgst_sum += tax - half
    gross = (taxable_sum + igst_sum + cgst_sum + sgst_sum).quantize(TWOPLACES, rounding=ROUND_HALF_UP)

    is_sales = target == "SALES"
    p_dr_cr = "DR" if is_sales else "CR"
    g_dr_cr = "CR" if is_sales else "DR"
    suf = "Output" if is_sales else "Input"
    entries = [
        {"ledger_name": ord_obj["party_name"], "dr_cr": p_dr_cr, "amount": str(gross), "bill_ref": doc_no},
        {"ledger_name": "Sales GST" if is_sales else "Purchase GST", "dr_cr": g_dr_cr, "amount": str(taxable_sum)},
    ]
    for lbl, val in (("IGST", igst_sum), ("CGST", cgst_sum), ("SGST", sgst_sum)):
        if val > ZERO:
            entries.append({"ledger_name": f"{lbl} {suf}", "dr_cr": g_dr_cr, "amount": str(val)})

    if not already_moved_stock:
        v = post_itemized_voucher(
            store, company_id, target, ord_obj["party_name"],
            [
                {
                    "item_name": i["item_name"],
                    "qty": float(i["qty"]),
                    "rate": float(_q2(i["rate"])),
                    "discount_pct": float(_q2(i.get("discount_pct", 0))),
                }
                for i in raw_items
            ],
            voucher_date=doc_dt, voucher_no=doc_no, party_gstin=pgst, narration=f"Converted from {ord_obj['order_type']} {ord_obj['doc_no']}", actor=actor,
        )
        vid = v["voucher_id"] if "voucher_id" in v else v["voucher"]["voucher_id"]
    else:
        v = post_voucher_pro(store, company_id, target, doc_dt, entries, voucher_no=doc_no, narration=f"Billed against {ord_obj['order_type']} {ord_obj['doc_no']}", party_gstin=pgst, actor=actor)
        vid = v["voucher_id"]

    with store._connect() as conn:
        conn.execute("UPDATE vouchers SET linked_order_id = ? WHERE company_id = ? AND voucher_id = ?", (order_id, company_id, vid))
        conn.execute("UPDATE books_tally_orders SET status = 'COMPLETED', converted_voucher_id = ? WHERE company_id = ? AND order_id = ?", (vid, company_id, order_id))
        conn.execute("UPDATE books_tally_order_items SET fulfilled_qty = ordered_qty, pending_qty = '0.00' WHERE order_id = ?", (order_id,))
    return {"converted_to": target, "voucher_id": vid, "stock_already_moved_via_note": already_moved_stock}


def get_inventory_reports(
    store: AccountingStore,
    company_id: str,
    report_type: str = "summary",
    item_name: Optional[str] = None,
    godown: Optional[str] = None,
) -> Dict[str, Any]:
    """Tally Inventory Analytics: Stock Summary, Stock Query, Reorder Alerts, Ageing, Movement Analysis."""
    ensure_company_tally_defaults(store, company_id)
    rtype = (report_type or "summary").lower().strip()
    with store._connect() as conn:
        items = [dict(r) for r in conn.execute("SELECT * FROM stock_items WHERE company_id = ? ORDER BY stock_group, name", (company_id,)).fetchall()]
        q = "SELECT * FROM stock_movements WHERE company_id = ?"
        params: List[Any] = [company_id]
        if item_name:
            q += " AND item_name = ?"
            params.append(item_name)
        if godown:
            q += " AND COALESCE(godown, 'Main Location') = ?"
            params.append(godown)
        mvs = [dict(r) for r in conn.execute(q + " ORDER BY created_at ASC", params).fetchall()]

    today_dt = date.today()
    mv_by_item: Dict[str, List[Dict[str, Any]]] = {}
    for m in mvs:
        mv_by_item.setdefault(m["item_name"], []).append(m)

    summary_rows = []
    total_val = ZERO
    for si in items:
        nm = si["name"]
        if item_name and nm != item_name:
            continue
        op_q = _q2(si["opening_qty"]) if (not godown or godown == si.get("godown", "Main Location")) else ZERO
        op_v = _q2(si["opening_value"]) if op_q > ZERO else ZERO
        in_q, out_q, in_v = ZERO, ZERO, ZERO
        godown_bal: Dict[str, Decimal] = {}
        if op_q != ZERO:
            gd0 = si.get("godown") or "Main Location"
            godown_bal[gd0] = godown_bal.get(gd0, ZERO) + op_q
        in_lots: List[Tuple[int, Decimal, Decimal]] = []
        if op_q > ZERO:
            in_lots.append((95, op_q, (op_v / op_q) if op_q > ZERO else _q2(si.get("purchase_rate") or 0)))
        for m in mv_by_item.get(nm, []):
            q = _q2(m["qty"])
            r = _q2(m["rate"] or 0)
            tv = _q2(m["taxable_value"] or (q * r))
            gd = m.get("godown") or "Main Location"
            if m["direction"] == "IN":
                in_q += q
                in_v += tv
                godown_bal[gd] = godown_bal.get(gd, ZERO) + q
                d_str = str(m["created_at"])[:10]
                age = max(0, (today_dt - _parse_iso_date(d_str)).days)
                in_lots.append((age, q, r))
            else:
                out_q += q
                godown_bal[gd] = godown_bal.get(gd, ZERO) - q
        clos_q = _q2(op_q + in_q - out_q)
        avg_rate = ((op_v + in_v) / (op_q + in_q)).quantize(TWOPLACES, rounding=ROUND_HALF_UP) if (op_q + in_q) > ZERO else _q2(si.get("purchase_rate") or 0)
        clos_v = (clos_q * avg_rate).quantize(TWOPLACES, rounding=ROUND_HALF_UP) if clos_q > ZERO else ZERO
        total_val += clos_v
        reorder = _q2(si.get("reorder_level") or 0)
        # FIFO remaining lots for ageing
        rem_to_consume = out_q
        b_0_30, b_31_60, b_61_90, b_90p = ZERO, ZERO, ZERO, ZERO
        for age, lq, _lr in in_lots:
            if rem_to_consume >= lq:
                rem_to_consume -= lq
                continue
            left = lq - rem_to_consume
            rem_to_consume = ZERO
            if age <= 30:
                b_0_30 += left
            elif age <= 60:
                b_31_60 += left
            elif age <= 90:
                b_61_90 += left
            else:
                b_90p += left
        summary_rows.append({
            **si,
            "inward_qty": str(_q2(in_q)),
            "outward_qty": str(_q2(out_q)),
            "closing_qty": str(clos_q),
            "avg_cost_rate": str(avg_rate),
            "closing_value": str(clos_v),
            "godown_balances": {k: str(_q2(v)) for k, v in godown_bal.items() if v != ZERO},
            "reorder_shortfall": str(_q2(max(ZERO, reorder - clos_q))) if reorder > ZERO else "0.00",
            "needs_reorder": bool(reorder > ZERO and clos_q <= reorder),
            "ageing": {"0_30d": str(_q2(b_0_30)), "31_60d": str(_q2(b_31_60)), "61_90d": str(_q2(b_61_90)), "gt_90d": str(_q2(b_90p))},
        })

    if rtype == "reorder":
        return {"company_id": company_id, "report": "reorder", "alerts": [x for x in summary_rows if x["needs_reorder"]], "items": summary_rows}
    if rtype == "query":
        return {"company_id": company_id, "report": "query", "items": summary_rows, "batches": get_batch_expiry_alerts(store, company_id)["batches"]}
    return {"company_id": company_id, "report": rtype, "total_closing_value": str(_q2(total_val)), "items": summary_rows}


# ---------------------------------------------------------------------------
# 5. Statutory India: TDS (194C/J/H/I/Q, 26Q, ITNS 281), TCS, GST Returns & EWB
# ---------------------------------------------------------------------------


def post_voucher_with_tds(store: AccountingStore, company_id: str, payload: Dict[str, Any], actor: str = "accountant") -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    sec = str(payload.get("section_code") or "194C_2").upper().strip()
    meta = TDS_SECTIONS_PRO.get(sec)
    if not meta:
        raise AccountingError(f"Unsupported TDS section: {sec}")
    gross = _q2(payload.get("gross_amount"))
    if gross <= ZERO:
        raise AccountingError("gross_amount must be positive")
    has_pan = bool(payload.get("is_pan_available", True))
    rate_pct = meta["rate"] if has_pan else meta["nopan_rate"]
    tds_amt = (gross * rate_pct / Decimal("100")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    net_party = (gross - tds_amt).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    party = str(payload.get("party_ledger") or "").strip()
    exp_led = str(payload.get("expense_ledger") or "Professional & Technical Fees").strip()
    vdt = _parse_iso_date(payload.get("voucher_date")).isoformat() if payload.get("voucher_date") else date.today().isoformat()
    vno = str(payload.get("voucher_no") or f"TDS-{uuid.uuid4().hex[:6].upper()}").strip()

    with store._connect() as conn:
        _upsert_ledger(conn, company_id, party, "Sundry Creditors", "LIABILITY")
        _upsert_ledger(conn, company_id, exp_led, "Indirect Expenses", "EXPENSE")
        _upsert_ledger(conn, company_id, "TDS Payable", "Duties & Taxes", "LIABILITY")

    v = post_voucher_pro(
        store, company_id, "JOURNAL", vdt,
        entries=[
            {"ledger_name": exp_led, "dr_cr": "DR", "amount": str(gross)},
            {"ledger_name": party, "dr_cr": "CR", "amount": str(net_party), "bill_ref": vno},
            {"ledger_name": "TDS Payable", "dr_cr": "CR", "amount": str(tds_amt)},
        ],
        voucher_no=vno,
        narration=payload.get("narration") or f"TDS u/s {sec} @ {rate_pct}% on {party}",
        actor=actor,
    )
    tid = f"TDS-{uuid.uuid4().hex[:8].upper()}"
    qtr = _fiscal_quarter(vdt)
    with store._connect() as conn:
        conn.execute("UPDATE vouchers SET tds_section = ?, tds_amount = ? WHERE company_id = ? AND voucher_id = ?", (sec, str(tds_amt), company_id, v["voucher_id"]))
        conn.execute(
            """
            INSERT INTO books_tally_tds_entries
            (tds_id, company_id, voucher_id, deductee_ledger, deductee_pan, section_code, gross_amount, tds_rate_pct, tds_amount, deduction_date, quarter, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (tid, company_id, v["voucher_id"], party, str(payload.get("party_pan") or ""), sec, str(gross), str(rate_pct), str(tds_amt), vdt, qtr, _now_iso()),
        )
    return {
        "tds_id": tid,
        "voucher_id": v["voucher_id"],
        "section_code": sec,
        "gross_amount": str(gross),
        "tds_rate_pct": str(rate_pct),
        "tds_amount": str(tds_amt),
        "net_party_payable": str(net_party),
        "quarter": qtr,
        "threshold_exceeded": gross >= meta["single_limit"],
    }


def get_tds_26q_register(store: AccountingStore, company_id: str, quarter: Optional[str] = None) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        q = "SELECT * FROM books_tally_tds_entries WHERE company_id = ?"
        params: List[Any] = [company_id]
        if quarter:
            q += " AND quarter = ?"
            params.append(quarter.upper().strip())
        entries = [dict(r) for r in conn.execute(q + " ORDER BY deduction_date DESC", params).fetchall()]
        challans = [dict(r) for r in conn.execute("SELECT * FROM books_tally_tds_challans WHERE company_id = ? ORDER BY challan_date DESC", (company_id,)).fetchall()]
    tot_ded = sum((_q2(e["tds_amount"]) for e in entries), ZERO)
    tot_paid = sum((_q2(e["tds_amount"]) for e in entries if e["status"] == "PAID"), ZERO)
    return {"company_id": company_id, "quarter": quarter or "ALL", "total_deducted": str(_q2(tot_ded)), "total_paid": str(_q2(tot_paid)), "balance_payable": str(_q2(tot_ded - tot_paid)), "entries": entries, "challans": challans}


def record_itns281_challan(store: AccountingStore, company_id: str, payload: Dict[str, Any], actor: str = "accountant") -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    bsr = str(payload.get("bsr_code") or "").strip()
    serial = str(payload.get("challan_serial_no") or "").strip()
    c_dt = _parse_iso_date(payload.get("challan_date")).isoformat() if payload.get("challan_date") else date.today().isoformat()
    sec = str(payload.get("section_code") or "194C_2").upper().strip()
    qtr = str(payload.get("quarter") or _fiscal_quarter(c_dt)).upper().strip()
    bank = str(payload.get("bank_ledger") or "HDFC Bank Current A/c").strip()
    ids = payload.get("tds_ids") or []
    with store._connect() as conn:
        if ids:
            placeholders = ",".join("?" for _ in ids)
            rows = conn.execute(f"SELECT * FROM books_tally_tds_entries WHERE company_id = ? AND status = 'DEDUCTED' AND tds_id IN ({placeholders})", [company_id, *ids]).fetchall()
        else:
            rows = conn.execute("SELECT * FROM books_tally_tds_entries WHERE company_id = ? AND status = 'DEDUCTED' AND quarter = ? AND section_code = ?", (company_id, qtr, sec)).fetchall()
        if not rows:
            raise AccountingError("No pending deducted TDS entries found for ITNS 281 challan")
        tax_amt = sum((_q2(r["tds_amount"]) for r in rows), ZERO)
    interest = _q2(payload.get("interest_amount") or 0)
    fee = _q2(payload.get("late_fee") or 0)
    total_paid = _q2(tax_amt + interest + fee)

    v = post_voucher_pro(
        store, company_id, "PAYMENT", c_dt,
        entries=[
            {"ledger_name": "TDS Payable", "dr_cr": "DR", "amount": str(total_paid)},
            {"ledger_name": bank, "dr_cr": "CR", "amount": str(total_paid)},
        ],
        narration=f"ITNS 281 TDS Challan #{serial} BSR {bsr} ({qtr} {sec})",
        actor=actor,
    )
    cid_ch = f"CH-{uuid.uuid4().hex[:8].upper()}"
    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO books_tally_tds_challans
            (challan_id, company_id, bsr_code, challan_date, challan_serial_no, section_code, quarter, tax_amount, interest_amount, late_fee, total_paid, voucher_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (cid_ch, company_id, bsr, c_dt, serial, sec, qtr, str(tax_amt), str(interest), str(fee), str(total_paid), v["voucher_id"], _now_iso()),
        )
        for r in rows:
            conn.execute("UPDATE books_tally_tds_entries SET status = 'PAID', challan_id = ? WHERE tds_id = ?", (cid_ch, r["tds_id"]))
    return {"challan_id": cid_ch, "voucher_id": v["voucher_id"], "entries_settled": len(rows), "total_paid": str(total_paid)}


def record_tcs_entry(store: AccountingStore, company_id: str, payload: Dict[str, Any], actor: str = "accountant") -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    buyer = str(payload.get("buyer_ledger") or "").strip()
    amt = _q2(payload.get("receipt_amount"))
    rate = _q2(payload.get("tcs_rate_pct") or ("0.10" if payload.get("is_pan_available", True) else "1.00"))
    tcs_amt = (amt * rate / Decimal("100")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    cdt = _parse_iso_date(payload.get("collection_date")).isoformat() if payload.get("collection_date") else date.today().isoformat()
    with store._connect() as conn:
        _upsert_ledger(conn, company_id, buyer, "Sundry Debtors", "ASSET")
        _upsert_ledger(conn, company_id, "TCS Payable", "Duties & Taxes", "LIABILITY")
    v = post_voucher_pro(
        store, company_id, "JOURNAL", cdt,
        entries=[
            {"ledger_name": buyer, "dr_cr": "DR", "amount": str(tcs_amt)},
            {"ledger_name": "TCS Payable", "dr_cr": "CR", "amount": str(tcs_amt)},
        ],
        narration=f"TCS u/s 206C(1H) @ {rate}% on {buyer}",
        actor=actor,
    )
    tcs_id = f"TCS-{uuid.uuid4().hex[:8].upper()}"
    with store._connect() as conn:
        conn.execute(
            "INSERT INTO books_tally_tcs_entries (tcs_id, company_id, voucher_id, buyer_ledger, buyer_pan, receipt_amount, tcs_rate_pct, tcs_amount, collection_date, quarter, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (tcs_id, company_id, v["voucher_id"], buyer, str(payload.get("buyer_pan") or ""), str(amt), str(rate), str(tcs_amt), cdt, _fiscal_quarter(cdt), _now_iso()),
        )
    return {"tcs_id": tcs_id, "voucher_id": v["voucher_id"], "tcs_amount": str(tcs_amt)}


def get_tcs_register(store: AccountingStore, company_id: str) -> List[Dict[str, Any]]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM books_tally_tcs_entries WHERE company_id = ? ORDER BY collection_date DESC", (company_id,)).fetchall()]


def get_gst_tally_returns(store: AccountingStore, company_id: str, date_from: Optional[str] = None, date_to: Optional[str] = None) -> Dict[str, Any]:
    """Complete GST RCM, Section 49B/Rule 88A Tax Set-Off Matrix, Composition CMP-08 & HSN Table 12 B2B/B2C."""
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        ctrl = dict(conn.execute("SELECT * FROM books_tally_company_controls WHERE company_id = ?", (company_id,)).fetchone())
        q_v = "SELECT * FROM vouchers WHERE company_id = ? AND status = 'POSTED' AND is_pdc = 0 AND COALESCE(is_optional,0)=0"
        params: List[Any] = [company_id]
        if date_from:
            q_v += " AND voucher_date >= ?"
            params.append(date_from)
        if date_to:
            q_v += " AND voucher_date <= ?"
            params.append(date_to)
        vouchers = [dict(r) for r in conn.execute(q_v, params).fetchall()]
        v_map = {v["voucher_id"]: v for v in vouchers}

        out_igst, out_cgst, out_sgst = ZERO, ZERO, ZERO
        in_igst, in_cgst, in_sgst = ZERO, ZERO, ZERO
        rcm_taxable, rcm_tax = ZERO, ZERO
        comp_turnover = ZERO

        entries_by_vid: Dict[str, List[Any]] = {}
        if vouchers:
            eq = """
                SELECT ve.voucher_id, ve.ledger_name, ve.dr_cr, ve.amount
                FROM voucher_entries ve
                JOIN vouchers v ON v.voucher_id = ve.voucher_id
                WHERE ve.company_id = ? AND v.status = 'POSTED' AND v.is_pdc = 0 AND COALESCE(v.is_optional,0)=0
            """
            eparams: List[Any] = [company_id]
            if date_from:
                eq += " AND v.voucher_date >= ?"
                eparams.append(date_from)
            if date_to:
                eq += " AND v.voucher_date <= ?"
                eparams.append(date_to)
            for er in conn.execute(eq, eparams).fetchall():
                entries_by_vid.setdefault(er["voucher_id"], []).append(er)

        for v in vouchers:
            entries = entries_by_vid.get(v["voucher_id"], ())
            if int(v.get("is_rcm") or 0) == 1:
                rcm_taxable += _q2(v["total_amount"])
                rcm_tax += (_q2(v["total_amount"]) * Decimal("0.05")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
            if v["voucher_type"] == "SALES":
                comp_turnover += _q2(v["total_amount"])
            for e in entries:
                ln, amt = e["ledger_name"], _q2(e["amount"])
                sign = Decimal("1") if v["voucher_type"] in {"SALES", "PURCHASE"} else Decimal("-1")
                if ln == "IGST Output":
                    out_igst += amt * sign
                elif ln == "CGST Output":
                    out_cgst += amt * sign
                elif ln == "SGST Output":
                    out_sgst += amt * sign
                elif ln == "IGST Input":
                    in_igst += amt * sign
                elif ln == "CGST Input":
                    in_cgst += amt * sign
                elif ln == "SGST Input":
                    in_sgst += amt * sign

        # Rule 88A / Sec 49B Optimal Set-Off Utilization
        o_i, o_c, o_s = max(ZERO, out_igst), max(ZERO, out_cgst), max(ZERO, out_sgst)
        c_i, c_c, c_s = max(ZERO, in_igst), max(ZERO, in_cgst), max(ZERO, in_sgst)
        use_i_on_i = min(c_i, o_i); o_i -= use_i_on_i; c_i -= use_i_on_i
        use_i_on_c = min(c_i, o_c); o_c -= use_i_on_c; c_i -= use_i_on_c
        use_i_on_s = min(c_i, o_s); o_s -= use_i_on_s; c_i -= use_i_on_s
        use_c_on_c = min(c_c, o_c); o_c -= use_c_on_c; c_c -= use_c_on_c
        use_c_on_i = min(c_c, o_i); o_i -= use_c_on_i; c_c -= use_c_on_i
        use_s_on_s = min(c_s, o_s); o_s -= use_s_on_s; c_s -= use_s_on_s
        use_s_on_i = min(c_s, o_i); o_i -= use_s_on_i; c_s -= use_s_on_i

        # Table 12 HSN Split (B2B vs B2C)
        it_rows = conn.execute("SELECT ii.*, v.party_gstin, v.voucher_type FROM invoice_items ii JOIN vouchers v ON v.voucher_id = ii.voucher_id WHERE ii.company_id = ? AND v.status = 'POSTED'", (company_id,)).fetchall()
        hsn_bucket: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for r in it_rows:
            if r["voucher_id"] not in v_map or r["voucher_type"] != "SALES":
                continue
            seg = "B2B" if (r["party_gstin"] or "").strip() else "B2C"
            key = (seg, r["hsn_code"] or "9999")
            b = hsn_bucket.setdefault(key, {"segment": seg, "hsn_code": key[1], "unit": r["unit"], "qty": ZERO, "taxable": ZERO, "igst": ZERO, "cgst": ZERO, "sgst": ZERO})
            b["qty"] += _q2(r["qty"])
            b["taxable"] += _q2(r["taxable_value"])
            b["igst"] += _q2(r["igst"])
            b["cgst"] += _q2(r["cgst"])
            b["sgst"] += _q2(r["sgst"])

    comp_rate = _q2(ctrl.get("composition_rate_pct") or "1.00")
    cmp08_tax = (comp_turnover * comp_rate / Decimal("100")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    return {
        "company_id": company_id,
        "rcm_summary": {"taxable_inward_rcm": str(_q2(rcm_taxable)), "cash_liability_3_1_d": str(_q2(rcm_tax)), "eligible_itc_4_a_3": str(_q2(rcm_tax))},
        "gst_setoff_matrix": {
            "output_liability": {"igst": str(_q2(out_igst)), "cgst": str(_q2(out_cgst)), "sgst": str(_q2(out_sgst))},
            "input_credit": {"igst": str(_q2(in_igst)), "cgst": str(_q2(in_cgst)), "sgst": str(_q2(in_sgst))},
            "cash_payable": {"igst": str(_q2(o_i)), "cgst": str(_q2(o_c)), "sgst": str(_q2(o_s)), "total": str(_q2(o_i + o_c + o_s))},
            "credit_carried_forward": {"igst": str(_q2(c_i)), "cgst": str(_q2(c_c)), "sgst": str(_q2(c_s))},
        },
        "cmp08_quarterly": {"gst_reg_type": ctrl.get("gst_reg_type", "REGULAR"), "composition_rate_pct": str(comp_rate), "outward_turnover": str(_q2(comp_turnover)), "tax_payable_cmp08": str(_q2(cmp08_tax + rcm_tax))},
        "hsn_summary_b2b_b2c": [{k: (str(_q2(v)) if isinstance(v, Decimal) else v) for k, v in row.items()} for row in hsn_bucket.values()],
    }


def build_eway_bill_json_and_dto(store: AccountingStore, company_id: str, irn_or_doc: str) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        row = conn.execute(
            "SELECT * FROM einvoices WHERE company_id = ? AND (irn = ? OR doc_no = ? OR ewb_no = ?)",
            (company_id, irn_or_doc, irn_or_doc, irn_or_doc),
        ).fetchone()
        if not row:
            raise AccountingError(f"e-Invoice / E-Way Bill not found: {irn_or_doc}")
        comp = conn.execute("SELECT * FROM companies WHERE company_id = ?", (company_id,)).fetchone()
    e = dict(row)
    payload = {
        "supplyType": e.get("supply_type") or "O",
        "subSupplyType": e.get("sub_supply_type") or "1",
        "docType": e["doc_type"],
        "docNo": e["doc_no"],
        "docDate": e["doc_date"],
        "fromGstin": e["seller_gstin"],
        "fromTrdName": comp["name"] if comp else company_id,
        "toGstin": e["buyer_gstin"],
        "totInvValue": float(_q2(e["total_invoice_value"])),
        "taxableAmount": float(_q2(e["taxable_value"])),
        "transMode": e.get("transport_mode") or "1",
        "transDistance": str(e.get("distance_km") or 45),
        "transporterId": e.get("transporter_id") or "",
        "transporterName": e.get("transporter_name") or "",
        "vehicleNo": e.get("vehicle_no") or "",
        "vehicleType": e.get("vehicle_type") or "R",
        "ewayBillNo": e.get("ewb_no") or "",
        "ewayBillValidTill": e.get("ewb_valid_till") or "",
        "irn": e["irn"],
    }
    return {"einvoice": e, "nic_eway_bill_json": payload}


# ---------------------------------------------------------------------------
# 6. Native BooksOS Payroll (Employees, Attendance, EPF/ESI/PT/TDS & Ledger Post)
# ---------------------------------------------------------------------------


def upsert_employee(store: AccountingStore, company_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    code = str(payload.get("emp_code") or "").upper().strip()
    name = str(payload.get("full_name") or "").strip()
    if not code or not name:
        raise AccountingError("emp_code and full_name are required")
    eid = f"EMP-{uuid.uuid4().hex[:8].upper()}"
    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO books_tally_employees
            (emp_id, company_id, emp_code, full_name, department, designation, doj, pan, uan, esic_no,
             bank_account, ifsc, basic_pay, hra, conveyance, special_allowance, pf_applicable, esi_applicable, pt_state, tds_monthly, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id, emp_code) DO UPDATE SET
                full_name=excluded.full_name, department=excluded.department, designation=excluded.designation,
                uan=excluded.uan, esic_no=excluded.esic_no, basic_pay=excluded.basic_pay, hra=excluded.hra,
                conveyance=excluded.conveyance, special_allowance=excluded.special_allowance,
                pf_applicable=excluded.pf_applicable, esi_applicable=excluded.esi_applicable, tds_monthly=excluded.tds_monthly
            """,
            (
                eid, company_id, code, name,
                str(payload.get("department") or "Operations"),
                str(payload.get("designation") or "Executive"),
                str(payload.get("doj") or date.today().isoformat()),
                str(payload.get("pan") or ""),
                str(payload.get("uan") or ""),
                str(payload.get("esic_no") or ""),
                str(payload.get("bank_account") or ""),
                str(payload.get("ifsc") or ""),
                str(_q2(payload.get("basic_pay") or 0)),
                str(_q2(payload.get("hra") or 0)),
                str(_q2(payload.get("conveyance") or 0)),
                str(_q2(payload.get("special_allowance") or 0)),
                1 if payload.get("pf_applicable", True) else 0,
                1 if payload.get("esi_applicable", True) else 0,
                str(payload.get("pt_state") or "GJ").upper(),
                str(_q2(payload.get("tds_monthly") or 0)),
                _now_iso(),
            ),
        )
        return dict(conn.execute("SELECT * FROM books_tally_employees WHERE company_id = ? AND emp_code = ?", (company_id, code)).fetchone())


def record_attendance(store: AccountingStore, company_id: str, month_yyyy_mm: str, records: List[Dict[str, Any]]) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        for r in records:
            conn.execute(
                """
                INSERT INTO books_tally_attendance
                (company_id, emp_code, month_yyyy_mm, calendar_days, present_days, paid_leave_days, lop_days, overtime_hours)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(company_id, emp_code, month_yyyy_mm) DO UPDATE SET
                    calendar_days=excluded.calendar_days, present_days=excluded.present_days,
                    paid_leave_days=excluded.paid_leave_days, lop_days=excluded.lop_days, overtime_hours=excluded.overtime_hours
                """,
                (
                    company_id,
                    str(r["emp_code"]).upper().strip(),
                    month_yyyy_mm,
                    int(r.get("calendar_days") or 30),
                    str(r.get("present_days") or "30.0"),
                    str(r.get("paid_leave_days") or "0.0"),
                    str(r.get("lop_days") or "0.0"),
                    str(r.get("overtime_hours") or "0.0"),
                ),
            )
    return {"month_yyyy_mm": month_yyyy_mm, "saved_records": len(records)}


def compute_and_run_payroll(store: AccountingStore, company_id: str, month_yyyy_mm: str, actor: str = "accountant") -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        emps = [dict(r) for r in conn.execute("SELECT * FROM books_tally_employees WHERE company_id = ? AND status = 'ACTIVE' ORDER BY emp_code", (company_id,)).fetchall()]
        if not emps:
            raise AccountingError("Add at least one employee before running Payroll")
        att_map = {
            r["emp_code"]: dict(r)
            for r in conn.execute("SELECT * FROM books_tally_attendance WHERE company_id = ? AND month_yyyy_mm = ?", (company_id, month_yyyy_mm)).fetchall()
        }

    payslips = []
    tot_gross = tot_epf_ee = tot_epf_er = tot_eps_er = tot_esi_ee = tot_esi_er = tot_pt = tot_tds = tot_net = ZERO
    for e in emps:
        att = att_map.get(e["emp_code"], {"calendar_days": 30, "present_days": "30", "paid_leave_days": "0"})
        cal = Decimal(str(att["calendar_days"] or 30))
        paid_days = Decimal(str(att["present_days"] or 30)) + Decimal(str(att.get("paid_leave_days") or 0))
        ratio = min(Decimal("1"), (paid_days / cal)) if cal > ZERO else Decimal("1")

        basic = (_q2(e["basic_pay"]) * ratio).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        hra = (_q2(e["hra"]) * ratio).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        conv = (_q2(e["conveyance"]) * ratio).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        spec = (_q2(e["special_allowance"]) * ratio).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        gross = _q2(basic + hra + conv + spec)

        pf_wage = min(basic, Decimal("15000.00")) if int(e["pf_applicable"] or 0) == 1 else ZERO
        epf_ee = (pf_wage * Decimal("0.12")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        eps_er = (pf_wage * Decimal("0.0833")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        epf_er = (epf_ee - eps_er).quantize(TWOPLACES, rounding=ROUND_HALF_UP) if pf_wage > ZERO else ZERO

        esi_eligible = int(e["esi_applicable"] or 0) == 1 and gross <= Decimal("21000.00")
        esi_ee = (gross * Decimal("0.0075")).quantize(TWOPLACES, rounding=ROUND_HALF_UP) if esi_eligible else ZERO
        esi_er = (gross * Decimal("0.0325")).quantize(TWOPLACES, rounding=ROUND_HALF_UP) if esi_eligible else ZERO
        pt = Decimal("200.00") if gross >= Decimal("12000.00") else ZERO
        tds_m = _q2(e["tds_monthly"])
        net = _q2(gross - (epf_ee + esi_ee + pt + tds_m))

        tot_gross += gross; tot_epf_ee += epf_ee; tot_epf_er += epf_er; tot_eps_er += eps_er
        tot_esi_ee += esi_ee; tot_esi_er += esi_er; tot_pt += pt; tot_tds += tds_m; tot_net += net
        payslips.append({
            "emp_code": e["emp_code"], "full_name": e["full_name"], "department": e["department"],
            "paid_days": str(paid_days), "calendar_days": int(cal),
            "basic": str(basic), "hra": str(hra), "conveyance": str(conv), "special_allowance": str(spec),
            "gross": str(gross), "epf_ee": str(epf_ee), "epf_er": str(epf_er), "eps_er": str(eps_er),
            "esi_ee": str(esi_ee), "esi_er": str(esi_er), "pt": str(pt), "tds": str(tds_m), "net_payable": str(net),
        })

    run_id = f"PAY-{month_yyyy_mm}-{uuid.uuid4().hex[:6].upper()}"
    with store._connect() as conn:
        conn.execute("DELETE FROM books_tally_payroll_runs WHERE company_id = ? AND month_yyyy_mm = ?", (company_id, month_yyyy_mm))
        conn.execute(
            """
            INSERT INTO books_tally_payroll_runs
            (run_id, company_id, month_yyyy_mm, employee_count, gross_total, epf_ee_total, epf_er_total, eps_er_total,
             esi_ee_total, esi_er_total, pt_total, tds_total, net_payable_total, payslips_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (run_id, company_id, month_yyyy_mm, len(payslips), str(_q2(tot_gross)), str(_q2(tot_epf_ee)), str(_q2(tot_epf_er)), str(_q2(tot_eps_er)), str(_q2(tot_esi_ee)), str(_q2(tot_esi_er)), str(_q2(tot_pt)), str(_q2(tot_tds)), str(_q2(tot_net)), json.dumps(payslips), _now_iso()),
        )
        store._append_audit_block(conn, company_id, actor, "RUN_PAYROLL", "PAYROLL", run_id, {}, {"month": month_yyyy_mm, "net": str(_q2(tot_net))})
    return get_payroll_runs(store, company_id, run_id=run_id)[0]


def get_payroll_runs(store: AccountingStore, company_id: str, run_id: Optional[str] = None) -> List[Dict[str, Any]]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        q = "SELECT * FROM books_tally_payroll_runs WHERE company_id = ?"
        params: List[Any] = [company_id]
        if run_id:
            q += " AND run_id = ?"
            params.append(run_id)
        rows = [dict(r) for r in conn.execute(q + " ORDER BY month_yyyy_mm DESC", params).fetchall()]
        for r in rows:
            r["payslips"] = json.loads(r.get("payslips_json") or "[]")
        return rows


def post_payroll_to_ledger(store: AccountingStore, company_id: str, run_id: str, pay_via_bank_ledger: Optional[str] = None, actor: str = "accountant") -> Dict[str, Any]:
    runs = get_payroll_runs(store, company_id, run_id=run_id)
    if not runs:
        raise AccountingError(f"Payroll run not found: {run_id}")
    r = runs[0]
    if r.get("posted_voucher_id"):
        raise AccountingError(f"Payroll already posted to voucher {r['posted_voucher_id']}")
    gross = _q2(r["gross_total"])
    epf_er_tot = _q2(r["epf_er_total"]) + _q2(r["eps_er_total"])
    esi_er_tot = _q2(r["esi_er_total"])
    epf_tot = _q2(r["epf_ee_total"]) + epf_er_tot
    esi_tot = _q2(r["esi_ee_total"]) + esi_er_tot
    pt = _q2(r["pt_total"])
    tds = _q2(r["tds_total"])
    net = _q2(r["net_payable_total"])
    target_cr_led = pay_via_bank_ledger or "Salary Payable"

    with store._connect() as conn:
        _upsert_ledger(conn, company_id, "Salary Expense", "Indirect Expenses", "EXPENSE")
        _upsert_ledger(conn, company_id, "Employer PF & ESI Contribution", "Indirect Expenses", "EXPENSE")
        _upsert_ledger(conn, company_id, "Salary Payable", "Current Liabilities", "LIABILITY")
        _upsert_ledger(conn, company_id, "EPF Payable", "Duties & Taxes", "LIABILITY")
        _upsert_ledger(conn, company_id, "ESI Payable", "Duties & Taxes", "LIABILITY")
        _upsert_ledger(conn, company_id, "Professional Tax Payable", "Duties & Taxes", "LIABILITY")
        _upsert_ledger(conn, company_id, "TDS Salary Payable", "Duties & Taxes", "LIABILITY")

    entries = [{"ledger_name": "Salary Expense", "dr_cr": "DR", "amount": str(gross)}]
    if (epf_er_tot + esi_er_tot) > ZERO:
        entries.append({"ledger_name": "Employer PF & ESI Contribution", "dr_cr": "DR", "amount": str(_q2(epf_er_tot + esi_er_tot))})
    entries.append({"ledger_name": target_cr_led, "dr_cr": "CR", "amount": str(net)})
    if epf_tot > ZERO:
        entries.append({"ledger_name": "EPF Payable", "dr_cr": "CR", "amount": str(epf_tot)})
    if esi_tot > ZERO:
        entries.append({"ledger_name": "ESI Payable", "dr_cr": "CR", "amount": str(esi_tot)})
    if pt > ZERO:
        entries.append({"ledger_name": "Professional Tax Payable", "dr_cr": "CR", "amount": str(pt)})
    if tds > ZERO:
        entries.append({"ledger_name": "TDS Salary Payable", "dr_cr": "CR", "amount": str(tds)})

    v = post_voucher_pro(store, company_id, "PAYROLL", date.today().isoformat(), entries, narration=f"Payroll for {r['month_yyyy_mm']} ({r['employee_count']} staff)", actor=actor)
    with store._connect() as conn:
        conn.execute("UPDATE books_tally_payroll_runs SET posted_voucher_id = ? WHERE run_id = ?", (v["voucher_id"], run_id))
    return {"run_id": run_id, "voucher_id": v["voucher_id"], "net_payable": str(net)}


# ---------------------------------------------------------------------------
# 7. Complete Financial Statements, Filtered Day Book, Ratios, CSV & RBAC
# ---------------------------------------------------------------------------


def get_daybook_filtered(
    store: AccountingStore,
    company_id: str,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    voucher_type: Optional[str] = None,
    status: Optional[str] = None,
    search: Optional[str] = None,
    include_optional: bool = True,
) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    vouchers = store.get_vouchers(company_id, include_cancelled=(status != "POSTED"))
    s_low = (search or "").lower().strip()
    vt_up = (voucher_type or "").upper().strip()
    st_up = (status or "").upper().strip()
    out = []
    tot_amt = ZERO
    for v in vouchers:
        if date_from and v["voucher_date"] < date_from:
            continue
        if date_to and v["voucher_date"] > date_to:
            continue
        if vt_up and vt_up != "ALL" and v["voucher_type"] != vt_up:
            continue
        if st_up and st_up != "ALL" and v["status"] != st_up:
            continue
        if not include_optional and (v.get("is_optional") or v.get("is_memorandum")):
            continue
        if s_low:
            hay = f"{v['voucher_no']} {v['narration']} {v['voucher_type']} " + " ".join(e["ledger_name"] for e in v.get("entries", []))
            if s_low not in hay.lower():
                continue
        if v["status"] == "POSTED":
            tot_amt += _q2(v["total_amount"])
        out.append(v)
    return {"company_id": company_id, "count": len(out), "total_posted_value": str(_q2(tot_amt)), "vouchers": out}


def _period_ledger_closing(store: AccountingStore, company_id: str, date_from: Optional[str] = None, date_to: Optional[str] = None) -> List[Dict[str, Any]]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        ledgers = [dict(r) for r in conn.execute("SELECT * FROM ledgers WHERE company_id = ? ORDER BY name", (company_id,)).fetchall()]
        groups = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM books_tally_groups WHERE company_id = ?", (company_id,)).fetchall()}
        q = """
            SELECT ve.ledger_name, ve.dr_cr, ve.amount
            FROM voucher_entries ve
            JOIN vouchers v ON v.voucher_id = ve.voucher_id
            WHERE ve.company_id = ? AND v.status = 'POSTED' AND v.is_pdc = 0
              AND COALESCE(v.is_optional,0)=0 AND COALESCE(v.is_memorandum,0)=0 AND COALESCE(v.is_reversing,0)=0
        """
        params: List[Any] = [company_id]
        if date_from:
            q += " AND v.voucher_date >= ?"
            params.append(date_from)
        if date_to:
            q += " AND v.voucher_date <= ?"
            params.append(date_to)
        rows = conn.execute(q, params).fetchall()

    bal: Dict[str, Dict[str, Any]] = {}
    for l in ledgers:
        ob = _q2(l["opening_balance"])
        gmeta = groups.get(l["parent_group"], {})
        bal[l["name"]] = {
            "ledger_name": l["name"],
            "parent_group": l["parent_group"],
            "nature": l["nature"],
            "affects_gp": int(gmeta.get("affects_gross_profit") or (1 if l["parent_group"] in {"Sales Accounts", "Purchase Accounts", "Direct Incomes", "Direct Expenses"} else 0)),
            "dr": ob if (not date_from and l["opening_dr_cr"] == "DR") else ZERO,
            "cr": ob if (not date_from and l["opening_dr_cr"] == "CR") else ZERO,
        }
    for r in rows:
        nm = r["ledger_name"]
        if nm not in bal:
            bal[nm] = {"ledger_name": nm, "parent_group": "Indirect Expenses", "nature": "EXPENSE", "affects_gp": 0, "dr": ZERO, "cr": ZERO}
        amt = _q2(r["amount"])
        if r["dr_cr"] == "DR":
            bal[nm]["dr"] += amt
        else:
            bal[nm]["cr"] += amt

    out = []
    for b in bal.values():
        net = _q2(b["dr"] - b["cr"])
        if net != ZERO:
            out.append({**b, "net_dr": net if net > ZERO else ZERO, "net_cr": abs(net) if net < ZERO else ZERO})
    return out


def _get_bs_and_pnl(
    store: AccountingStore,
    company_id: str,
    as_of: Optional[str] = None,
    pnl: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    rows = _period_ledger_closing(store, company_id, None, as_of)
    pnl_data = pnl if pnl is not None else get_full_profit_and_loss(store, company_id, None, as_of, _precomputed_rows=rows)
    net_profit = _q2(pnl_data["net_profit"])
    op_stock = _q2(pnl_data["opening_stock"])
    liab_groups: Dict[str, List[Dict[str, str]]] = {}
    asset_groups: Dict[str, List[Dict[str, str]]] = {}
    tot_liab = ZERO
    tot_asset = ZERO
    has_stock_ledger_opening = False
    for r in rows:
        pg = r["parent_group"]
        if pg == "Stock-in-Hand":
            has_stock_ledger_opening = True
            continue
        if r["nature"] == "LIABILITY":
            amt = _q2(r["net_cr"] - r["net_dr"])
            tot_liab += amt
            liab_groups.setdefault(pg, []).append({"ledger_name": r["ledger_name"], "amount": str(amt)})
        elif r["nature"] == "ASSET":
            amt = _q2(r["net_dr"] - r["net_cr"])
            tot_asset += amt
            asset_groups.setdefault(pg, []).append({"ledger_name": r["ledger_name"], "amount": str(amt)})
    if not has_stock_ledger_opening and op_stock > ZERO:
        liab_groups.setdefault("Capital Account", []).append({"ledger_name": "Opening Stock Capital Reserve", "amount": str(op_stock)})
        tot_liab += op_stock
    closing_stock = _q2(pnl_data["closing_stock"])
    if closing_stock > ZERO:
        asset_groups.setdefault("Stock-in-Hand", []).append({"ledger_name": "Closing Stock", "amount": str(closing_stock)})
    tot_liab_eq = _q2(tot_liab + net_profit)
    tot_assets_final = _q2(tot_asset + closing_stock)
    bs_data = {
        "company_id": company_id,
        "as_of": as_of or date.today().isoformat(),
        "opening_stock": str(op_stock),
        "net_profit": str(net_profit),
        "closing_stock": str(closing_stock),
        "total_liabilities_and_equity": str(tot_liab_eq),
        "total_assets": str(tot_assets_final),
        "difference": str(_q2(abs(tot_assets_final - tot_liab_eq))),
        "liabilities_by_group": liab_groups,
        "assets_by_group": asset_groups,
    }
    return bs_data, pnl_data


def get_full_profit_and_loss(
    store: AccountingStore,
    company_id: str,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    _precomputed_rows: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    rows = _precomputed_rows if _precomputed_rows is not None else _period_ledger_closing(store, company_id, date_from, date_to)
    inv = get_inventory_reports(store, company_id, "summary")
    closing_stock = _q2(inv["total_closing_value"])
    with store._connect() as conn:
        op_stock = sum((_q2(r["opening_value"]) for r in conn.execute("SELECT opening_value FROM stock_items WHERE company_id = ?", (company_id,)).fetchall()), ZERO)

    sales_lines, purch_lines, dir_exp, dir_inc, ind_exp, ind_inc = [], [], [], [], [], []
    sales_tot = purch_tot = dir_exp_tot = dir_inc_tot = ind_exp_tot = ind_inc_tot = ZERO
    for r in rows:
        pg = r["parent_group"]
        if r["nature"] == "INCOME":
            amt = _q2(r["net_cr"] - r["net_dr"])
            line = {"ledger_name": r["ledger_name"], "parent_group": pg, "amount": str(amt)}
            if pg == "Sales Accounts":
                sales_tot += amt; sales_lines.append(line)
            elif pg == "Direct Incomes" or r["affects_gp"]:
                dir_inc_tot += amt; dir_inc.append(line)
            else:
                ind_inc_tot += amt; ind_inc.append(line)
        elif r["nature"] == "EXPENSE":
            amt = _q2(r["net_dr"] - r["net_cr"])
            line = {"ledger_name": r["ledger_name"], "parent_group": pg, "amount": str(amt)}
            if pg == "Purchase Accounts":
                purch_tot += amt; purch_lines.append(line)
            elif pg == "Direct Expenses" or r["affects_gp"]:
                dir_exp_tot += amt; dir_exp.append(line)
            else:
                ind_exp_tot += amt; ind_exp.append(line)

    gross_profit = _q2((sales_tot + dir_inc_tot + closing_stock) - (op_stock + purch_tot + dir_exp_tot))
    net_profit = _q2(gross_profit + ind_inc_tot - ind_exp_tot)
    return {
        "company_id": company_id,
        "opening_stock": str(_q2(op_stock)),
        "closing_stock": str(closing_stock),
        "sales_total": str(_q2(sales_tot)),
        "purchase_total": str(_q2(purch_tot)),
        "direct_income_total": str(_q2(dir_inc_tot)),
        "direct_expense_total": str(_q2(dir_exp_tot)),
        "gross_profit": str(gross_profit),
        "indirect_income_total": str(_q2(ind_inc_tot)),
        "indirect_expense_total": str(_q2(ind_exp_tot)),
        "net_profit": str(net_profit),
        "sections": {"sales": sales_lines, "purchases": purch_lines, "direct_expenses": dir_exp, "direct_incomes": dir_inc, "indirect_expenses": ind_exp, "indirect_incomes": ind_inc},
    }


def get_full_balance_sheet(store: AccountingStore, company_id: str, as_of: Optional[str] = None) -> Dict[str, Any]:
    bs_data, _ = _get_bs_and_pnl(store, company_id, as_of=as_of)
    return bs_data


def get_cash_flow_statement(store: AccountingStore, company_id: str, date_from: Optional[str] = None, date_to: Optional[str] = None) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        q = """
            SELECT v.voucher_id, v.voucher_type, v.voucher_date, ve.ledger_name, ve.dr_cr, ve.amount, l.parent_group
            FROM vouchers v
            JOIN voucher_entries ve ON ve.voucher_id = v.voucher_id
            LEFT JOIN ledgers l ON l.company_id = ve.company_id AND l.name = ve.ledger_name
            WHERE v.company_id = ? AND v.status = 'POSTED' AND v.is_pdc = 0
              AND COALESCE(v.is_optional,0)=0 AND COALESCE(v.is_memorandum,0)=0
        """
        params: List[Any] = [company_id]
        if date_from:
            q += " AND v.voucher_date >= ?"
            params.append(date_from)
        if date_to:
            q += " AND v.voucher_date <= ?"
            params.append(date_to)
        rows = conn.execute(q, params).fetchall()

    by_v: Dict[str, List[Any]] = {}
    for r in rows:
        by_v.setdefault(r["voucher_id"], []).append(r)

    op_in = op_out = inv_in = inv_out = fin_in = fin_out = ZERO
    for vlines in by_v.values():
        cash_delta = ZERO
        counter_groups = set()
        for ln in vlines:
            if ln["parent_group"] in {"Cash-in-Hand", "Bank Accounts", "Bank OD A/c"}:
                cash_delta += _q2(ln["amount"]) if ln["dr_cr"] == "DR" else -_q2(ln["amount"])
            else:
                counter_groups.add(ln["parent_group"] or "")
        if cash_delta == ZERO or not counter_groups:
            continue
        if counter_groups & {"Fixed Assets", "Investments"}:
            if cash_delta > ZERO:
                inv_in += cash_delta
            else:
                inv_out += abs(cash_delta)
        elif counter_groups & {"Capital Account", "Reserves & Surplus", "Loans (Liability)", "Secured Loans", "Unsecured Loans"}:
            if cash_delta > ZERO:
                fin_in += cash_delta
            else:
                fin_out += abs(cash_delta)
        else:
            if cash_delta > ZERO:
                op_in += cash_delta
            else:
                op_out += abs(cash_delta)
    op_net = _q2(op_in - op_out)
    inv_net = _q2(inv_in - inv_out)
    fin_net = _q2(fin_in - fin_out)
    return {
        "company_id": company_id,
        "operating": {"inflow": str(_q2(op_in)), "outflow": str(_q2(op_out)), "net": str(op_net)},
        "investing": {"inflow": str(_q2(inv_in)), "outflow": str(_q2(inv_out)), "net": str(inv_net)},
        "financing": {"inflow": str(_q2(fin_in)), "outflow": str(_q2(fin_out)), "net": str(fin_net)},
        "net_cash_flow": str(_q2(op_net + inv_net + fin_net)),
    }


def get_funds_flow_statement(store: AccountingStore, company_id: str, _bs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    bs = _bs if _bs is not None else get_full_balance_sheet(store, company_id)
    ca = ZERO
    for grp in ("Current Assets", "Sundry Debtors", "Cash-in-Hand", "Bank Accounts", "Stock-in-Hand", "Deposits (Asset)", "Loans & Advances (Asset)"):
        ca += sum((_q2(x["amount"]) for x in bs["assets_by_group"].get(grp, [])), ZERO)
    cl = ZERO
    for grp in ("Current Liabilities", "Sundry Creditors", "Duties & Taxes", "Provisions"):
        cl += sum((_q2(x["amount"]) for x in bs["liabilities_by_group"].get(grp, [])), ZERO)
    wc = _q2(ca - cl)
    return {
        "company_id": company_id,
        "current_assets": str(_q2(ca)),
        "current_liabilities": str(_q2(cl)),
        "net_working_capital": str(wc),
        "net_profit_source": bs["net_profit"],
    }


def get_financial_ratios(store: AccountingStore, company_id: str) -> Dict[str, Any]:
    bs, pnl = _get_bs_and_pnl(store, company_id)
    ff = get_funds_flow_statement(store, company_id, _bs=bs)
    ca = _q2(ff["current_assets"])
    cl = _q2(ff["current_liabilities"])
    stock = _q2(bs["closing_stock"])
    quick_assets = max(ZERO, _q2(ca - stock))
    debt = sum(
        (_q2(x["amount"]) for g in ("Loans (Liability)", "Secured Loans", "Unsecured Loans", "Bank OD A/c") for x in bs["liabilities_by_group"].get(g, [])),
        ZERO,
    )
    equity = sum(
        (_q2(x["amount"]) for g in ("Capital Account", "Reserves & Surplus") for x in bs["liabilities_by_group"].get(g, [])),
        ZERO,
    ) + _q2(bs["net_profit"])
    sales = _q2(pnl["sales_total"])
    gp = _q2(pnl["gross_profit"])
    np = _q2(pnl["net_profit"])
    return {
        "company_id": company_id,
        "working_capital": ff["net_working_capital"],
        "current_ratio": str((ca / cl).quantize(TWOPLACES, rounding=ROUND_HALF_UP)) if cl > ZERO else "0.00",
        "quick_ratio": str((quick_assets / cl).quantize(TWOPLACES, rounding=ROUND_HALF_UP)) if cl > ZERO else "0.00",
        "debt_equity_ratio": str((debt / equity).quantize(TWOPLACES, rounding=ROUND_HALF_UP)) if equity > ZERO else "0.00",
        "gross_profit_pct": str(((gp / sales) * Decimal("100")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)) if sales > ZERO else "0.00",
        "net_profit_pct": str(((np / sales) * Decimal("100")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)) if sales > ZERO else "0.00",
        "inventory_turnover": str((sales / stock).quantize(TWOPLACES, rounding=ROUND_HALF_UP)) if stock > ZERO else "0.00",
        "roi_pct": str(((np / equity) * Decimal("100")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)) if equity > ZERO else "0.00",
    }


def get_ar_ap_ageing(store: AccountingStore, company_id: str, as_of: Optional[str] = None) -> Dict[str, Any]:
    out = get_bill_outstanding(store, company_id, as_of=as_of)
    buckets = {
        "RECEIVABLE": {"0_30d": ZERO, "31_60d": ZERO, "61_90d": ZERO, "gt_90d": ZERO},
        "PAYABLE": {"0_30d": ZERO, "31_60d": ZERO, "61_90d": ZERO, "gt_90d": ZERO},
    }
    for b in out["bills"]:
        d = int(b["overdue_days"])
        amt = _q2(b["pending_amount"])
        sd = b["side"]
        if d <= 30:
            buckets[sd]["0_30d"] += amt
        elif d <= 60:
            buckets[sd]["31_60d"] += amt
        elif d <= 90:
            buckets[sd]["61_90d"] += amt
        else:
            buckets[sd]["gt_90d"] += amt
    return {
        "company_id": company_id,
        "as_of": out["as_of"],
        "receivable_buckets": {k: str(_q2(v)) for k, v in buckets["RECEIVABLE"].items()},
        "payable_buckets": {k: str(_q2(v)) for k, v in buckets["PAYABLE"].items()},
        "bills": out["bills"],
    }


def export_report_csv(store: AccountingStore, company_id: str, report: str = "tb", **kwargs: Any) -> str:
    """Export any BooksOS report as UTF-8 BOM CSV ready for Excel."""
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf)
    rep = (report or "tb").lower().strip()
    if rep == "daybook":
        db = get_daybook_filtered(store, company_id, date_from=kwargs.get("date_from"), date_to=kwargs.get("date_to"), voucher_type=kwargs.get("voucher_type"))
        w.writerow(["Voucher Date", "Type", "Voucher No", "Narration", "Amount", "Status", "Currency"])
        for v in db["vouchers"]:
            w.writerow([v["voucher_date"], v["voucher_type"], v["voucher_no"], v["narration"], v["total_amount"], v["status"], v.get("currency_code", "INR")])
    elif rep == "pnl":
        p = get_full_profit_and_loss(store, company_id, kwargs.get("date_from"), kwargs.get("date_to"))
        w.writerow(["Section", "Ledger", "Group", "Amount (INR)"])
        for sec_k, rows in p["sections"].items():
            for r in rows:
                w.writerow([sec_k.upper(), r["ledger_name"], r["parent_group"], r["amount"]])
        w.writerow(["SUMMARY", "Gross Profit", "", p["gross_profit"]])
        w.writerow(["SUMMARY", "Net Profit", "", p["net_profit"]])
    elif rep == "bs":
        b = get_full_balance_sheet(store, company_id, kwargs.get("date_to"))
        w.writerow(["Side", "Group", "Ledger", "Amount (INR)"])
        for g, rows in b["liabilities_by_group"].items():
            for r in rows:
                w.writerow(["LIABILITY", g, r["ledger_name"], r["amount"]])
        w.writerow(["EQUITY", "Profit & Loss A/c", "Net Profit", b["net_profit"]])
        for g, rows in b["assets_by_group"].items():
            for r in rows:
                w.writerow(["ASSET", g, r["ledger_name"], r["amount"]])
    elif rep == "ageing":
        ag = get_ar_ap_ageing(store, company_id)
        w.writerow(["Side", "Party", "Bill Ref", "Bill Date", "Due Date", "Overdue Days", "Pending Amount"])
        for x in ag["bills"]:
            w.writerow([x["side"], x["ledger_name"], x["bill_ref"], x["bill_date"], x["due_date"], x["overdue_days"], x["pending_amount"]])
    elif rep == "tds26q":
        t = get_tds_26q_register(store, company_id, kwargs.get("quarter"))
        w.writerow(["Date", "Quarter", "Section", "Deductee", "PAN", "Gross Amount", "Rate %", "TDS Amount", "Status"])
        for x in t["entries"]:
            w.writerow([x["deduction_date"], x["quarter"], x["section_code"], x["deductee_ledger"], x["deductee_pan"], x["gross_amount"], x["tds_rate_pct"], x["tds_amount"], x["status"]])
    elif rep == "stock_summary":
        st = get_inventory_reports(store, company_id, "summary")
        w.writerow(["Item Name", "Group", "Unit", "HSN", "Closing Qty", "Avg Cost Rate", "Closing Value"])
        for x in st["items"]:
            w.writerow([x["name"], x["stock_group"], x["base_unit"], x["hsn_code"], x["closing_qty"], x["avg_cost_rate"], x["closing_value"]])
    else:
        tb = store.get_trial_balance(company_id)
        w.writerow(["Ledger Name", "Parent Group", "Nature", "Closing Debit", "Closing Credit"])
        for l in tb["ledgers"]:
            w.writerow([l["ledger_name"], l["parent_group"], l["nature"], l["closing_debit"], l["closing_credit"]])
    return buf.getvalue()


def create_staff_user(store: AccountingStore, company_id: str, username: str, email: str, role: str, pin: str) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    r_up = str(role or "DATA_ENTRY").upper().strip()
    if r_up not in VALID_RBAC_ROLES:
        raise AccountingError(f"Role must be one of {sorted(VALID_RBAC_ROLES)}")
    clean_email = email.lower().strip()
    if "@" not in clean_email:
        raise AccountingError("Valid email is required for staff user")
    uid = f"USR-{uuid.uuid4().hex[:8].upper()}"
    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO books_tally_users (user_id, company_id, username, email, role, pin_hash, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?)
            ON CONFLICT(company_id, email) DO UPDATE SET username=excluded.username, role=excluded.role, pin_hash=excluded.pin_hash, is_active=1
            """,
            (uid, company_id, username.strip(), clean_email, r_up, _hash_pin(pin), _now_iso()),
        )
        row = conn.execute("SELECT user_id, company_id, username, email, role, is_active, created_at FROM books_tally_users WHERE company_id=? AND email=?", (company_id, clean_email)).fetchone()
        return dict(row)


def list_staff_users(store: AccountingStore, company_id: str) -> List[Dict[str, Any]]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        return [dict(r) for r in conn.execute("SELECT user_id, company_id, username, email, role, is_active, created_at FROM books_tally_users WHERE company_id = ? ORDER BY created_at DESC", (company_id,)).fetchall()]


def login_staff_user(store: AccountingStore, company_id: str, email: str, pin: str) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        u = conn.execute("SELECT * FROM books_tally_users WHERE company_id = ? AND email = ? AND is_active = 1", (company_id, email.lower().strip())).fetchone()
        if not u or not _verify_pin(pin, u["pin_hash"]):
            raise AccountingError("Invalid staff email or PIN")
        token = f"bsk_{secrets.token_urlsafe(24)}"
        thash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        exp = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
        conn.execute(
            "INSERT INTO books_tally_staff_sessions (token_hash, company_id, user_id, role, username, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
            (thash, company_id, u["user_id"], u["role"], u["username"], exp),
        )
        return {"staff_token": token, "company_id": company_id, "user_id": u["user_id"], "username": u["username"], "role": u["role"], "expires_at": exp}


def resolve_staff_role(store: AccountingStore, company_id: str, staff_token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not staff_token:
        return None
    ensure_tally_pro_schema(store)
    thash = hashlib.sha256(staff_token.strip().encode("utf-8")).hexdigest()
    with store._connect() as conn:
        row = conn.execute("SELECT * FROM books_tally_staff_sessions WHERE token_hash = ? AND company_id = ?", (thash, company_id)).fetchone()
        if not row:
            return None
        if datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
            return None
        return dict(row)


def authorize_staff_action(role: str, action: str) -> Tuple[bool, str]:
    r_up = str(role or "OWNER").upper()
    if action in RBAC_FORBIDDEN_BY_ROLE.get(r_up, set()):
        return False, f"RBAC Permission Denied: role '{r_up}' cannot perform '{action}'"
    return True, "ALLOWED"


def build_whatsapp_share_payload(
    store: AccountingStore,
    company_id: str,
    doc_type: str,
    doc_id: str,
    phone: str = "",
    language: str = "en",
) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    dtype = str(doc_type or "INVOICE").upper().strip()
    with store._connect() as conn:
        comp = conn.execute("SELECT name FROM companies WHERE company_id = ?", (company_id,)).fetchone()
        cname = comp["name"] if comp else company_id
        msg = f"Document from {cname} ({dtype} #{doc_id})"
        if dtype == "INVOICE":
            v = conn.execute("SELECT voucher_no, voucher_date, total_amount, narration FROM vouchers WHERE company_id = ? AND (voucher_id = ? OR voucher_no = ?)", (company_id, doc_id, doc_id)).fetchone()
            if v:
                msg = f"*{cname}*\nTax Invoice: *{v['voucher_no']}*\nDate: {v['voucher_date']}\nTotal Amount: Rs.{v['total_amount']}\nThank you for your business!"
        elif dtype == "CHALLAN":
            o = conn.execute("SELECT doc_no, doc_date, party_name, total_amount FROM books_tally_orders WHERE company_id = ? AND (order_id = ? OR doc_no = ?)", (company_id, doc_id, doc_id)).fetchone()
            if o:
                msg = f"*{cname}* Delivery Challan\nDoc: *{o['doc_no']}* | Party: {o['party_name']}\nDate: {o['doc_date']} | Value: Rs.{o['total_amount']}"
        elif dtype == "PAYSLIP":
            msg = f"*{cname}* Salary Payslip ready for Employee *{doc_id}*. Please check BooksOS Payroll portal."
        elif dtype == "RECEIPT":
            msg = f"*{cname}* Payment Receipt Confirmation #{doc_id}. Thank you!"
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    if len(digits) == 10:
        digits = "91" + digits
    encoded = urllib.parse.quote(msg)
    wa_url = f"https://wa.me/{digits}?text={encoded}" if digits else f"https://wa.me/?text={encoded}"
    return {"company_name": cname, "doc_type": dtype, "doc_id": doc_id, "language": language, "message": msg, "wa_me_url": wa_url}


def list_godowns(store: AccountingStore, company_id: str) -> List[Dict[str, Any]]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM books_tally_godowns WHERE company_id = ? ORDER BY is_default DESC, name", (company_id,)).fetchall()]


def list_price_levels(store: AccountingStore, company_id: str) -> List[Dict[str, Any]]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM books_tally_price_levels WHERE company_id = ? ORDER BY level_name, item_name", (company_id,)).fetchall()]


def list_budgets(store: AccountingStore, company_id: str) -> List[Dict[str, Any]]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM books_tally_budgets WHERE company_id = ? ORDER BY created_at DESC", (company_id,)).fetchall()]
        lines_by_bid: Dict[str, List[Dict[str, Any]]] = {}
        for lr in conn.execute("SELECT * FROM books_tally_budget_lines WHERE company_id = ?", (company_id,)).fetchall():
            lines_by_bid.setdefault(lr["budget_id"], []).append(dict(lr))
        for b in rows:
            b["lines"] = lines_by_bid.get(b["budget_id"], [])
        return rows


def list_employees(store: AccountingStore, company_id: str) -> List[Dict[str, Any]]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM books_tally_employees WHERE company_id = ? ORDER BY emp_code", (company_id,)).fetchall()]


def get_cheque_print_dto(store: AccountingStore, company_id: str, bank_ledger: str, cheque_no: int) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        comp = conn.execute("SELECT name FROM companies WHERE company_id = ?", (company_id,)).fetchone()
        chq = conn.execute(
            "SELECT * FROM books_tally_cheque_register WHERE company_id = ? AND bank_ledger = ? AND cheque_no = ?",
            (company_id, bank_ledger, int(cheque_no)),
        ).fetchone()
        if not chq:
            raise AccountingError(f"Cheque #{cheque_no} not found for {bank_ledger}")
        return {"company_name": comp["name"] if comp else company_id, "cheque": dict(chq)}


def get_payslip_dto(store: AccountingStore, company_id: str, run_id: str, emp_code: str) -> Dict[str, Any]:
    runs = get_payroll_runs(store, company_id, run_id=run_id)
    if not runs:
        raise AccountingError(f"Payroll run not found: {run_id}")
    r = runs[0]
    code_up = emp_code.upper().strip()
    slip = next((p for p in r["payslips"] if p["emp_code"] == code_up), None)
    if not slip:
        raise AccountingError(f"Employee {code_up} not in payroll run {run_id}")
    with store._connect() as conn:
        comp = conn.execute("SELECT name, gstin FROM companies WHERE company_id = ?", (company_id,)).fetchone()
        emp = conn.execute("SELECT * FROM books_tally_employees WHERE company_id = ? AND emp_code = ?", (company_id, code_up)).fetchone()
    return {
        "company": dict(comp) if comp else {"name": company_id, "gstin": ""},
        "month_yyyy_mm": r["month_yyyy_mm"],
        "run_id": run_id,
        "employee": dict(emp) if emp else {},
        "payslip": slip,
    }


def update_staff_user(store: AccountingStore, company_id: str, user_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        row = conn.execute("SELECT * FROM books_tally_users WHERE company_id = ? AND user_id = ?", (company_id, user_id)).fetchone()
        if not row:
            raise AccountingError(f"Staff user not found: {user_id}")
        role = str(payload.get("role") or row["role"]).upper().strip()
        if role not in VALID_RBAC_ROLES:
            raise AccountingError(f"Role must be one of {sorted(VALID_RBAC_ROLES)}")
        active = int(bool(payload.get("is_active", bool(row["is_active"]))))
        conn.execute(
            "UPDATE books_tally_users SET role = ?, is_active = ? WHERE company_id = ? AND user_id = ?",
            (role, active, company_id, user_id),
        )
        return dict(conn.execute("SELECT user_id, company_id, username, email, role, is_active, created_at FROM books_tally_users WHERE company_id = ? AND user_id = ?", (company_id, user_id)).fetchone())


def seed_tally_pro_sample_data(store: AccountingStore, company_id: str) -> Dict[str, Any]:
    """One-click realistic MSME Indian TallyPrime sample workspace populator (idempotent)."""
    ensure_company_tally_defaults(store, company_id)
    with store._connect() as conn:
        existing_bom = conn.execute(
            "SELECT bom_id FROM books_tally_boms WHERE company_id = ? AND bom_name = ?",
            (company_id, "Standard Saree Packing"),
        ).fetchone()
        existing_chq = conn.execute(
            "SELECT 1 FROM books_tally_cheque_register WHERE company_id = ? AND bank_ledger = ? AND cheque_no = 100501",
            (company_id, "HDFC Bank Current A/c"),
        ).fetchone()
    if existing_bom and existing_chq:
        return {
            "seeded": True,
            "already_seeded": True,
            "company_id": company_id,
            "bom_id": existing_bom["bom_id"],
        }
    upsert_godown(store, company_id, "Surat Factory Godown", "Main Location", "GIDC Sachin, Surat")
    from engine.accounting_commercial import upsert_stock_item
    upsert_stock_item(store, company_id, name="Raw Grey Cotton Yarn", stock_group="Raw Materials", base_unit="Kg", hsn_code="5205", gst_rate=5, opening_qty=500, opening_value=100000, purchase_rate=200, selling_rate=240, godown="Main Location")
    upsert_stock_item(store, company_id, name="Surat Banarasi Saree Box", stock_group="Finished Goods", base_unit="Nos", hsn_code="5407", gst_rate=5, opening_qty=40, opening_value=48000, purchase_rate=1200, selling_rate=1850, godown="Surat Factory Godown")
    upsert_batch(store, company_id, {"item_name": "Raw Grey Cotton Yarn", "godown": "Main Location", "batch_no": "BATCH-GY-26A", "mfg_date": "2026-09-01", "expiry_date": (date.today() + timedelta(days=14)).isoformat(), "opening_qty": 200, "cost_rate": 200, "mrp": 250})
    upsert_price_level(store, company_id, {"level_name": "Wholesale", "item_name": "Surat Banarasi Saree Box", "from_qty": 10, "to_qty": 999, "rate": 1650, "discount_pct": 5})
    bom = create_bom(store, company_id, {"bom_name": "Standard Saree Packing", "finished_item_name": "Surat Banarasi Saree Box", "finished_qty": 1, "finished_unit": "Nos", "components": [{"component_item": "Raw Grey Cotton Yarn", "qty_per_unit": 2.5, "unit": "Kg", "godown": "Main Location"}]})
    mfg = post_manufacturing_journal(store, company_id, bom["bom_id"], date.today().isoformat(), 10, target_godown="Surat Factory Godown", batch_no="FG-BATCH-01", additional_costs=[{"ledger_name": "Factory Labour", "amount": 1500}])
    so = create_inventory_order(store, company_id, {"order_type": "SALES_ORDER", "doc_no": "SO-26-101", "doc_date": date.today().isoformat(), "party_name": "Patel Silk Emporium", "items": [{"item_name": "Surat Banarasi Saree Box", "qty": 5, "rate": 1850, "gst_rate": 5, "hsn_code": "5407"}]}, actor="seed")
    post_voucher_pro(store, company_id, "RECEIPT", date.today().isoformat(), [{"ledger_name": "HDFC Bank Current A/c", "dr_cr": "DR", "amount": "50000.00"}, {"ledger_name": "Patel Silk Emporium", "dr_cr": "CR", "amount": "50000.00"}], voucher_no="REC-BRS-01", narration="NEFT Receipt from Patel Silk")
    post_voucher_with_tds(store, company_id, {"party_ledger": "Mehta & Shah Chartered Associates", "expense_ledger": "Audit & Legal Fees", "gross_amount": 50000, "section_code": "194J_PROF", "voucher_no": "TDS-SAMPLE-01"})
    create_cost_centre(store, company_id, "Departments", "Textile Weaving Unit")
    create_budget(store, company_id, "FY26 Marketing & Travel", "2026-04-01", "2027-03-31", [{"target_type": "GROUP", "target_name": "Indirect Expenses", "amount": 250000}])
    if not existing_chq:
        create_cheque_book(store, company_id, "HDFC Bank Current A/c", 100501, 100510, "HDFC Current Series")
    upsert_employee(store, company_id, {"emp_code": "EMP001", "full_name": "Rameshbhai Solanki", "department": "Production", "designation": "Master Weaver", "basic_pay": 14000, "hra": 3000, "conveyance": 1500, "pf_applicable": True, "esi_applicable": True})
    upsert_employee(store, company_id, {"emp_code": "EMP002", "full_name": "Priyaiben Desai", "department": "Accounts", "designation": "Senior Accountant", "basic_pay": 28000, "hra": 8000, "conveyance": 2000, "pf_applicable": True, "esi_applicable": False, "tds_monthly": 1500})
    pay_run = compute_and_run_payroll(store, company_id, date.today().strftime("%Y-%m"), actor="seed")
    return {"seeded": True, "company_id": company_id, "bom_id": bom["bom_id"], "mfg_voucher": mfg["voucher_id"], "sales_order": so["order_id"], "payroll_run": pay_run["run_id"]}
