"""
Tests for Phase B AlgoMigrate Universal Software Importer (XLSX, CSV, Vyapar,
Zoho Books, QuickBooks IIF, Bank Statements) & 1-Line Natural AI Entry Parser.
"""

import base64
import io
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.accounting import AccountingStore
from engine.accounting_migrator import (
    commit_universal_migration,
    parse_natural_voucher_entry,
    parse_xlsx_bytes,
    preview_universal_migration,
)


def _make_sample_xlsx(rows):
    """Build a valid minimal XLSX zip archive in memory for testing pure-stdlib parser."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"></Types>')
        row_xml = []
        for r_idx, row in enumerate(rows, start=1):
            cells = []
            for c_idx, val in enumerate(row):
                col_letter = chr(ord("A") + c_idx)
                cells.append(f'<c r="{col_letter}{r_idx}" t="inlineStr"><is><t>{val}</t></is></c>')
            row_xml.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
        sheet_xml = f'<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{"".join(row_xml)}</sheetData></worksheet>'
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()


def test_pure_stdlib_xlsx_vyapar_migration_and_parity(tmp_path):
    xlsx_bytes = _make_sample_xlsx(
        [
            ["Invoice No", "Invoice Date", "Party Name", "GSTIN", "Transaction Type", "Taxable", "Tax Amount", "Total Amount", "Item Name", "HSN"],
            ["VY-101", "2026-11-20", "Surat Fashion Hub", "24AABCS7721Q1Z2", "Sale", "20000.00", "1000.00", "21000.00", "Dola Silk 60G", "5407"],
            ["VY-102", "2026-11-21", "Kothari Mill", "24AABCK1122D1Z9", "Purchase", "10000.00", "500.00", "10500.00", "Grey Yarn", "5402"],
        ]
    )
    headers, records = parse_xlsx_bytes(xlsx_bytes)
    assert "Party Name" in headers
    assert len(records) == 2

    store = AccountingStore(db_path=tmp_path / "xlsx_mig.db")
    res = commit_universal_migration(store, "demo_xlsx_01", filename="vyapar_export.xlsx", raw_bytes=xlsx_bytes)
    assert res["status"] == "MIGRATION_COMMITTED"
    assert res["imported_vouchers"] == 2
    assert res["imported_stock_items"] == 2
    assert res["trial_balance_parity"]["is_balanced"] is True


def test_bank_statement_and_quickbooks_iif_migration(tmp_path):
    bank_csv = """Date,Narration,Withdrawal,Deposit
2026-11-22,NEFT To Navkar Dyeing Mills,45000.00,0.00
2026-11-23,RTGS From Mahalaxmi Saree,0.00,85000.00
"""
    prev = preview_universal_migration(filename="hdfc.csv", raw_text=bank_csv)
    assert prev["detected_source"] == "BANK_STATEMENT"
    assert prev["summary"]["vouchers_count"] == 2

    store = AccountingStore(db_path=tmp_path / "bank.db")
    comm = commit_universal_migration(store, "demo_bank_01", filename="hdfc.csv", raw_text=bank_csv)
    assert comm["imported_vouchers"] == 2
    assert comm["trial_balance_parity"]["is_balanced"] is True

    qb_iif = "\n".join(
        [
            "!TRNS\tTRNSTYPE\tDATE\tACCNT\tAMOUNT",
            "!SPL\tTRNSTYPE\tDATE\tACCNT\tAMOUNT",
            "!ENDTRNS",
            "TRNS\tINVOICE\t2026-11-20\tAccounts Receivable\t15000.00",
            "SPL\tINVOICE\t2026-11-20\tSales GST\t-15000.00",
            "ENDTRNS",
        ]
    )
    qb_prev = preview_universal_migration(filename="qb.iif", raw_text=qb_iif)
    assert qb_prev["detected_source"] == "QUICKBOOKS_IIF"
    assert qb_prev["summary"]["vouchers_count"] == 1


def test_natural_language_1line_voucher_parser():
    sales = parse_natural_voucher_entry("Sold 100 mtr Dola Silk to Mahalaxmi Saree @ 450 5% GST")
    assert sales["voucher_type"] == "SALES"
    assert sales["total_amount"] == "47250.00"
    assert any(e["ledger_name"] == "CGST Output" and e["amount"] == "1125.00" for e in sales["entries"])

    pay = parse_natural_voucher_entry("Paid 25000 to Navkar Dyeing via HDFC Bank ref NDM/045")
    assert pay["voucher_type"] == "PAYMENT"
    assert pay["bill_ref"] == "NDM/045"
    assert pay["total_amount"] == "25000.00"

    rcpt = parse_natural_voucher_entry("Received 50000 from Dadar Silk cheque PDC")
    assert rcpt["voucher_type"] == "RECEIPT"
    assert rcpt["is_pdc"] is True


def test_migration_and_natural_entry_api_routes(tmp_path, monkeypatch):
    import engine.accounting_routes as accounting_routes

    monkeypatch.setattr(accounting_routes, "accounting_store", AccountingStore(db_path=tmp_path / "mig_api.db"))

    from fastapi.testclient import TestClient
    from engine.main import app

    zoho_csv = """Invoice Number,Invoice Date,Customer Name,SubTotal,Tax Amount,Total Amount
INV-801,2026-11-24,Surat Retail,10000.00,1800.00,11800.00
"""
    with TestClient(app) as client:
        nat = client.post(
            "/api/v1/accounting/natural-entry/parse",
            json={"sentence": "Bought 200 kg Yarn from Navkar Dyeing @ 150 5% GST"},
        )
        assert nat.status_code == 200
        assert nat.json()["voucher_type"] == "PURCHASE"
        assert nat.json()["total_amount"] == "31500.00"

        prev = client.post(
            "/api/v1/accounting/migrate/preview",
            json={"filename": "zoho.csv", "raw_text": zoho_csv},
        )
        assert prev.status_code == 200
        assert prev.json()["detected_source"] == "ZOHO_BOOKS"

        comm = client.post(
            "/api/v1/accounting/companies/demo_mig_api/migrate/commit",
            json={"filename": "zoho.csv", "raw_text": zoho_csv},
        )
        assert comm.status_code == 200
        assert comm.json()["trial_balance_parity"]["is_balanced"] is True
