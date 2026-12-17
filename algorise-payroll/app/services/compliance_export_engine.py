"""
Algorise PayHR - Compliance & Accounting Export Engine
Generates official file formats for:
1. EPFO ECR Text File (#~# delimited official format)
2. ESIC Monthly Contribution CSV
3. Bank Bulk Transfer Files (HDFC CMS, ICICI Bank, SBI)
4. Tally ERP9 / TallyPrime XML Payroll Accounting Vouchers
"""

from typing import List, Dict, Any
import io
import re


class ComplianceExportEngine:
    """
    Exports payroll outputs directly into portal-ready government and banking formats.
    """

    @staticmethod
    def _sanitize_epfo_name(raw_name: str) -> str:
        """EPFO ECR allows only alphabets, spaces, and periods (max 80 chars)."""
        cleaned = re.sub(r"[^A-Za-z. ]+", " ", str(raw_name or ""))
        return re.sub(r"\s+", " ", cleaned).strip()[:80]

    @staticmethod
    def generate_epfo_ecr_txt(records: List[Dict[str, Any]], strict_uan: bool = False) -> str:
        """
        Generates official EPFO ECR 2.0 (Electronic Challan-cum-Return) text file.
        Field Delimiter: #~# (No header, no trailing empty line).
        """
        lines = []
        for r in records:
            uan = re.sub(r"\D+", "", str(r.get("uan", "")).strip())
            if strict_uan and len(uan) != 12:
                raise ValueError(f"Invalid 12-digit UAN for member: {r.get('name', 'Unknown')}")
            name = ComplianceExportEngine._sanitize_epfo_name(r.get("name", ""))
            gross = max(0, int(round(r.get("gross_wages", 0))))
            epf_w = max(0, int(round(r.get("epf_wages", 0))))
            eps_w = max(0, int(round(r.get("eps_wages", 0))))
            edli_w = max(0, int(round(r.get("edli_wages", 0))))
            ee_pf = max(0, int(round(r.get("ee_pf", 0))))
            er_eps = max(0, int(round(r.get("er_eps", 0))))
            er_pf = max(0, int(round(r.get("er_pf", 0))))
            ncp_days = max(0, min(31, int(round(r.get("lop_days", 0)))))
            refund = max(0, int(round(r.get("refund_of_advances", 0))))

            line = f"{uan}#~#{name}#~#{gross}#~#{epf_w}#~#{eps_w}#~#{edli_w}#~#{ee_pf}#~#{er_eps}#~#{er_pf}#~#{ncp_days}#~#{refund}"
            lines.append(line)

        return "\n".join(lines)

    @staticmethod
    def generate_esic_monthly_csv(records: List[Dict[str, Any]]) -> str:
        """
        Generates official ESIC monthly contribution portal upload CSV.
        Enforces ESIC rule: Last Working Day MUST be blank when Reason Code is 0 or 1.
        """
        lines = ["IP Number,IP Name,No of Days,Total Monthly Wages,Reason Code,Last Working Day"]
        for r in records:
            ip_num = str(r.get("esic_number", "")).strip()
            name = ComplianceExportEngine._sanitize_epfo_name(r.get("name", ""))[:50]
            days = max(0, min(31, int(round(r.get("payable_days", 30)))))
            wages = max(0, int(round(r.get("gross_wages", 0))))
            reason = str(r.get("reason_code", "0")).strip()
            # ESIC portal rejects batches if Last Working Day is populated for active/on-leave workers (0 or 1)
            last_day = "" if reason in {"0", "1", "7", "8", "9", "11", "12", "13"} else str(r.get("last_working_day", "")).strip()

            lines.append(f'"{ip_num}","{name}",{days},{wages},{reason},"{last_day}"')

        return "\n".join(lines)

    @staticmethod
    def generate_bank_salary_file(records: List[Dict[str, Any]], bank: str = "HDFC") -> str:
        """
        Generates HDFC CMS / ICICI / SBI Corporate Netbanking CSV payment file.
        HDFC Format: Beneficiary Account No,Amount,Beneficiary Name,IFSC,Customer Ref No
        """
        lines = ["Account Number,Amount,Beneficiary Name,IFSC,Transaction Ref"]
        for idx, r in enumerate(records, 1):
            acc = str(r.get("account_number", "")).strip()
            amt = f"{r.get('net_pay', 0):.2f}"
            name = str(r.get("name", "")).strip()
            ifsc = str(r.get("ifsc", "")).strip()
            ref = f"SAL-{idx:04d}"

            lines.append(f'"{acc}",{amt},"{name}","{ifsc}","{ref}"')

        return "\n".join(lines)

    @staticmethod
    def generate_tally_payroll_xml(records: List[Dict[str, Any]], voucher_date: str = "20261026") -> str:
        """
        Generates Tally XML payload for importing monthly salary journal vouchers.
        """
        total_salary = sum(r.get("net_pay", 0) for r in records)
        xml = f"""<ENVELOPE>
  <HEADER>
    <TALLYREQUEST>Import Data</TALLYREQUEST>
  </HEADER>
  <BODY>
    <IMPORTDATA>
      <REQUESTDESC>
        <REPORTNAME>Vouchers</REPORTNAME>
      </REQUESTDESC>
      <REQUESTDATA>
        <TALLYMESSAGE xmlns:UDF="TallyUDF">
          <VOUCHER VCHTYPE="Payroll" ACTION="Create">
            <DATE>{voucher_date}</DATE>
            <NARRATION>Algorise PeopleOS Monthly Automated Payroll Disbursement</NARRATION>
            <PARTYLEDGERNAME>Salary Payable</PARTYLEDGERNAME>
            <AMOUNT>-{total_salary:.2f}</AMOUNT>
          </VOUCHER>
        </TALLYMESSAGE>
      </REQUESTDATA>
    </IMPORTDATA>
  </BODY>
</ENVELOPE>"""
        return xml
