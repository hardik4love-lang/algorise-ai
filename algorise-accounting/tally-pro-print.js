/* Algorise BooksOS TallyPro — A4 Print Templates (Reports, CTS-2010 Cheques, Payslips, Challans/Orders) */
(function () {
  "use strict";

  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function inr(v) {
    const n = Number(v || 0);
    return "₹" + n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function numberToWords(num) {
    const n = Math.floor(Number(num || 0));
    if (!n) return "Zero Rupees Only";
    const ones = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten",
      "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"];
    const tens = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"];
    function twoDigits(k) {
      if (k < 20) return ones[k];
      return tens[Math.floor(k / 10)] + (k % 10 ? " " + ones[k % 10] : "");
    }
    function seg(k) {
      let out = "";
      if (Math.floor(k / 100) > 0) out += ones[Math.floor(k / 100)] + " Hundred ";
      if (k % 100 > 0) out += twoDigits(k % 100);
      return out.trim();
    }
    const cr = Math.floor(n / 10000000);
    const lk = Math.floor((n % 10000000) / 100000);
    const th = Math.floor((n % 100000) / 1000);
    const rm = n % 1000;
    const parts = [];
    if (cr) parts.push(seg(cr) + " Crore");
    if (lk) parts.push(seg(lk) + " Lakh");
    if (th) parts.push(seg(th) + " Thousand");
    if (rm) parts.push(seg(rm));
    return parts.join(" ") + " Rupees Only";
  }

  function openSheet(heading, bodyHtml) {
    const dlg = document.getElementById("printSheetDialog");
    const hdr = document.getElementById("printDialogHeading");
    const box = document.getElementById("printSheetContent");
    if (!dlg || !box) return;
    dlg.classList.remove("studio-dialog");
    if (hdr) hdr.textContent = heading;
    box.innerHTML = `<div class="a4-sheet tabular-nums" style="font-family:Inter,system-ui,sans-serif;background:#FFFFFF;color:#0F172A;padding:18px 22px;">${bodyHtml}</div>`;
    if (!dlg.open) dlg.showModal();
  }

  window.BooksProPrint = {
    openReportSheet(companyName, title, subtitle, innerHtml) {
      const html = `
        <div style="display:flex;justify-content:space-between;align-items:flex-start;border-bottom:2px solid #0f172a;padding-bottom:10px;margin-bottom:14px;">
          <div>
            <div style="font-size:17px;font-weight:800;">${esc(companyName || "Enterprise Books")}</div>
            <div style="font-size:12px;color:#475569;">${esc(subtitle || "")}</div>
          </div>
          <div style="text-align:right;">
            <div style="font-size:14px;font-weight:700;color:#1d4ed8;">${esc(title)}</div>
            <div style="font-size:11px;color:#64748b;">Printed: ${new Date().toISOString().slice(0, 10)}</div>
          </div>
        </div>
        ${innerHtml}
      `;
      openSheet(title, html);
    },

    openChequeSheet(dto) {
      const c = dto.cheque || {};
      const dt = (c.cheque_date || new Date().toISOString().slice(0, 10)).replace(/-/g, "");
      const formattedDt = dt.length === 8 ? `${dt.slice(6, 8)}-${dt.slice(4, 6)}-${dt.slice(0, 4)}` : esc(c.cheque_date || "");
      const html = `
        <div style="border:2px dashed #334155;border-radius:8px;padding:18px 22px;background:#fefce8;max-width:740px;margin:8px auto;">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px;">
            <div>
              <div style="font-size:13px;font-weight:700;">${esc(c.bank_ledger || "Bank Account")}</div>
              <div style="font-size:11px;color:#64748b;">CTS-2010 Cheque Leaf #${esc(c.cheque_no)} · A/C PAYEE ONLY</div>
            </div>
            <div style="border:1px solid #0f172a;padding:4px 10px;font-family:monospace;font-size:13px;letter-spacing:2px;background:#fff;">${esc(formattedDt)}</div>
          </div>
          <div style="margin-bottom:12px;font-size:13px;border-bottom:1px solid #94a3b8;padding-bottom:6px;">
            <strong>Pay:</strong> <span style="margin-left:8px;font-weight:700;font-size:14px;">${esc(c.payee_name || "________________________________")}</span>
          </div>
          <div style="display:grid;grid-template-columns:1fr auto;gap:14px;align-items:center;margin-bottom:20px;">
            <div style="font-size:12.5px;border-bottom:1px solid #94a3b8;padding-bottom:6px;">
              <strong>Rupees:</strong> ${esc(numberToWords(c.amount))}
            </div>
            <div style="border:1.5px solid #0f172a;padding:6px 14px;font-weight:800;font-size:15px;font-family:monospace;background:#fff;">
              ${inr(c.amount)}
            </div>
          </div>
          <div style="display:flex;justify-content:space-between;align-items:flex-end;margin-top:26px;">
            <div style="font-family:monospace;font-size:12px;letter-spacing:2px;color:#475569;">⑈${String(c.cheque_no || "").padStart(6, "0")}⑈ 400024001⑆ 000012⑈ 31</div>
            <div style="text-align:right;font-size:11px;">
              <div style="font-weight:700;">For ${esc(dto.company_name || "Authorized Signatory")}</div>
              <div style="margin-top:24px;border-top:1px solid #64748b;padding-top:3px;">Authorised Signatory</div>
            </div>
          </div>
        </div>
      `;
      openSheet(`Cheque #${c.cheque_no || ""} Preview`, html);
    },

    openPayslipSheet(dto) {
      const comp = dto.company || {};
      const emp = dto.employee || {};
      const p = dto.payslip || {};
      const html = `
        <div style="border:1.5px solid #0f172a;border-radius:6px;padding:18px;max-width:760px;margin:0 auto;">
          <div style="display:flex;justify-content:space-between;border-bottom:2px solid #0f172a;padding-bottom:8px;margin-bottom:12px;">
            <div>
              <div style="font-size:16px;font-weight:800;">${esc(comp.name || "Company")}</div>
              <div style="font-size:11px;color:#475569;">Salary Payslip — Month ${esc(dto.month_yyyy_mm)}</div>
            </div>
            <div style="text-align:right;font-size:11px;">
              <div><strong>Emp Code:</strong> ${esc(p.emp_code)}</div>
              <div><strong>UAN:</strong> ${esc(emp.uan || "N/A")} · <strong>ESIC:</strong> ${esc(emp.esic_no || "N/A")}</div>
            </div>
          </div>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;font-size:12px;margin-bottom:12px;background:#f8fafc;padding:8px 10px;border-radius:4px;">
            <div><strong>Name:</strong> ${esc(p.full_name)}</div>
            <div><strong>Department:</strong> ${esc(p.department)} (${esc(emp.designation || "Staff")})</div>
            <div><strong>Paid Days:</strong> ${esc(p.paid_days)} / ${esc(p.calendar_days)}</div>
            <div><strong>Bank A/C:</strong> ${esc(emp.bank_account || "—")} (${esc(emp.ifsc || "—")})</div>
          </div>
          <table style="width:100%;border-collapse:collapse;font-size:12px;margin-bottom:12px;">
            <thead><tr style="background:#e2e8f0;"><th style="padding:6px;border:1px solid #cbd5e1;text-align:left;">Earnings</th><th style="padding:6px;border:1px solid #cbd5e1;text-align:right;">Amount</th><th style="padding:6px;border:1px solid #cbd5e1;text-align:left;">Deductions</th><th style="padding:6px;border:1px solid #cbd5e1;text-align:right;">Amount</th></tr></thead>
            <tbody>
              <tr><td style="padding:5px;border:1px solid #cbd5e1;">Basic Salary</td><td style="padding:5px;border:1px solid #cbd5e1;text-align:right;">${inr(p.basic)}</td><td style="padding:5px;border:1px solid #cbd5e1;">EPF Employee (12%)</td><td style="padding:5px;border:1px solid #cbd5e1;text-align:right;">${inr(p.epf_ee)}</td></tr>
              <tr><td style="padding:5px;border:1px solid #cbd5e1;">HRA</td><td style="padding:5px;border:1px solid #cbd5e1;text-align:right;">${inr(p.hra)}</td><td style="padding:5px;border:1px solid #cbd5e1;">ESI Employee (0.75%)</td><td style="padding:5px;border:1px solid #cbd5e1;text-align:right;">${inr(p.esi_ee)}</td></tr>
              <tr><td style="padding:5px;border:1px solid #cbd5e1;">Conveyance</td><td style="padding:5px;border:1px solid #cbd5e1;text-align:right;">${inr(p.conveyance)}</td><td style="padding:5px;border:1px solid #cbd5e1;">Professional Tax (PT)</td><td style="padding:5px;border:1px solid #cbd5e1;text-align:right;">${inr(p.pt)}</td></tr>
              <tr><td style="padding:5px;border:1px solid #cbd5e1;">Special Allowance</td><td style="padding:5px;border:1px solid #cbd5e1;text-align:right;">${inr(p.special_allowance)}</td><td style="padding:5px;border:1px solid #cbd5e1;">Income Tax (TDS 192)</td><td style="padding:5px;border:1px solid #cbd5e1;text-align:right;">${inr(p.tds)}</td></tr>
              <tr style="font-weight:700;background:#f8fafc;"><td style="padding:6px;border:1px solid #cbd5e1;">Gross Earnings</td><td style="padding:6px;border:1px solid #cbd5e1;text-align:right;">${inr(p.gross)}</td><td style="padding:6px;border:1px solid #cbd5e1;">Net Salary Payable</td><td style="padding:6px;border:1px solid #cbd5e1;text-align:right;color:#15803d;font-size:13px;">${inr(p.net_payable)}</td></tr>
            </tbody>
          </table>
          <div style="font-size:11px;color:#475569;"><strong>In Words:</strong> ${esc(numberToWords(p.net_payable))} · Employer Statutory Contributions: EPF ${inr(p.epf_er)} · EPS ${inr(p.eps_er)} · ESI ${inr(p.esi_er)}</div>
        </div>
      `;
      openSheet(`Payslip — ${p.emp_code} (${dto.month_yyyy_mm})`, html);
    },

    openOrderSheet(companyName, ord) {
      const rows = (ord.items || []).map((i, idx) => `
        <tr>
          <td style="padding:5px;border:1px solid #cbd5e1;">${idx + 1}</td>
          <td style="padding:5px;border:1px solid #cbd5e1;">${esc(i.item_name)} <span style="font-size:10px;color:#64748b;">(${esc(i.godown || "Main")})</span></td>
          <td style="padding:5px;border:1px solid #cbd5e1;">${esc(i.hsn_code || "—")}</td>
          <td style="padding:5px;border:1px solid #cbd5e1;text-align:right;">${esc(i.ordered_qty)} ${esc(i.unit)}</td>
          <td style="padding:5px;border:1px solid #cbd5e1;text-align:right;">${inr(i.rate)}</td>
          <td style="padding:5px;border:1px solid #cbd5e1;text-align:right;">${esc(i.gst_rate)}%</td>
          <td style="padding:5px;border:1px solid #cbd5e1;text-align:right;font-weight:600;">${inr(i.line_total)}</td>
        </tr>
      `).join("");
      const html = `
        <div style="border:1.5px solid #0f172a;padding:18px;border-radius:6px;">
          <div style="display:flex;justify-content:space-between;border-bottom:2px solid #0f172a;padding-bottom:8px;margin-bottom:12px;">
            <div><div style="font-size:16px;font-weight:800;">${esc(companyName)}</div><div style="font-size:12px;color:#475569;">Party: ${esc(ord.party_name)} ${ord.party_gstin ? `(${esc(ord.party_gstin)})` : ""}</div></div>
            <div style="text-align:right;"><div style="font-size:14px;font-weight:700;color:#1d4ed8;">${esc(ord.order_type.replace(/_/g, " "))}</div><div style="font-size:12px;">No: <strong>${esc(ord.doc_no)}</strong> · Date: ${esc(ord.doc_date)}</div></div>
          </div>
          <table style="width:100%;border-collapse:collapse;font-size:12px;margin-bottom:12px;">
            <thead><tr style="background:#f1f5f9;"><th style="padding:6px;border:1px solid #cbd5e1;">#</th><th style="padding:6px;border:1px solid #cbd5e1;text-align:left;">Item &amp; Godown</th><th style="padding:6px;border:1px solid #cbd5e1;">HSN</th><th style="padding:6px;border:1px solid #cbd5e1;text-align:right;">Qty</th><th style="padding:6px;border:1px solid #cbd5e1;text-align:right;">Rate</th><th style="padding:6px;border:1px solid #cbd5e1;text-align:right;">GST%</th><th style="padding:6px;border:1px solid #cbd5e1;text-align:right;">Line Total</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
          <div style="text-align:right;font-size:14px;font-weight:800;">Total Value: ${inr(ord.total_amount)}</div>
        </div>
      `;
      openSheet(`${ord.order_type} #${ord.doc_no}`, html);
    },
  };
})();
