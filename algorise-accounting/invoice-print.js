/**
 * Algorise BooksOS — Commercial A4 GST Tax Invoice, 58mm/80mm Thermal POS, & Statement Renderer
 * Renders branded Tax Invoices (Logo, Address, Disc%, Extra Charges, Round-Off, Statutory HSN Summary,
 * Terms, Signature, UPI QR) and Thermal POS slips cleanly with 4 switchable themes.
 */
(function (root) {
  "use strict";

  let lastInvoicePayload = null;

  const INVOICE_THEMES = {
    classic: { accent: "#0F172A", titleColor: "#0F172A", softBg: "#F8FAFC", headBg: "#F1F5F9", border: "#CBD5E1" },
    vyapar: { accent: "#065F46", titleColor: "#047857", softBg: "#ECFDF5", headBg: "#D1FAE5", border: "#6EE7B7" },
    royal: { accent: "#1E3A8A", titleColor: "#1D4ED8", softBg: "#EFF6FF", headBg: "#DBEAFE", border: "#93C5FD" },
    tally: { accent: "#111827", titleColor: "#111827", softBg: "#FFFFFF", headBg: "#F3F4F6", border: "#9CA3AF" },
  };

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function inr(val) {
    return "₹" + Number(val || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function setPrintButtons(mode) {
    const b58 = document.getElementById("printToggleThermal58Btn");
    const b80 = document.getElementById("printToggleThermalBtn");
    const bA4 = document.getElementById("printToggleA4Btn");
    if (mode === "a4") {
      b58?.classList.remove("hidden");
      b80?.classList.remove("hidden");
      bA4?.classList.add("hidden");
    } else if (mode === "pos58") {
      b58?.classList.add("hidden");
      b80?.classList.remove("hidden");
      bA4?.classList.remove("hidden");
    } else if (mode === "pos80") {
      b58?.classList.remove("hidden");
      b80?.classList.add("hidden");
      bA4?.classList.remove("hidden");
    } else {
      b58?.classList.add("hidden");
      b80?.classList.add("hidden");
      bA4?.classList.add("hidden");
    }
  }

  function openTaxInvoiceModal(payload) {
    lastInvoicePayload = payload;
    const dlg = document.getElementById("printSheetDialog");
    const box = document.getElementById("printSheetContent");
    if (!dlg || !box) return;
    dlg.classList.remove("studio-dialog");
    setPrintButtons("a4");

    const seller = payload.seller || {};
    const buyer = payload.buyer || {};
    const bank = seller.bank_details || {};
    const totals = payload.totals || {};
    const theme = INVOICE_THEMES[seller.invoice_theme || bank.invoice_theme || "classic"] || INVOICE_THEMES.classic;
    const sellerAddr = seller.address || bank.address || "";
    const sellerPhone = seller.phone || bank.phone || "";
    const sellerEmail = seller.email || bank.email || "";
    const logoUrl = seller.logo_data_url || bank.logo_data_url || "";
    const signUrl = seller.signature_data_url || bank.signature_data_url || "";
    const termsText = seller.terms || bank.terms || "1. Goods once sold will not be taken back.\n2. Subject to local jurisdiction.";

    const items = payload.items || [];
    const hasAnyDisc = items.some((it) => Number(it.discount_pct || 0) > 0);
    const rows = items
      .map(
        (it, idx) => `<tr>
          <td style="padding:5px 6px;border:1px solid ${theme.border};text-align:center;">${idx + 1}</td>
          <td style="padding:5px 6px;border:1px solid ${theme.border};font-weight:600;">${esc(it.item_name)}</td>
          <td style="padding:5px 6px;border:1px solid ${theme.border};text-align:center;">${esc(it.hsn_code || "-")}</td>
          <td style="padding:5px 6px;border:1px solid ${theme.border};text-align:right;">${esc(it.qty)} ${esc(it.unit || "")}</td>
          <td style="padding:5px 6px;border:1px solid ${theme.border};text-align:right;">${inr(it.rate)}</td>
          ${hasAnyDisc ? `<td style="padding:5px 6px;border:1px solid ${theme.border};text-align:right;">${Number(it.discount_pct || 0) > 0 ? `${Number(it.discount_pct).toFixed(1)}%` : "—"}</td>` : ""}
          <td style="padding:5px 6px;border:1px solid ${theme.border};text-align:right;">${inr(it.taxable_value)}</td>
          <td style="padding:5px 6px;border:1px solid ${theme.border};text-align:right;">${esc(it.gst_rate)}%</td>
          <td style="padding:5px 6px;border:1px solid ${theme.border};text-align:right;font-weight:700;">${inr(it.line_total)}</td>
        </tr>`
      )
      .join("");

    // Group HSN GST tax summary table (Tally/BUSY Rule 46 standard)
    const hsnBuckets = {};
    let totalCgst = 0; let totalSgst = 0; let totalIgst = 0; let totalTaxable = 0;
    for (const it of items) {
      const hsn = it.hsn_code || "-";
      const rate = Number(it.gst_rate || 0);
      const k = `${hsn}|${rate}`;
      if (!hsnBuckets[k]) hsnBuckets[k] = { hsn, rate, taxable: 0, cgst: 0, sgst: 0, igst: 0 };
      const tv = Number(it.taxable_value || 0);
      const cg = Number(it.cgst || 0);
      const sg = Number(it.sgst || 0);
      const ig = Number(it.igst || 0);
      hsnBuckets[k].taxable += tv;
      hsnBuckets[k].cgst += cg;
      hsnBuckets[k].sgst += sg;
      hsnBuckets[k].igst += ig;
      totalTaxable += tv; totalCgst += cg; totalSgst += sg; totalIgst += ig;
    }
    const hsnRows = Object.values(hsnBuckets).map((h) => `
      <tr>
        <td style="padding:3px 6px;border:1px solid ${theme.border};">${esc(h.hsn)}</td>
        <td style="padding:3px 6px;border:1px solid ${theme.border};text-align:right;">${inr(h.taxable)}</td>
        <td style="padding:3px 6px;border:1px solid ${theme.border};text-align:right;">${h.rate}%</td>
        <td style="padding:3px 6px;border:1px solid ${theme.border};text-align:right;">${inr(h.cgst)}</td>
        <td style="padding:3px 6px;border:1px solid ${theme.border};text-align:right;">${inr(h.sgst)}</td>
        <td style="padding:3px 6px;border:1px solid ${theme.border};text-align:right;">${inr(h.igst)}</td>
        <td style="padding:3px 6px;border:1px solid ${theme.border};text-align:right;font-weight:700;">${inr(h.cgst + h.sgst + h.igst)}</td>
      </tr>
    `).join("");

    const bankHtml = bank.account_no
      ? `<div><strong>Bank:</strong> ${esc(bank.bank_name || "")} · <strong>A/C:</strong> ${esc(bank.account_no)} · <strong>IFSC:</strong> ${esc(bank.ifsc || "")}</div>`
      : `<div><strong>Payment Mode:</strong> Bank NEFT / UPI (${esc(seller.upi_vpa || "Configure in Company Settings")})</div>`;

    const irnHtml = payload.einvoice
      ? `<div style="margin-top:6px;padding:6px;border:1px solid ${theme.border};font-size:10px;background:${theme.softBg};">
           <strong>${payload.einvoice.status === "NIC_VERIFIED" ? "e-Invoice IRN" : "e-Invoice IRN (Sandbox Preview)"}:</strong> ${esc(payload.einvoice.irn)} · <strong>Ack:</strong> ${esc(payload.einvoice.ack_no)}
           ${payload.einvoice.ewb_no ? ` · <strong>E-Way Bill:</strong> ${esc(payload.einvoice.ewb_no)}` : ""}
         </div>`
      : "";

    const extraAmt = Number(totals.extra_charges || 0);
    const roundOffAmt = Number(totals.round_off || 0);

    box.innerHTML = `
      <div style="background:#FFFFFF;color:#0F172A;padding:22px 24px;font-family:system-ui,-apple-system,sans-serif;font-size:12px;line-height:1.4;">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:14px;border-bottom:2.5px solid ${theme.accent};padding-bottom:12px;">
          <div style="display:flex;gap:12px;align-items:flex-start;">
            ${logoUrl ? `<img src="${esc(logoUrl)}" alt="Logo" style="width:56px;height:56px;object-fit:contain;border:1px solid ${theme.border};border-radius:6px;background:#FFFFFF;" />` : ""}
            <div>
              <div style="font-size:18px;font-weight:800;color:${theme.accent};">${esc(seller.name || "Your Business Name")}</div>
              ${sellerAddr ? `<div style="font-size:11px;color:#334155;max-width:340px;">${esc(sellerAddr)}</div>` : ""}
              <div style="font-size:11px;color:#334155;">GSTIN: <strong>${esc(seller.gstin || "Unregistered")}</strong> · State: ${esc(seller.state_code || "24")}${sellerPhone ? ` · Ph: ${esc(sellerPhone)}` : ""}${sellerEmail ? ` · ${esc(sellerEmail)}` : ""}</div>
            </div>
          </div>
          <div style="text-align:right;flex:none;">
            <div style="font-size:16px;font-weight:800;letter-spacing:0.04em;color:${theme.titleColor};">${esc(payload.document_title || "TAX INVOICE")}</div>
            <div><strong>Invoice No:</strong> ${esc(payload.voucher_no)}</div>
            <div><strong>Date:</strong> ${esc(payload.voucher_date)}</div>
          </div>
        </div>

        <div style="display:flex;justify-content:space-between;margin-top:10px;padding:9px 10px;border:1px solid ${theme.border};background:${theme.softBg};border-radius:4px;">
          <div>
            <div style="font-size:10px;text-transform:uppercase;color:#475569;font-weight:700;">Billed To</div>
            <div style="font-size:13px;font-weight:700;">${esc(buyer.name || "Cash / Counter Party")}</div>
            <div style="font-size:11px;">GSTIN: ${esc(buyer.gstin || "Consumer / Unregistered")}${buyer.phone ? ` · Ph: ${esc(buyer.phone)}` : ""}</div>
          </div>
          <div style="text-align:right;">
            <div style="font-size:10px;text-transform:uppercase;color:#475569;font-weight:700;">Place of Supply</div>
            <div>State Code ${esc((buyer.gstin || "").slice(0, 2) || seller.state_code || "24")}</div>
          </div>
        </div>

        ${irnHtml}

        <table style="width:100%;border-collapse:collapse;margin-top:10px;font-size:11px;">
          <thead>
            <tr style="background:${theme.headBg};color:${theme.accent};">
              <th style="padding:6px;border:1px solid ${theme.border};">#</th>
              <th style="padding:6px;border:1px solid ${theme.border};text-align:left;">Description of Goods / Services</th>
              <th style="padding:6px;border:1px solid ${theme.border};">HSN/SAC</th>
              <th style="padding:6px;border:1px solid ${theme.border};text-align:right;">Qty</th>
              <th style="padding:6px;border:1px solid ${theme.border};text-align:right;">Rate</th>
              ${hasAnyDisc ? `<th style="padding:6px;border:1px solid ${theme.border};text-align:right;">Disc %</th>` : ""}
              <th style="padding:6px;border:1px solid ${theme.border};text-align:right;">Taxable</th>
              <th style="padding:6px;border:1px solid ${theme.border};text-align:right;">GST%</th>
              <th style="padding:6px;border:1px solid ${theme.border};text-align:right;">Total</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>

        ${hsnRows ? `
          <table style="width:100%;border-collapse:collapse;margin-top:8px;font-size:10px;">
            <thead>
              <tr style="background:${theme.softBg};color:#334155;">
                <th style="padding:3px 6px;border:1px solid ${theme.border};text-align:left;">HSN / SAC</th>
                <th style="padding:3px 6px;border:1px solid ${theme.border};text-align:right;">Taxable Value</th>
                <th style="padding:3px 6px;border:1px solid ${theme.border};text-align:right;">GST Rate</th>
                <th style="padding:3px 6px;border:1px solid ${theme.border};text-align:right;">CGST</th>
                <th style="padding:3px 6px;border:1px solid ${theme.border};text-align:right;">SGST</th>
                <th style="padding:3px 6px;border:1px solid ${theme.border};text-align:right;">IGST</th>
                <th style="padding:3px 6px;border:1px solid ${theme.border};text-align:right;">Total Tax</th>
              </tr>
            </thead>
            <tbody>${hsnRows}</tbody>
          </table>
        ` : ""}

        <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-top:12px;gap:16px;">
          <div style="flex:1;">
            <div style="font-size:11px;"><strong>Amount Chargeable (in words):</strong></div>
            <div style="font-weight:700;margin-bottom:8px;">${esc(totals.amount_in_words || "")}</div>
            <div style="font-size:11px;padding:8px;border:1px solid ${theme.border};background:${theme.softBg};">
              ${bankHtml}
              ${payload.upi_uri ? `<div style="margin-top:4px;"><strong>Pay Instant via UPI QR:</strong> Scan on GPay / PhonePe / Paytm</div>` : ""}
            </div>
            ${payload.upi_uri ? `<canvas id="invoiceQrCanvas" style="margin-top:8px;border:1px solid ${theme.border};"></canvas>` : ""}
          </div>
          <div style="width:248px;border:1px solid ${theme.border};padding:10px;font-size:11px;background:${theme.softBg};">
            <div style="display:flex;justify-content:space-between;padding:2px 0;"><span>Taxable Value</span><span>${inr(totals.taxable_value)}</span></div>
            ${Number(totals.cgst || 0) > 0 ? `<div style="display:flex;justify-content:space-between;padding:2px 0;"><span>CGST</span><span>${inr(totals.cgst)}</span></div>` : ""}
            ${Number(totals.sgst || 0) > 0 ? `<div style="display:flex;justify-content:space-between;padding:2px 0;"><span>SGST</span><span>${inr(totals.sgst)}</span></div>` : ""}
            ${Number(totals.igst || 0) > 0 ? `<div style="display:flex;justify-content:space-between;padding:2px 0;"><span>IGST</span><span>${inr(totals.igst)}</span></div>` : ""}
            ${extraAmt > 0 ? `<div style="display:flex;justify-content:space-between;padding:2px 0;"><span>${esc(totals.extra_charges_label || "Extra Charges")}</span><span>${inr(extraAmt)}</span></div>` : ""}
            ${roundOffAmt !== 0 ? `<div style="display:flex;justify-content:space-between;padding:2px 0;"><span>Round Off</span><span>${roundOffAmt > 0 ? "+" : ""}${inr(roundOffAmt)}</span></div>` : ""}
            <div style="display:flex;justify-content:space-between;padding:6px 0 2px;margin-top:4px;border-top:2px solid ${theme.accent};font-size:13.5px;font-weight:800;color:${theme.accent};">
              <span>Grand Total</span><span>${inr(totals.grand_total)}</span>
            </div>
          </div>
        </div>

        <div style="display:flex;justify-content:space-between;align-items:flex-end;margin-top:16px;padding-top:10px;border-top:1px solid ${theme.border};font-size:10px;color:#475569;gap:14px;">
          <div style="flex:1;white-space:pre-line;"><strong>Terms &amp; Conditions:</strong>\n${esc(termsText)}</div>
          <div style="text-align:right;font-weight:700;color:#0F172A;min-width:140px;">
            <div>For ${esc(seller.name || "")}</div>
            ${signUrl ? `<img src="${esc(signUrl)}" alt="Sign" style="height:40px;max-width:130px;object-fit:contain;margin:4px 0 2px auto;display:block;" />` : `<div style="height:30px;"></div>`}
            <div>Authorised Signatory</div>
          </div>
        </div>
      </div>
    `;

    if (!dlg.open) dlg.showModal();
    if (payload.upi_uri && root.BooksQR) {
      const c = document.getElementById("invoiceQrCanvas");
      if (c) {
        try { root.BooksQR.drawToCanvas(c, payload.upi_uri, 124); } catch (_qrErr) {}
      }
    }
  }

  function openPartyStatementModal(companyName, stmt) {
    const dlg = document.getElementById("printSheetDialog");
    const box = document.getElementById("printSheetContent");
    if (!dlg || !box) return;
    dlg.classList.remove("studio-dialog");
    setPrintButtons("none");

    const led = stmt.ledger || {};
    const rows = (stmt.transactions || [])
      .map(
        (t) => `<tr>
          <td style="padding:5px;border:1px solid #CBD5E1;">${esc(t.date)}</td>
          <td style="padding:5px;border:1px solid #CBD5E1;">${esc(t.voucher_type)}</td>
          <td style="padding:5px;border:1px solid #CBD5E1;">${esc(t.voucher_no)}</td>
          <td style="padding:5px;border:1px solid #CBD5E1;">${esc(t.narration || t.bill_ref || "-")}</td>
          <td style="padding:5px;border:1px solid #CBD5E1;text-align:right;">${Number(t.debit) > 0 ? inr(t.debit) : "-"}</td>
          <td style="padding:5px;border:1px solid #CBD5E1;text-align:right;">${Number(t.credit) > 0 ? inr(t.credit) : "-"}</td>
          <td style="padding:5px;border:1px solid #CBD5E1;text-align:right;font-weight:700;">${inr(t.running_balance)} ${esc(t.balance_side)}</td>
        </tr>`
      )
      .join("");

    box.innerHTML = `
      <div style="background:#FFFFFF;color:#0F172A;padding:24px;font-family:system-ui,-apple-system,sans-serif;font-size:12px;">
        <div style="border-bottom:2px solid #0F172A;padding-bottom:8px;margin-bottom:10px;display:flex;justify-content:space-between;">
          <div>
            <div style="font-size:16px;font-weight:800;">${esc(companyName)}</div>
            <div style="font-size:12px;">Ledger Account Statement: <strong>${esc(led.name)}</strong> (${esc(led.parent_group || "")})</div>
            ${led.gstin || led.phone ? `<div style="font-size:11px;color:#334155;">${led.gstin ? `GSTIN: ${esc(led.gstin)}` : ""}${led.phone ? ` · Ph: ${esc(led.phone)}` : ""}</div>` : ""}
          </div>
          <div style="text-align:right;">
            <div><strong>Opening:</strong> ${inr(stmt.opening_balance)} ${esc(stmt.opening_side)}</div>
            <div style="font-size:13px;font-weight:800;">Closing: ${inr(stmt.closing_balance)} ${esc(stmt.closing_side)}</div>
          </div>
        </div>
        <table style="width:100%;border-collapse:collapse;font-size:11px;">
          <thead>
            <tr style="background:#F1F5F9;">
              <th style="padding:5px;border:1px solid #CBD5E1;">Date</th>
              <th style="padding:5px;border:1px solid #CBD5E1;">Type</th>
              <th style="padding:5px;border:1px solid #CBD5E1;">Vch No</th>
              <th style="padding:5px;border:1px solid #CBD5E1;text-align:left;">Particulars</th>
              <th style="padding:5px;border:1px solid #CBD5E1;text-align:right;">Debit</th>
              <th style="padding:5px;border:1px solid #CBD5E1;text-align:right;">Credit</th>
              <th style="padding:5px;border:1px solid #CBD5E1;text-align:right;">Balance</th>
            </tr>
          </thead>
          <tbody>${rows || '<tr><td colspan="7" style="padding:10px;text-align:center;">No transactions recorded yet.</td></tr>'}</tbody>
        </table>
      </div>
    `;
    if (!dlg.open) dlg.showModal();
  }

  function openSubscriptionReceiptModal(ord, company) {
    const dlg = document.getElementById("printSheetDialog");
    const box = document.getElementById("printSheetContent");
    if (!dlg || !box || !ord) return;
    dlg.classList.remove("studio-dialog");
    setPrintButtons("none");
    const validTill = (ord.license_valid_until || "").slice(0, 10) || "365 Days from Activation";
    box.innerHTML = `
      <div style="background:#FFFFFF;color:#0F172A;padding:24px;font-family:Inter,system-ui,-apple-system,sans-serif;font-variant-numeric:tabular-nums;font-size:12px;line-height:1.45;">
        <div style="display:flex;justify-content:space-between;border-bottom:2px solid #0F172A;padding-bottom:12px;margin-bottom:14px;">
          <div>
            <div style="font-size:18px;font-weight:800;">ALGORISE BOOKSOS</div>
            <div style="font-size:11px;color:#475569;">Commercial GST SaaS Subscription Receipt</div>
          </div>
          <div style="text-align:right;">
            <div style="font-size:15px;font-weight:800;color:#059669;">PAID RECEIPT</div>
            <div><strong>Order ID:</strong> ${esc(ord.order_id)}</div>
            <div><strong>Activated:</strong> ${esc((ord.activated_at || ord.created_at || "").slice(0, 10))}</div>
          </div>
        </div>
        <div style="padding:12px;border:1px solid #CBD5E1;background:#F8FAFC;margin-bottom:14px;">
          <div><strong>Subscriber:</strong> ${esc((company && company.name) || ord.business_name)}</div>
          <div><strong>Customer GSTIN:</strong> ${esc((company && company.gstin) || ord.gstin || "Unregistered")}</div>
          <div><strong>Payment Method:</strong> ${esc(ord.payment_method || "UPI")} · <strong>UTR Ref:</strong> ${esc(ord.utr_reference || "-")}</div>
        </div>
        <table style="width:100%;border-collapse:collapse;font-size:11.5px;">
          <thead>
            <tr style="background:#F1F5F9;">
              <th style="padding:7px;border:1px solid #CBD5E1;text-align:left;">Plan Description</th>
              <th style="padding:7px;border:1px solid #CBD5E1;text-align:center;">Status</th>
              <th style="padding:7px;border:1px solid #CBD5E1;text-align:center;">Valid Until</th>
              <th style="padding:7px;border:1px solid #CBD5E1;text-align:right;">Amount (INR)</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td style="padding:8px;border:1px solid #CBD5E1;font-weight:600;">Algorise BooksOS — ${esc(ord.plan_tier)} License</td>
              <td style="padding:8px;border:1px solid #CBD5E1;text-align:center;">${esc(ord.status)}</td>
              <td style="padding:8px;border:1px solid #CBD5E1;text-align:center;">${esc(validTill)}</td>
              <td style="padding:8px;border:1px solid #CBD5E1;text-align:right;font-weight:700;">${inr(ord.amount_inr)}</td>
            </tr>
          </tbody>
        </table>
        <div style="margin-top:16px;font-size:10.5px;color:#475569;display:flex;justify-content:space-between;">
          <span>Digitally verified ledger receipt generated by Algorise BooksOS.</span>
          <span style="font-weight:700;color:#0F172A;">Algorise AI Solutions</span>
        </div>
      </div>
    `;
    if (!dlg.open) dlg.showModal();
  }

  function openThermalReceiptModal(payload, widthMm = 80) {
    lastInvoicePayload = payload || lastInvoicePayload;
    const data = lastInvoicePayload;
    const dlg = document.getElementById("printSheetDialog");
    const box = document.getElementById("printSheetContent");
    if (!dlg || !box || !data) return;
    dlg.classList.remove("studio-dialog");

    const is58 = Number(widthMm) <= 58;
    setPrintButtons(is58 ? "pos58" : "pos80");

    const seller = data.seller || {};
    const bank = seller.bank_details || {};
    const sellerAddr = seller.address || bank.address || "";
    const sellerPhone = seller.phone || bank.phone || "";
    const buyer = data.buyer || {};
    const totals = data.totals || {};
    const pxWidth = is58 ? "215px" : "305px";
    const itemsHtml = (data.items || [])
      .map(
        (it) => `<tr style="border-bottom:1px dashed #CBD5E1;">
          <td style="padding:3.5px 0;">
            <div style="font-weight:700;">${esc(it.item_name)}</div>
            <div style="font-size:${is58 ? "9px" : "10px"};color:#475569;">${esc(it.qty)} ${esc(it.unit || "")} x ${inr(it.rate)}${Number(it.discount_pct || 0) > 0 ? ` (-${Number(it.discount_pct).toFixed(0)}%)` : ""} (GST ${esc(it.gst_rate)}%)</div>
          </td>
          <td style="padding:3.5px 0;text-align:right;font-weight:700;vertical-align:top;">${inr(it.line_total)}</td>
        </tr>`
      )
      .join("");

    const extraAmt = Number(totals.extra_charges || 0);
    const roundOffAmt = Number(totals.round_off || 0);

    box.innerHTML = `
      <div class="thermal-receipt-sheet ${is58 ? "is-58mm" : ""}" style="width:${pxWidth};max-width:100%;margin:12px auto;background:#FFFFFF;color:#0F172A;padding:${is58 ? "10px 8px" : "14px 12px"};border:1px dashed #94A3B8;font-family:'JetBrains Mono',ui-monospace,Consolas,monospace;font-size:${is58 ? "10px" : "11px"};line-height:1.35;">
        <div style="text-align:center;border-bottom:1.5px dashed #0F172A;padding-bottom:6px;margin-bottom:6px;">
          <div style="font-size:${is58 ? "12.5px" : "14px"};font-weight:800;">${esc(seller.name || "Store Counter")}</div>
          ${sellerAddr ? `<div style="font-size:${is58 ? "8.5px" : "9.5px"};color:#334155;">${esc(sellerAddr)}</div>` : ""}
          ${seller.gstin ? `<div>GSTIN: ${esc(seller.gstin)}</div>` : ""}
          ${sellerPhone ? `<div style="font-size:9.5px;">Ph: ${esc(sellerPhone)}</div>` : ""}
          <div style="font-weight:700;margin-top:3px;">POS ${esc(data.document_title || "TAX INVOICE")} (${is58 ? "58mm" : "80mm"})</div>
        </div>
        <div style="display:flex;justify-content:space-between;font-size:${is58 ? "9px" : "10px"};margin-bottom:4px;">
          <span>Bill: <strong>${esc(data.voucher_no)}</strong></span>
          <span>${esc(data.voucher_date)}</span>
        </div>
        <div style="font-size:${is58 ? "9px" : "10px"};margin-bottom:6px;border-bottom:1px dashed #CBD5E1;padding-bottom:5px;">
          Party: <strong>${esc(buyer.name || "Walk-in Customer")}</strong>${buyer.gstin ? ` (${esc(buyer.gstin)})` : ""}
        </div>
        <table style="width:100%;border-collapse:collapse;font-size:${is58 ? "9.5px" : "10.5px"};">
          <tbody>${itemsHtml}</tbody>
        </table>
        <div style="border-top:1.5px dashed #0F172A;margin-top:6px;padding-top:5px;font-size:${is58 ? "9.5px" : "10.5px"};">
          <div style="display:flex;justify-content:space-between;"><span>Taxable</span><span>${inr(totals.taxable_value)}</span></div>
          ${Number(totals.cgst || 0) > 0 ? `<div style="display:flex;justify-content:space-between;"><span>CGST + SGST</span><span>${inr(Number(totals.cgst) + Number(totals.sgst))}</span></div>` : ""}
          ${Number(totals.igst || 0) > 0 ? `<div style="display:flex;justify-content:space-between;"><span>IGST</span><span>${inr(totals.igst)}</span></div>` : ""}
          ${extraAmt > 0 ? `<div style="display:flex;justify-content:space-between;"><span>Charges</span><span>${inr(extraAmt)}</span></div>` : ""}
          ${roundOffAmt !== 0 ? `<div style="display:flex;justify-content:space-between;"><span>Round Off</span><span>${roundOffAmt > 0 ? "+" : ""}${inr(roundOffAmt)}</span></div>` : ""}
          <div style="display:flex;justify-content:space-between;font-size:${is58 ? "12.5px" : "14px"};font-weight:800;margin-top:4px;padding-top:4px;border-top:1px solid #0F172A;">
            <span>TOTAL</span><span>${inr(totals.grand_total)}</span>
          </div>
        </div>
        ${data.einvoice ? `<div style="margin-top:5px;padding:4px;border:1px dashed #CBD5E1;font-size:8.5px;background:#F8FAFC;"><strong>IRN:</strong> ${esc(data.einvoice.irn)}</div>` : ""}
        ${data.upi_uri ? `<div style="text-align:center;margin-top:8px;"><canvas id="invoiceQrCanvas" style="border:1px solid #CBD5E1;"></canvas><div style="font-size:9px;margin-top:2px;">Scan to Pay via UPI</div></div>` : ""}
        <div style="text-align:center;margin-top:8px;padding-top:6px;border-top:1px dashed #CBD5E1;font-size:9px;color:#475569;">
          Thank you for your business!<br/><strong>${esc(seller.name || "Authorised Merchant")}</strong>
        </div>
      </div>
    `;
    if (!dlg.open) dlg.showModal();
    if (data.upi_uri && root.BooksQR) {
      const c = document.getElementById("invoiceQrCanvas");
      if (c) {
        try { root.BooksQR.drawToCanvas(c, data.upi_uri, is58 ? 96 : 112); } catch (_qrErr) {}
      }
    }
  }

  root.BooksPrint = {
    openTaxInvoiceModal,
    openThermalReceiptModal,
    getLastInvoicePayload: () => lastInvoicePayload,
    openPartyStatementModal,
    openSubscriptionReceiptModal,
  };
})(typeof window !== "undefined" ? window : globalThis);
