/* Algorise BooksOS TallyPro Frontend Module — Full Tally.ERP 9 (6.6) & TallyPrime (1.0–6.0) UI Controllers */
(function () {
  "use strict";

  let ordersCache = [];
  let alterDraft = null;
  let lastBsLayout = "vertical";
  let lastPrintHtml = { title: "", subtitle: "", html: "" };

  function core() { return window.BooksCore || {}; }
  function cid() { return core().getState()?.company?.id || "demo_surat_textiles"; }
  function esc(s) { return core().escapeHtml ? core().escapeHtml(s) : String(s ?? ""); }
  function inrNum(v) {
    const n = Number(v || 0);
    return "₹" + n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  async function api(path, opts) { return core().apiFetch(path, opts); }
  function msg(id, text, isErr) { if (core().showElMsg) core().showElMsg(id, text, isErr); }

  function fillSelect(id, options, fallback) {
    const el = document.getElementById(id);
    if (!el) return;
    const prev = el.value;
    el.innerHTML = options.length ? options.map((o) => `<option value="${esc(o)}">${esc(o)}</option>`).join("") : `<option value="${esc(fallback)}">${esc(fallback)}</option>`;
    if (prev && options.includes(prev)) el.value = prev;
  }

  window.BooksTallyPro = {
    switchSub(prefix, attr, tab) {
      document.querySelectorAll(`.${prefix}-pane`).forEach((p) => p.classList.add("hidden"));
      document.getElementById(`${prefix}-${tab}`)?.classList.remove("hidden");
      document.querySelectorAll(`[${attr}]`).forEach((b) => b.classList.toggle("active", b.getAttribute(attr) === tab));
    },

    onRenderAll() {
      const st = core().getState() || {};
      const itemNames = (st.stockItems || []).map((i) => i.name);
      const partyNames = (st.ledgers || []).map((l) => l.name);
      const bankNames = (st.ledgers || []).filter((l) => l.parentGroup === "Bank Accounts" || l.parentGroup === "Bank OD A/c").map((l) => l.name);

      for (const id of ["ordItem", "sjItem", "btItem", "plItem", "bomFgItem", "bomRmItem", "phyItem"]) {
        fillSelect(id, itemNames, "Goods Supply");
      }
      fillSelect("intPartySelect", partyNames, "Patel Silk Emporium");
      fillSelect("brsBankSelect", bankNames.length ? bankNames : ["HDFC Bank Current A/c"], "HDFC Bank Current A/c");
      fillSelect("chqBankSelect", bankNames.length ? bankNames : ["HDFC Bank Current A/c"], "HDFC Bank Current A/c");

      const payMonth = document.getElementById("payRunMonth");
      if (payMonth && !payMonth.value) payMonth.value = new Date().toISOString().slice(0, 7);
      const ordDt = document.getElementById("ordDate");
      if (ordDt && !ordDt.value) ordDt.value = core().isoToday ? core().isoToday() : new Date().toISOString().slice(0, 10);
      const sjDt = document.getElementById("sjDate");
      if (sjDt && !sjDt.value) sjDt.value = core().isoToday ? core().isoToday() : new Date().toISOString().slice(0, 10);
    },

    openPeriodDialog() {
      const dlg = document.getElementById("periodFilterDialog");
      if (dlg && !dlg.open) dlg.showModal();
    },

    applyPeriodFilter(e) {
      e.preventDefault();
      const f = document.getElementById("glbPeriodFrom").value;
      const t = document.getElementById("glbPeriodTo").value;
      window.__tallyPeriod = { from: f, to: t };
      const badge = document.getElementById("periodBadgeBtn");
      if (badge) badge.textContent = f && t ? `${f.slice(2)} → ${t.slice(2)}` : "FY 26-27 (Alt+F2)";
      document.getElementById("periodFilterDialog")?.close();
      core().renderAll?.();
    },

    resetPeriodFilter() {
      window.__tallyPeriod = {};
      const badge = document.getElementById("periodBadgeBtn");
      if (badge) badge.textContent = "FY 26-27 (Alt+F2)";
      document.getElementById("periodFilterDialog")?.close();
      core().renderAll?.();
    },

    async seedSample() {
      const btn = document.getElementById("seedSampleBtn");
      if (btn) btn.disabled = true;
      try {
        await api(`/accounting/companies/${cid()}/seed-tally-pro-sample`, { method: "POST" });
        await core().syncWithBackend();
        await this.loadOrders();
        alert("TallyPrime Sample Data Populated (Godowns, Batches, BOM Manufacturing, Sales Order, BRS, TDS 194J, Cost Centre, Budget, Cheque Book, Payroll)!");
      } catch (err) {
        alert(String(err.message || err));
      } finally {
        if (btn) btn.disabled = false;
      }
    },

    async downloadCsv(report) {
      const pWin = window.__tallyPeriod || {};
      const qs = new URLSearchParams({ report: report || "tb" });
      if (pWin.from) qs.set("date_from", pWin.from);
      if (pWin.to) qs.set("date_to", pWin.to);
      try {
        const base = core().resolveApiBase();
        const st = core().getState();
        const headers = {};
        if (st && localStorage.getItem("algorise_booksos_session")) {
          const sess = JSON.parse(localStorage.getItem("algorise_booksos_session") || "{}");
          if (sess.apiKey) headers["X-Algorise-Key"] = sess.apiKey;
        }
        if (window.__tallyStaffToken) headers["X-Books-Staff-Token"] = window.__tallyStaffToken;
        const resp = await fetch(`${base}/accounting/companies/${cid()}/reports/export-csv?${qs.toString()}`, { headers });
        if (!resp.ok) throw new Error(await resp.text());
        const blob = await resp.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `booksos_${report}_${cid()}.csv`;
        a.click();
        URL.revokeObjectURL(url);
      } catch (err) { alert(String(err.message || err)); }
    },

    exportActiveReportCsv() {
      const rep = window.__activeReportTab || "tb";
      const map = { tb: "tb", pnl: "pnl", bs: "bs", ageing: "ageing", pdc: "daybook", cashflow: "daybook", ratios: "tb" };
      this.downloadCsv(map[rep] || "tb");
    },

    printActiveReport() {
      if (lastPrintHtml.html && window.BooksProPrint) {
        window.BooksProPrint.openReportSheet(core().getState().company.name, lastPrintHtml.title, lastPrintHtml.subtitle, lastPrintHtml.html);
      } else {
        window.print();
      }
    },

    handleF10Select(vtype) {
      if (!vtype) return;
      core().switchView("voucher");
      if (["PURCHASE_ORDER", "SALES_ORDER", "DELIVERY_NOTE", "RECEIPT_NOTE"].includes(vtype)) {
        this.showOrdersMode(vtype);
        return;
      }
      if (vtype === "STOCK_JOURNAL") { core().switchView("stock"); this.switchSub("ktab", "data-ktab", "godowns"); this.loadStockModules(); return; }
      if (vtype === "MANUFACTURING_JOURNAL") { core().switchView("stock"); this.switchSub("ktab", "data-ktab", "bom"); this.loadBoms(); return; }
      if (vtype === "PHYSICAL_STOCK") { core().switchView("stock"); this.switchSub("ktab", "data-ktab", "physical"); return; }
      if (["MEMORANDUM", "REVERSING_JOURNAL"].includes(vtype)) {
        core().setBillingEntryMode("ledger");
        const optM = document.getElementById("vchOptMemo");
        const optR = document.getElementById("vchOptReversing");
        if (optM) optM.checked = vtype === "MEMORANDUM";
        if (optR) optR.checked = vtype === "REVERSING_JOURNAL";
        const d = document.getElementById("vchF12Options");
        if (d) d.open = true;
      }
    },

    async showOrdersMode(presetType) {
      document.getElementById("itemInvoicePanel")?.classList.add("hidden");
      document.getElementById("voucherForm")?.classList.add("hidden");
      document.getElementById("ordersChallansPanel")?.classList.remove("hidden");
      document.getElementById("modeItemBtn").className = "btn btn-sm";
      document.getElementById("modeLedgerBtn").className = "btn btn-sm";
      document.getElementById("modeOrderBtn").className = "btn btn-sm btn-primary";
      if (presetType && document.getElementById("ordType")) document.getElementById("ordType").value = presetType;
      await this.loadOrders();
    },

    async loadOrders() {
      try {
        const res = await api(`/accounting/companies/${cid()}/orders`);
        ordersCache = res.orders || [];
        const body = document.getElementById("ordersListBody");
        if (!body) return;
        body.innerHTML = ordersCache.length
          ? ordersCache.map((o) => {
              const canChallan = o.status === "OPEN" && (o.order_type === "SALES_ORDER" || o.order_type === "PURCHASE_ORDER");
              const nextChallan = o.order_type === "SALES_ORDER" ? "DELIVERY_NOTE" : "RECEIPT_NOTE";
              const nextInv = (o.order_type === "SALES_ORDER" || o.order_type === "DELIVERY_NOTE") ? "SALES" : "PURCHASE";
              const canInvoice = o.status === "OPEN" && ["SALES_ORDER", "PURCHASE_ORDER", "DELIVERY_NOTE", "RECEIPT_NOTE"].includes(o.order_type);
              return `<tr>
                <td class="num">${esc(o.doc_date)}</td>
                <td><span class="badge badge-info">${esc(o.order_type)}</span></td>
                <td class="num" style="font-weight:600;">${esc(o.doc_no)}</td>
                <td>${esc(o.party_name)}</td>
                <td class="num text-right">${inrNum(o.total_amount)}</td>
                <td class="text-center"><span class="badge ${o.status === "COMPLETED" ? "badge-success" : "badge-warning"}">${esc(o.status)}</span></td>
                <td class="text-right action-col">
                  <div style="display:inline-flex;gap:4px;">
                    ${canChallan ? `<button type="button" onclick="BooksTallyPro.convertOrder('${esc(o.order_id)}','${nextChallan}')" class="btn btn-xs">${nextChallan === "DELIVERY_NOTE" ? "Challan" : "GRN"}</button>` : ""}
                    ${canInvoice ? `<button type="button" onclick="BooksTallyPro.convertOrder('${esc(o.order_id)}','${nextInv}')" class="btn btn-xs btn-primary">Bill</button>` : ""}
                    <button type="button" onclick="BooksTallyPro.printOrder('${esc(o.order_id)}')" class="btn btn-xs">PDF</button>
                  </div>
                </td>
              </tr>`;
            }).join("")
          : '<tr><td colspan="7" class="text-center" style="padding:18px;color:var(--text-muted);">No Purchase Orders, Sales Orders or Challans created yet.</td></tr>';
      } catch (_e) {}
    },

    async submitOrder(e) {
      e.preventDefault();
      const itName = document.getElementById("ordItem").value;
      const found = (core().getState().stockItems || []).find((s) => s.name === itName);
      try {
        await api(`/accounting/companies/${cid()}/orders`, {
          method: "POST",
          body: JSON.stringify({
            order_type: document.getElementById("ordType").value,
            doc_no: document.getElementById("ordNo").value.trim() || null,
            doc_date: document.getElementById("ordDate").value || null,
            party_name: document.getElementById("ordParty").value.trim(),
            items: [{ item_name: itName, qty: Number(document.getElementById("ordQty").value), rate: Number(document.getElementById("ordRate").value), gst_rate: found ? Number(found.gst_rate || 5) : 5, hsn_code: found ? (found.hsn_code || "5407") : "5407", unit: found ? (found.base_unit || "Nos") : "Nos", godown: document.getElementById("ordGodown").value.trim() || "Main Location" }],
          }),
        });
        msg("ordersFeedback", "Order / Challan created cleanly.", false);
        await this.loadOrders();
        await core().syncWithBackend();
      } catch (err) { msg("ordersFeedback", String(err.message || err), true); }
    },

    async convertOrder(orderId, target) {
      try {
        const res = await api(`/accounting/companies/${cid()}/orders/${encodeURIComponent(orderId)}/convert`, { method: "POST", body: JSON.stringify({ target_type: target }) });
        msg("ordersFeedback", `Converted cleanly to ${res.converted_to}${res.stock_already_moved_via_note ? " (zero double-stock!)" : ""}.`, false);
        await this.loadOrders();
        await core().syncWithBackend();
      } catch (err) { msg("ordersFeedback", String(err.message || err), true); }
    },

    printOrder(orderId) {
      const ord = ordersCache.find((o) => o.order_id === orderId);
      if (ord && window.BooksProPrint) window.BooksProPrint.openOrderSheet(core().getState().company.name, ord);
    },

    // Voucher Alter + Cancel + Mature PDC
    openAlterModal(voucherId) {
      const v = (core().getState().vouchers || []).find((x) => x.id === voucherId);
      if (!v) return;
      alterDraft = JSON.parse(JSON.stringify(v));
      document.getElementById("altVchId").value = v.id;
      document.getElementById("altVchNo").value = v.voucherNo;
      document.getElementById("altVchDate").value = v.date;
      document.getElementById("altNarration").value = v.narration || "";
      document.getElementById("altReason").value = "";
      document.getElementById("altFeedback")?.classList.add("hidden");
      document.getElementById("altEntriesBody").innerHTML = alterDraft.entries.map((en, idx) => `
        <tr>
          <td><select data-alt-dr="${idx}" style="width:75px;"><option value="DR" ${en.drCr === "DR" ? "selected" : ""}>Dr</option><option value="CR" ${en.drCr === "CR" ? "selected" : ""}>Cr</option></select></td>
          <td><input type="text" data-alt-led="${idx}" value="${esc(en.ledgerName)}" /></td>
          <td><input type="number" step="0.01" data-alt-amt="${idx}" value="${(en.amountPaise / 100).toFixed(2)}" class="num text-right" /></td>
        </tr>
      `).join("");
      document.getElementById("alterVoucherDialog")?.showModal();
    },

    async submitAlterVoucher(e) {
      e.preventDefault();
      if (!alterDraft) return;
      const vid = document.getElementById("altVchId").value;
      const entries = alterDraft.entries.map((en, idx) => ({
        ledger_name: document.querySelector(`[data-alt-led="${idx}"]`).value.trim(),
        dr_cr: document.querySelector(`[data-alt-dr="${idx}"]`).value,
        amount: Number(document.querySelector(`[data-alt-amt="${idx}"]`).value || 0),
        bill_ref: en.billRef || "",
      }));
      try {
        await api(`/accounting/companies/${cid()}/vouchers/${encodeURIComponent(vid)}`, {
          method: "PUT",
          body: JSON.stringify({
            voucher_type: alterDraft.voucherType,
            voucher_no: document.getElementById("altVchNo").value.trim(),
            voucher_date: document.getElementById("altVchDate").value,
            narration: document.getElementById("altNarration").value.trim(),
            reason: document.getElementById("altReason").value.trim(),
            entries,
          }),
        });
        document.getElementById("alterVoucherDialog")?.close();
        await core().syncWithBackend();
      } catch (err) { msg("altFeedback", String(err.message || err), true); }
    },

    async cancelVoucher(voucherId) {
      const reason = window.prompt("Enter MCA Rule 11(g) cancellation reason:", "Incorrect entry");
      if (!reason) return;
      try {
        await api(`/accounting/companies/${cid()}/vouchers/${encodeURIComponent(voucherId)}/cancel`, { method: "POST", body: JSON.stringify({ reason }) });
        await core().syncWithBackend();
      } catch (err) { alert(String(err.message || err)); }
    },

    async maturePdc(voucherId) {
      try {
        await api(`/accounting/companies/${cid()}/vouchers/${encodeURIComponent(voucherId)}/regularize`, { method: "POST", body: JSON.stringify({}) });
        await core().syncWithBackend();
        await this.loadPdcRegister();
      } catch (err) { alert(String(err.message || err)); }
    },

    // Banking: BRS & Cheques
    async loadBrs() {
      const bank = document.getElementById("brsBankSelect")?.value || "HDFC Bank Current A/c";
      try {
        const res = await api(`/accounting/companies/${cid()}/banking/brs?bank_ledger=${encodeURIComponent(bank)}`);
        document.getElementById("brsSummaryContainer").innerHTML = `
          <div class="kpi-grid">
            <div class="kpi-card kpi-brand"><div class="kpi-label">Balance as per Books</div><div class="kpi-value num">${inrNum(res.book_balance)}</div></div>
            <div class="kpi-card"><div class="kpi-label">+ Unpresented Payments</div><div class="kpi-value num">${inrNum(res.unpresented_payments)}</div></div>
            <div class="kpi-card kpi-warning"><div class="kpi-label">- Uncleared Receipts</div><div class="kpi-value num">${inrNum(res.uncleared_receipts)}</div></div>
            <div class="kpi-card kpi-success"><div class="kpi-label">Balance as per Bank</div><div class="kpi-value num">${inrNum(res.bank_balance)}</div></div>
          </div>
        `;
        const rows = res.items || [];
        const feedUnmatched = (res.bank_feed_lines || []).filter((f) => f.status === "UNMATCHED");
        let html = rows.length
          ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Vch Date</th><th>Vch No</th><th>Type</th><th>Dr/Cr</th><th class="text-right">Amount</th><th>Bank Date</th><th class="text-right action-col">Reconcile</th></tr></thead><tbody>${rows.map((r) => `
            <tr>
              <td class="num">${esc(r.voucher_date)}</td>
              <td class="num">${esc(r.voucher_no)}</td>
              <td>${esc(r.voucher_type)}</td>
              <td>${esc(r.dr_cr)}</td>
              <td class="num text-right">${inrNum(r.amount)}</td>
              <td><input type="date" id="brsDt_${esc(r.voucher_id)}" value="${esc(r.bank_date || r.voucher_date)}" class="num" style="height:28px;font-size:11px;width:130px;" /></td>
              <td class="text-right action-col">${r.reconciled ? '<span class="badge badge-success">Reconciled</span>' : `<button type="button" onclick="BooksTallyPro.markBrsCleared('${esc(r.voucher_id)}')" class="btn btn-xs btn-primary">Mark Bank Date</button>`}</td>
            </tr>`).join("")}</tbody></table></div>`
          : '<div class="notice">No bank transactions for selected bank ledger yet.</div>';
        if (feedUnmatched.length) {
          html += `<div style="margin-top:14px;"><div style="font-weight:700;font-size:12.5px;margin-bottom:6px;">Unmatched Bank CSV Lines (Click to Auto-Post Voucher)</div><div class="table-wrap"><table class="data-table"><thead><tr><th>Txn Date</th><th>Narration</th><th>Ref</th><th class="text-right">Withdrawal</th><th class="text-right">Deposit</th><th class="text-right action-col">Action</th></tr></thead><tbody>${feedUnmatched.map((f) => `<tr><td class="num">${esc(f.txn_date)}</td><td>${esc(f.narration)}</td><td class="num">${esc(f.ref_no)}</td><td class="num text-right">${inrNum(f.withdrawal)}</td><td class="num text-right">${inrNum(f.deposit)}</td><td class="text-right action-col"><button type="button" onclick="BooksTallyPro.createBankFeedVoucher(${f.id})" class="btn btn-xs btn-success">Create Voucher</button></td></tr>`).join("")}</tbody></table></div></div>`;
        }
        document.getElementById("brsTableContainer").innerHTML = html;
      } catch (_e) {}
    },

    async markBrsCleared(vid) {
      const bank = document.getElementById("brsBankSelect")?.value || "HDFC Bank Current A/c";
      const dt = document.getElementById(`brsDt_${vid}`)?.value || core().isoToday();
      await api(`/accounting/companies/${cid()}/banking/brs/reconcile`, { method: "POST", body: JSON.stringify({ bank_ledger: bank, updates: [{ voucher_id: vid, bank_date: dt }] }) });
      await this.loadBrs();
    },

    loadSampleBankCsv() {
      const td = core().isoToday();
      document.getElementById("brsCsvInput").value = `Txn Date,Narration,Ref No,Withdrawal,Deposit,Balance\n${td},NEFT Patel Silk,REC-BRS-01,0.00,50000.00,150000.00\n${td},HDFC SMS & Maint Charges,CHG-901,118.00,0.00,149882.00`;
    },

    async uploadBrsCsv() {
      const bank = document.getElementById("brsBankSelect")?.value || "HDFC Bank Current A/c";
      const csv = document.getElementById("brsCsvInput").value.trim();
      if (!csv) return;
      try {
        const res = await api(`/accounting/companies/${cid()}/banking/brs/upload-csv`, { method: "POST", body: JSON.stringify({ bank_ledger: bank, csv_text: csv }) });
        msg("brsFeedback", `CSV Processed: Auto-matched ${res.matched_count} entries · ${res.unmatched_count} unmatched rows below.`, false);
        await this.loadBrs();
      } catch (err) { msg("brsFeedback", String(err.message || err), true); }
    },

    async createBankFeedVoucher(feedId) {
      await api(`/accounting/companies/${cid()}/banking/brs/feed/${feedId}/create-voucher`, { method: "POST", body: JSON.stringify({ contra_ledger: "Bank Charges" }) });
      await core().syncWithBackend();
      await this.loadBrs();
    },

    async loadCheques() {
      const bank = document.getElementById("chqBankSelect")?.value || "";
      try {
        const res = await api(`/accounting/companies/${cid()}/banking/cheques${bank ? `?bank_ledger=${encodeURIComponent(bank)}` : ""}`);
        const leaves = res.leaves || [];
        document.getElementById("chequeRegisterContainer").innerHTML = leaves.length
          ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Bank</th><th>Cheque #</th><th>Payee</th><th>Date</th><th class="text-right">Amount</th><th>Status</th><th class="text-right action-col">Print / Issue</th></tr></thead><tbody>${leaves.slice(0, 25).map((c) => `<tr><td>${esc(c.bank_ledger)}</td><td class="num">${c.cheque_no}</td><td>${esc(c.payee_name || "—")}</td><td class="num">${esc(c.cheque_date || "—")}</td><td class="num text-right">${inrNum(c.amount)}</td><td><span class="badge badge-neutral">${esc(c.status)}</span></td><td class="text-right action-col"><div style="display:inline-flex;gap:4px;">${c.status === "AVAILABLE" ? `<button type="button" onclick="BooksTallyPro.markChequeIssued('${esc(c.bank_ledger)}',${c.cheque_no})" class="btn btn-xs btn-primary">Issue</button>` : ""}<button type="button" onclick="BooksTallyPro.printCheque('${esc(c.bank_ledger)}',${c.cheque_no})" class="btn btn-xs">Print CTS</button></div></td></tr>`).join("")}</tbody></table></div>`
          : '<div class="notice">No cheque books issued yet. Use the form above to add a cheque book series.</div>';
      } catch (_e) {}
    },

    async createChequeBook(e) {
      e.preventDefault();
      await api(`/accounting/companies/${cid()}/banking/cheque-books`, { method: "POST", body: JSON.stringify({ bank_ledger: document.getElementById("chqBankSelect").value, cheque_from: Number(document.getElementById("chqFrom").value), cheque_to: Number(document.getElementById("chqTo").value) }) });
      await this.loadCheques();
    },

    async markChequeIssued(bank, no) {
      const payee = window.prompt("Payee Name:", "Supplier Textiles Pvt Ltd");
      if (!payee) return;
      const amt = Number(window.prompt("Cheque Amount (INR):", "25000") || "0");
      await api(`/accounting/companies/${cid()}/banking/cheques/${no}/status`, { method: "POST", body: JSON.stringify({ bank_ledger: bank, status: "ISSUED", payee_name: payee, cheque_date: core().isoToday(), amount: amt }) });
      await this.loadCheques();
    },

    async printCheque(bank, no) {
      const dto = await api(`/accounting/companies/${cid()}/banking/cheques/${no}/print?bank_ledger=${encodeURIComponent(bank)}`);
      window.BooksProPrint?.openChequeSheet(dto);
    },

    loadPdcRegister() {
      const box = document.getElementById("pdcMaturityContainer");
      if (!box) return;
      const pdcs = (core().getState().vouchers || []).filter((v) => v.isPdc && v.status === "POSTED");
      box.innerHTML = pdcs.length
        ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>PDC Date</th><th>Voucher No</th><th>Narration</th><th class="text-right">Amount</th><th class="text-right action-col">Action</th></tr></thead><tbody>${pdcs.map((p) => `<tr><td class="num">${esc(p.pdcDate || p.date)}</td><td class="num">${esc(p.voucherNo)}</td><td>${esc(p.narration)}</td><td class="num text-right">${core().formatINR(p.entries.filter((e) => e.drCr === "DR").reduce((a, e) => a + e.amountPaise, 0))}</td><td class="text-right action-col"><button type="button" onclick="BooksTallyPro.maturePdc('${esc(p.id)}')" class="btn btn-xs btn-success">Mature PDC Now</button></td></tr>`).join("")}</tbody></table></div>`
        : '<div class="notice">No pending Post-Dated Cheques.</div>';
    },

    // Stock: Godowns, Batches, Prices, BOM, Physical Stock & Analytics
    async loadStockModules() {
      const res = await api(`/accounting/companies/${cid()}/godowns`);
      const gds = (res.godowns || []).map((g) => g.name);
      fillSelect("sjFromGodown", gds, "Main Location");
      fillSelect("sjToGodown", gds, "Main Location");
      document.getElementById("godownListContainer").innerHTML = `<div class="table-wrap"><table class="data-table"><thead><tr><th>Godown Name</th><th>Parent</th><th>Address</th></tr></thead><tbody>${(res.godowns || []).map((g) => `<tr><td style="font-weight:600;">${esc(g.name)}</td><td>${esc(g.parent_godown || "—")}</td><td>${esc(g.address || "—")}</td></tr>`).join("")}</tbody></table></div>`;
    },

    async createGodown(e) {
      e.preventDefault();
      await api(`/accounting/companies/${cid()}/godowns`, { method: "POST", body: JSON.stringify({ name: document.getElementById("gdName").value.trim(), address: document.getElementById("gdAddress").value.trim() }) });
      document.getElementById("gdName").value = "";
      msg("godownFeedback", "Godown saved.", false);
      await this.loadStockModules();
    },

    async submitStockJournal(e) {
      e.preventDefault();
      try {
        await api(`/accounting/companies/${cid()}/inventory/stock-journal`, {
          method: "POST",
          body: JSON.stringify({
            voucher_date: document.getElementById("sjDate").value || core().isoToday(),
            source_lines: [{ item_name: document.getElementById("sjItem").value, godown: document.getElementById("sjFromGodown").value, qty: Number(document.getElementById("sjQty").value) }],
            dest_lines: [{ item_name: document.getElementById("sjItem").value, godown: document.getElementById("sjToGodown").value, qty: Number(document.getElementById("sjQty").value) }],
          }),
        });
        msg("godownFeedback", "Stock Journal (Alt+F7) transfer posted cleanly.", false);
        await core().syncWithBackend();
      } catch (err) { msg("godownFeedback", String(err.message || err), true); }
    },

    async loadBatches() {
      const res = await api(`/accounting/companies/${cid()}/inventory/batches`);
      const rows = res.batches || [];
      document.getElementById("batchAlertsContainer").innerHTML = rows.length
        ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Item</th><th>Batch No</th><th>Godown</th><th>Mfg Date</th><th>Expiry Date</th><th class="text-right">Qty</th><th class="text-center">Alert</th></tr></thead><tbody>${rows.map((b) => `<tr><td>${esc(b.item_name)}</td><td class="num">${esc(b.batch_no)}</td><td>${esc(b.godown)}</td><td class="num">${esc(b.mfg_date || "—")}</td><td class="num">${esc(b.expiry_date || "—")}</td><td class="num text-right">${esc(b.balance_qty)}</td><td class="text-center"><span class="badge ${b.expiry_status === "EXPIRED" ? "badge-danger" : b.expiry_status === "NEAR_EXPIRY" ? "badge-warning" : "badge-success"}">${esc(b.expiry_status)}</span></td></tr>`).join("")}</tbody></table></div>`
        : '<div class="notice">No batches created yet. Add one above or Seed Sample.</div>';
    },

    async createBatch(e) {
      e.preventDefault();
      await api(`/accounting/companies/${cid()}/inventory/batches`, { method: "POST", body: JSON.stringify({ item_name: document.getElementById("btItem").value, batch_no: document.getElementById("btNo").value.trim(), godown: document.getElementById("btGodown").value.trim(), mfg_date: document.getElementById("btMfg").value, expiry_date: document.getElementById("btExp").value, opening_qty: Number(document.getElementById("btQty").value) }) });
      await this.loadBatches();
    },

    async loadPriceLevels() {
      const res = await api(`/accounting/companies/${cid()}/inventory/price-levels`);
      const rows = res.price_levels || [];
      document.getElementById("priceLevelsContainer").innerHTML = rows.length
        ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Level</th><th>Item</th><th class="text-right">Min Qty</th><th class="text-right">Rate</th><th class="text-right">Discount %</th></tr></thead><tbody>${rows.map((p) => `<tr><td>${esc(p.level_name)}</td><td>${esc(p.item_name)}</td><td class="num text-right">${esc(p.from_qty)}</td><td class="num text-right">${inrNum(p.rate)}</td><td class="num text-right">${esc(p.discount_pct)}%</td></tr>`).join("")}</tbody></table></div>`
        : '<div class="notice">No Price Levels defined yet.</div>';
    },

    async savePriceLevel(e) {
      e.preventDefault();
      await api(`/accounting/companies/${cid()}/inventory/price-levels`, { method: "POST", body: JSON.stringify({ level_name: document.getElementById("plName").value.trim(), item_name: document.getElementById("plItem").value, from_qty: Number(document.getElementById("plFromQty").value), rate: Number(document.getElementById("plRate").value), discount_pct: Number(document.getElementById("plDisc").value) }) });
      await this.loadPriceLevels();
    },

    async loadBoms() {
      const res = await api(`/accounting/companies/${cid()}/inventory/boms`);
      const boms = res.boms || [];
      const sel = document.getElementById("mfgBomSelect");
      if (sel) sel.innerHTML = boms.map((b) => `<option value="${esc(b.bom_id)}">${esc(b.bom_name)} -> ${esc(b.finished_item_name)}</option>`).join("");
      document.getElementById("bomsContainer").innerHTML = boms.length
        ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>BOM Name</th><th>Finished Good</th><th>Components</th></tr></thead><tbody>${boms.map((b) => `<tr><td style="font-weight:600;">${esc(b.bom_name)}</td><td>${esc(b.finished_item_name)} (${esc(b.finished_qty)} ${esc(b.finished_unit)})</td><td>${b.components.map((c) => `${esc(c.component_item)} x ${esc(c.qty_per_unit)}`).join(", ")}</td></tr>`).join("")}</tbody></table></div>`
        : '<div class="notice">Create a BOM recipe above or click Seed Sample.</div>';
    },

    async createBom(e) {
      e.preventDefault();
      await api(`/accounting/companies/${cid()}/inventory/boms`, { method: "POST", body: JSON.stringify({ bom_name: document.getElementById("bomName").value.trim(), finished_item_name: document.getElementById("bomFgItem").value, components: [{ component_item: document.getElementById("bomRmItem").value, qty_per_unit: Number(document.getElementById("bomRmQty").value) }] }) });
      await this.loadBoms();
    },

    async runManufacture(e) {
      e.preventDefault();
      try {
        const res = await api(`/accounting/companies/${cid()}/inventory/manufacture`, { method: "POST", body: JSON.stringify({ bom_id: document.getElementById("mfgBomSelect").value, voucher_date: core().isoToday(), qty_produced: Number(document.getElementById("mfgQty").value), target_godown: document.getElementById("mfgGodown").value.trim() || "Main Location", additional_costs: [{ ledger_name: "Direct Labour", amount: Number(document.getElementById("mfgExtraCost").value || 0) }] }) });
        msg("mfgFeedback", `Produced ${res.qty_produced} ${res.finished_item_name} · Effective Cost/Unit: ${inrNum(res.effective_unit_cost)}`, false);
        await core().syncWithBackend();
      } catch (err) { msg("mfgFeedback", String(err.message || err), true); }
    },

    async postPhysicalStock(e) {
      e.preventDefault();
      const res = await api(`/accounting/companies/${cid()}/inventory/physical-stock`, { method: "POST", body: JSON.stringify({ voucher_date: core().isoToday(), godown: "Main Location", counts: [{ item_name: document.getElementById("phyItem").value, physical_qty: Number(document.getElementById("phyQty").value) }] }) });
      const d = res.deltas[0];
      msg("phyFeedback", `Physical verification posted (${d.item_name}): Book ${d.book_qty} -> Physical ${d.physical_qty} (Variance ${d.variance_qty}).`, false);
      await core().syncWithBackend();
    },

    async loadInventoryAnalytics(type) {
      const res = await api(`/accounting/companies/${cid()}/inventory/reports?type=${type || "summary"}`);
      const rows = type === "reorder" ? (res.alerts || []) : (res.items || []);
      document.getElementById("stockAnalyticsContainer").innerHTML = rows.length
        ? `<div class="notice num" style="margin-bottom:10px;">Total Closing Valuation: <strong>${inrNum(res.total_closing_value || 0)}</strong></div><div class="table-wrap"><table class="data-table"><thead><tr><th>Item</th><th>HSN</th><th class="text-right">In</th><th class="text-right">Out</th><th class="text-right">Closing</th><th class="text-right">Avg Rate</th><th class="text-right">Value</th><th>Ageing (0-30 / 31-60 / >90d)</th></tr></thead><tbody>${rows.map((r) => `<tr><td style="font-weight:600;">${esc(r.name)}</td><td class="num">${esc(r.hsn_code || "—")}</td><td class="num text-right">${esc(r.inward_qty)}</td><td class="num text-right">${esc(r.outward_qty)}</td><td class="num text-right">${esc(r.closing_qty)}</td><td class="num text-right">${inrNum(r.avg_cost_rate)}</td><td class="num text-right">${inrNum(r.closing_value)}</td><td class="num">${esc(r.ageing["0_30d"])} / ${esc(r.ageing["31_60d"])} / ${esc(r.ageing.gt_90d)}</td></tr>`).join("")}</tbody></table></div>`
        : '<div class="notice">No inventory items matching this filter.</div>';
    },

    // Parties: Bills, Interest, Cost Centres, Budgets
    async loadBillsAndInterest() {
      const [billsRes, intRes] = await Promise.all([
        api(`/accounting/companies/${cid()}/bills/outstanding`),
        api(`/accounting/companies/${cid()}/interest-report`),
      ]);
      const bills = billsRes.bills || [];
      const intMap = {};
      (intRes.items || []).forEach((x) => { intMap[`${x.ledger_name}|${x.bill_ref}`] = x.interest_amount; });
      document.getElementById("billsInterestContainer").innerHTML = bills.length
        ? `<div class="notice num" style="margin-bottom:10px;">Receivables: <strong>${inrNum(billsRes.total_receivable)}</strong> · Payables: <strong>${inrNum(billsRes.total_payable)}</strong> · Overdue Interest Accrued: <strong>${inrNum(intRes.total_receivable_interest)}</strong></div><div class="table-wrap"><table class="data-table"><thead><tr><th>Side</th><th>Party</th><th>Bill Ref</th><th>Due Date</th><th class="text-right">Overdue</th><th class="text-right">Pending</th><th class="text-right">Interest</th><th class="text-right action-col">Post Int.</th></tr></thead><tbody>${bills.map((b) => { const ia = intMap[`${b.ledger_name}|${b.bill_ref}`] || "0.00"; return `<tr><td><span class="badge ${b.side === "RECEIVABLE" ? "badge-success" : "badge-warning"}">${esc(b.side)}</span></td><td>${esc(b.ledger_name)}</td><td class="num">${esc(b.bill_ref)}</td><td class="num">${esc(b.due_date)}</td><td class="num text-right">${b.overdue_days}d</td><td class="num text-right">${inrNum(b.pending_amount)}</td><td class="num text-right">${inrNum(ia)}</td><td class="text-right action-col">${Number(ia) > 0 ? `<button type="button" onclick="BooksTallyPro.postInterest('${esc(b.ledger_name)}',${Number(ia)},'${esc(b.side)}')" class="btn btn-xs btn-primary">Post DN</button>` : "—"}</td></tr>`; }).join("")}</tbody></table></div>`
        : '<div class="notice">No pending bill-by-bill balances.</div>';
    },

    async saveInterestRule(e) {
      e.preventDefault();
      await api(`/accounting/companies/${cid()}/interest-rules`, { method: "PUT", body: JSON.stringify({ ledger_name: document.getElementById("intPartySelect").value, rate_pct_pa: Number(document.getElementById("intRatePct").value) }) });
      await this.loadBillsAndInterest();
    },

    async postInterest(ledger, amt, side) {
      await api(`/accounting/companies/${cid()}/interest-post`, { method: "POST", body: JSON.stringify({ ledger_name: ledger, amount: amt, side }) });
      await core().syncWithBackend();
      await this.loadBillsAndInterest();
    },

    async loadCostCentres() {
      const res = await api(`/accounting/companies/${cid()}/cost-centres`);
      const rows = res.centres || [];
      document.getElementById("costCentresContainer").innerHTML = rows.length
        ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Category</th><th>Cost Centre</th><th class="text-right">Income</th><th class="text-right">Expense</th><th class="text-right">Net Contribution</th></tr></thead><tbody>${rows.map((r) => `<tr><td>${esc(r.category_name)}</td><td style="font-weight:600;">${esc(r.centre_name)}</td><td class="num text-right">${inrNum(r.income)}</td><td class="num text-right">${inrNum(r.expense)}</td><td class="num text-right">${inrNum(r.net_profit)}</td></tr>`).join("")}</tbody></table></div>`
        : '<div class="notice">Add a Cost Centre above to allocate voucher expenses/income.</div>';
    },

    async createCostCentre(e) {
      e.preventDefault();
      await api(`/accounting/companies/${cid()}/cost-centres`, { method: "POST", body: JSON.stringify({ category_name: document.getElementById("ccCat").value.trim(), name: document.getElementById("ccName").value.trim() }) });
      document.getElementById("ccName").value = "";
      await this.loadCostCentres();
    },

    async loadBudgets() {
      const res = await api(`/accounting/companies/${cid()}/budgets`);
      const bds = res.budgets || [];
      if (!bds.length) { document.getElementById("budgetsContainer").innerHTML = '<div class="notice">No budgets configured yet.</div>'; return; }
      const latestVar = await api(`/accounting/companies/${cid()}/budgets/${encodeURIComponent(bds[0].budget_id)}/variance`);
      document.getElementById("budgetsContainer").innerHTML = `<div class="notice" style="margin-bottom:10px;">Active Budget: <strong>${esc(latestVar.name)}</strong> (${esc(latestVar.period_from)} to ${esc(latestVar.period_to)})</div><div class="table-wrap"><table class="data-table"><thead><tr><th>Target</th><th class="text-right">Budget</th><th class="text-right">Actual</th><th class="text-right">Variance</th><th class="text-center">Status</th></tr></thead><tbody>${latestVar.lines.map((l) => `<tr><td style="font-weight:600;">${esc(l.target_name)}</td><td class="num text-right">${inrNum(l.budget_amount)}</td><td class="num text-right">${inrNum(l.actual_amount)}</td><td class="num text-right">${inrNum(l.variance)} (${esc(l.variance_pct)}%)</td><td class="text-center"><span class="badge ${l.status === "WITHIN_BUDGET" ? "badge-success" : "badge-danger"}">${esc(l.status)}</span></td></tr>`).join("")}</tbody></table></div>`;
    },

    async createBudget(e) {
      e.preventDefault();
      await api(`/accounting/companies/${cid()}/budgets`, { method: "POST", body: JSON.stringify({ name: document.getElementById("bdgName").value.trim(), period_from: "2026-04-01", period_to: "2027-03-31", lines: [{ target_type: "GROUP", target_name: document.getElementById("bdgTarget").value.trim(), amount: Number(document.getElementById("bdgAmt").value) }] }) });
      await this.loadBudgets();
    },

    // Compliance: Live GSTR-2B, EWB JSON, GST Returns (RCM/CMP-08/Set-off/HSN), TDS 26Q, Audit Diffs
    async runLiveGstr2bMatch() {
      try {
        const purchases = (core().getState().vouchers || []).filter((v) => v.voucherType === "PURCHASE" && v.status === "POSTED");
        const portalRows = purchases.map((p, idx) => ({
          supplier_gstin: p.partyGstin || "24AABCM7721Q1Z9",
          invoice_no: String(p.voucherNo).replace(/[^0-9A-Za-z]/g, "").slice(-4) || `2B-${idx + 1}`,
          taxable_value: Number((p.entries.filter((e) => e.drCr === "DR").reduce((a, e) => a + e.amountPaise, 0) / 100).toFixed(2)),
          total_tax: 0,
        }));
        const res = await api(`/accounting/companies/${cid()}/reconcile-gstr2b`, { method: "POST", body: JSON.stringify({ portal_records: portalRows.length ? portalRows : [{ supplier_gstin: "24AABCN4411K1Z3", invoice_no: "45", taxable_value: 20000, total_tax: 1000 }] }) });
        const sm = res.summary || {};
        document.getElementById("gstr2bSummaryGrid").innerHTML = `<div class="kpi-card kpi-success"><div class="kpi-label">Auto-Matched</div><div class="kpi-value num">${sm.matched || 0}</div></div><div class="kpi-card kpi-warning"><div class="kpi-label">Amount Mismatch</div><div class="kpi-value num">${sm.mismatch || 0}</div></div><div class="kpi-card"><div class="kpi-label">Missing in 2B</div><div class="kpi-value num">${sm.missing_in_2b || 0}</div></div>`;
        const rows = res.records || [];
        document.getElementById("gstr2bBody").innerHTML = rows.map((r) => `<tr><td><span class="badge ${r.status === "MATCHED" ? "badge-success" : "badge-warning"}">${esc(r.status)}</span></td><td class="num">${esc(r.supplier_gstin)}</td><td class="num">${esc(r.books_invoice_no || "—")}</td><td class="num">${esc(r.portal_invoice_no || "—")}</td><td><span class="badge badge-info">${esc(r.ims_action || "PENDING")}</span></td><td>${esc(r.notes || "")}</td></tr>`).join("");
      } catch (err) { msg("complianceExportBanner", String(err.message || err), true); }
    },

    async downloadEwbJson(irn) {
      const data = await api(`/accounting/companies/${cid()}/eway-bill/${encodeURIComponent(irn)}/json`);
      const blob = new Blob([JSON.stringify(data.nic_eway_bill_json, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a"); a.href = url; a.download = `ewaybill-${data.nic_eway_bill_json.docNo}.json`; a.click();
      URL.revokeObjectURL(url);
    },

    async loadGstTallyReturns() {
      const res = await api(`/accounting/companies/${cid()}/gst/tally-returns`);
      const m = res.gst_setoff_matrix;
      const rcm = res.rcm_summary;
      const cmp = res.cmp08_quarterly;
      const hsn = res.hsn_summary_b2b_b2c || [];
      document.getElementById("gstTallyReturnsContainer").innerHTML = `
        <div class="kpi-grid">
          <div class="kpi-card kpi-brand"><div class="kpi-label">Rule 88A Net Cash GST Payable</div><div class="kpi-value num">${inrNum(m.cash_payable.total)}</div><div class="kpi-meta">IGST ${inrNum(m.cash_payable.igst)} · CGST ${inrNum(m.cash_payable.cgst)} · SGST ${inrNum(m.cash_payable.sgst)}</div></div>
          <div class="kpi-card kpi-warning"><div class="kpi-label">RCM 3.1(d) Cash Tax / ITC</div><div class="kpi-value num">${inrNum(rcm.cash_liability_3_1_d)}</div><div class="kpi-meta">Taxable RCM Inward: ${inrNum(rcm.taxable_inward_rcm)}</div></div>
          <div class="kpi-card"><div class="kpi-label">CMP-08 Composition Tax</div><div class="kpi-value num">${inrNum(cmp.tax_payable_cmp08)}</div><div class="kpi-meta">Scheme: ${esc(cmp.gst_reg_type)} (${esc(cmp.composition_rate_pct)}%)</div></div>
        </div>
        <div class="table-wrap"><table class="data-table"><thead><tr><th>Segment</th><th>HSN</th><th class="text-right">Qty</th><th class="text-right">Taxable Value</th><th class="text-right">IGST</th><th class="text-right">CGST</th><th class="text-right">SGST</th></tr></thead><tbody>${hsn.length ? hsn.map((x) => `<tr><td><span class="badge badge-info">${esc(x.segment)}</span></td><td class="num">${esc(x.hsn_code)}</td><td class="num text-right">${esc(x.qty)} ${esc(x.unit)}</td><td class="num text-right">${inrNum(x.taxable)}</td><td class="num text-right">${inrNum(x.igst)}</td><td class="num text-right">${inrNum(x.cgst)}</td><td class="num text-right">${inrNum(x.sgst)}</td></tr>`).join("") : '<tr><td colspan="7" class="text-center" style="padding:14px;color:var(--text-muted);">No itemized GST HSN invoices yet.</td></tr>'}</tbody></table></div>
      `;
    },

    async loadTdsTcs() {
      const [tds, tcs] = await Promise.all([api(`/accounting/companies/${cid()}/tds/26q`), api(`/accounting/companies/${cid()}/tcs/register`)]);
      const rows = tds.entries || [];
      document.getElementById("tds26qContainer").innerHTML = `
        <div class="kpi-grid" style="margin-bottom:10px;">
          <div class="kpi-card"><div class="kpi-label">Total TDS Deducted</div><div class="kpi-value num">${inrNum(tds.total_deducted)}</div></div>
          <div class="kpi-card kpi-success"><div class="kpi-label">Challan Paid (ITNS 281)</div><div class="kpi-value num">${inrNum(tds.total_paid)}</div></div>
          <div class="kpi-card kpi-warning"><div class="kpi-label">Balance TDS Payable</div><div class="kpi-value num">${inrNum(tds.balance_payable)}</div></div>
        </div>
        <div style="display:flex;justify-content:flex-end;margin-bottom:8px;"><button type="button" onclick="BooksTallyPro.downloadCsv('tds26q')" class="btn btn-sm">Export Form 26Q CSV</button></div>
        <div class="table-wrap"><table class="data-table"><thead><tr><th>Date</th><th>Qtr</th><th>Section</th><th>Deductee</th><th class="text-right">Gross</th><th class="text-right">TDS</th><th>Status</th><th class="text-right action-col">Challan</th></tr></thead><tbody>${rows.length ? rows.map((r) => `<tr><td class="num">${esc(r.deduction_date)}</td><td>${esc(r.quarter)}</td><td class="num">${esc(r.section_code)}</td><td>${esc(r.deductee_ledger)}</td><td class="num text-right">${inrNum(r.gross_amount)}</td><td class="num text-right">${inrNum(r.tds_amount)}</td><td><span class="badge ${r.status === "PAID" ? "badge-success" : "badge-warning"}">${esc(r.status)}</span></td><td class="text-right action-col">${r.status === "DEDUCTED" ? `<button type="button" onclick="BooksTallyPro.recordItns281('${esc(r.tds_id)}','${esc(r.section_code)}','${esc(r.quarter)}')" class="btn btn-xs btn-success">Pay 281</button>` : esc(r.challan_id)}</td></tr>`).join("") : '<tr><td colspan="8" class="text-center" style="padding:14px;color:var(--text-muted);">No TDS entries yet.</td></tr>'}</tbody></table></div>
      `;
    },

    async submitTdsVoucher(e) {
      e.preventDefault();
      try {
        const res = await api(`/accounting/companies/${cid()}/tds/calculate-post`, { method: "POST", body: JSON.stringify({ party_ledger: document.getElementById("tdsParty").value.trim(), expense_ledger: document.getElementById("tdsExpense").value.trim(), section_code: document.getElementById("tdsSection").value, gross_amount: Number(document.getElementById("tdsAmount").value), is_pan_available: document.getElementById("tdsHasPan").checked }) });
        msg("tdsFeedback", `Posted TDS ${res.section_code} @ ${res.tds_rate_pct}% = ${inrNum(res.tds_amount)} (Net Party Payable: ${inrNum(res.net_party_payable)}).`, false);
        await core().syncWithBackend();
        await this.loadTdsTcs();
      } catch (err) { msg("tdsFeedback", String(err.message || err), true); }
    },

    async recordItns281(tdsId, sec, qtr) {
      const bsr = window.prompt("Enter 7-digit Bank BSR Code:", "0510308");
      if (!bsr) return;
      const serial = window.prompt("Challan Serial No:", "00452");
      if (!serial) return;
      await api(`/accounting/companies/${cid()}/tds/challan`, { method: "POST", body: JSON.stringify({ bsr_code: bsr, challan_serial_no: serial, section_code: sec, quarter: qtr, tds_ids: [tdsId] }) });
      await core().syncWithBackend();
      await this.loadTdsTcs();
    },

    async loadAuditDiffs() {
      try {
        const res = await api(`/accounting/companies/${cid()}/audit-trail/diffs?limit=50`);
        const diffs = res.diffs || [];
        document.getElementById("auditDiffsBody").innerHTML = diffs.map((d) => {
          const summary = d.changed_fields.length ? d.changed_fields.slice(0, 4).map((c) => `${c.field}: ${JSON.stringify(c.before)} -> ${JSON.stringify(c.after)}`).join(" · ") : "Created / Immutable seal";
          return `<tr><td class="num">#${d.block_index}</td><td class="num">${esc(String(d.timestamp_utc || "").slice(0, 19))}</td><td><span class="badge badge-info">${esc(d.action)}</span></td><td class="num">${esc(d.entity_id)}</td><td style="font-size:11px;">${esc(summary)}</td><td class="num">${esc(String(d.block_hash || "").slice(0, 14))}...</td></tr>`;
        }).join("");
      } catch (_e) {}
    },

    // Full Tally Financial Reports
    async renderFinancialReport(tab, container) {
      const pWin = window.__tallyPeriod || {};
      const qs = new URLSearchParams({ report: tab });
      if (pWin.from) qs.set("date_from", pWin.from);
      if (pWin.to) qs.set("date_to", pWin.to);
      try {
        const data = await api(`/accounting/companies/${cid()}/reports/financials?${qs.toString()}`);
        let html = "";
        if (tab === "pnl") {
          html = `
            <div class="kpi-grid" style="margin-bottom:12px;">
              <div class="kpi-card"><div class="kpi-label">Sales</div><div class="kpi-value num">${inrNum(data.sales_total)}</div></div>
              <div class="kpi-card"><div class="kpi-label">Purchases + Direct</div><div class="kpi-value num">${inrNum(Number(data.purchase_total) + Number(data.direct_expense_total))}</div></div>
              <div class="kpi-card kpi-success"><div class="kpi-label">Gross Profit</div><div class="kpi-value num">${inrNum(data.gross_profit)}</div><div class="kpi-meta">Closing Stock: ${inrNum(data.closing_stock)}</div></div>
              <div class="kpi-card kpi-brand"><div class="kpi-label">Net Profit</div><div class="kpi-value num">${inrNum(data.net_profit)}</div></div>
            </div>
            <div class="table-wrap"><table class="data-table"><thead><tr><th>Trading &amp; P&amp;L Line</th><th>Group</th><th class="text-right">Amount</th></tr></thead><tbody>
              ${["sales", "direct_incomes", "purchases", "direct_expenses", "indirect_incomes", "indirect_expenses"].flatMap((k) => (data.sections[k] || []).map((l) => `<tr><td>${esc(l.ledger_name)}</td><td>${esc(l.parent_group)}</td><td class="num text-right">${inrNum(l.amount)}</td></tr>`)).join("")}
            </tbody></table></div>
          `;
          lastPrintHtml = { title: "Trading & Profit and Loss Account", subtitle: `Opening Stock ${inrNum(data.opening_stock)} · Closing Stock ${inrNum(data.closing_stock)}`, html };
        } else if (tab === "bs") {
          const liabRows = Object.entries(data.liabilities_by_group || {}).flatMap(([g, rows]) => rows.map((r) => `<tr><td>${esc(g)}</td><td>${esc(r.ledger_name)}</td><td class="num text-right">${inrNum(r.amount)}</td></tr>`)).join("");
          const assetRows = Object.entries(data.assets_by_group || {}).flatMap(([g, rows]) => rows.map((r) => `<tr><td>${esc(g)}</td><td>${esc(r.ledger_name)}</td><td class="num text-right">${inrNum(r.amount)}</td></tr>`)).join("");
          html = `
            <div class="notice num" style="margin-bottom:12px;">Total Sources (Liabilities + Equity + Net Profit): <strong>${inrNum(data.total_liabilities_and_equity)}</strong> · Total Assets: <strong>${inrNum(data.total_assets)}</strong> · Variance: <strong>${inrNum(data.difference)}</strong></div>
            <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:14px;">
              <div class="table-wrap"><table class="data-table"><thead><tr><th>Liabilities Group</th><th>Ledger</th><th class="text-right">Amount</th></tr></thead><tbody>${liabRows}<tr><td><strong>Profit &amp; Loss</strong></td><td><strong>Net Profit</strong></td><td class="num text-right"><strong>${inrNum(data.net_profit)}</strong></td></tr></tbody></table></div>
              <div class="table-wrap"><table class="data-table"><thead><tr><th>Assets Group</th><th>Ledger</th><th class="text-right">Amount</th></tr></thead><tbody>${assetRows}</tbody></table></div>
            </div>
          `;
          lastPrintHtml = { title: "Balance Sheet", subtitle: `As of ${data.as_of}`, html };
        } else if (tab === "cashflow") {
          const ff = await api(`/accounting/companies/${cid()}/reports/financials?report=fundsflow`);
          html = `
            <div class="kpi-grid">
              <div class="kpi-card kpi-brand"><div class="kpi-label">Operating Cash Flow</div><div class="kpi-value num">${inrNum(data.operating.net)}</div><div class="kpi-meta">In ${inrNum(data.operating.inflow)} / Out ${inrNum(data.operating.outflow)}</div></div>
              <div class="kpi-card"><div class="kpi-label">Investing Cash Flow</div><div class="kpi-value num">${inrNum(data.investing.net)}</div></div>
              <div class="kpi-card"><div class="kpi-label">Financing Cash Flow</div><div class="kpi-value num">${inrNum(data.financing.net)}</div></div>
              <div class="kpi-card kpi-success"><div class="kpi-label">Net Working Capital</div><div class="kpi-value num">${inrNum(ff.net_working_capital)}</div><div class="kpi-meta">CA ${inrNum(ff.current_assets)} / CL ${inrNum(ff.current_liabilities)}</div></div>
            </div>
          `;
          lastPrintHtml = { title: "Cash Flow & Funds Flow Statement", subtitle: "Operating, Investing, Financing & Working Capital", html };
        } else if (tab === "ratios") {
          html = `
            <div class="kpi-grid">
              <div class="kpi-card kpi-brand"><div class="kpi-label">Working Capital</div><div class="kpi-value num">${inrNum(data.working_capital)}</div></div>
              <div class="kpi-card"><div class="kpi-label">Current / Quick Ratio</div><div class="kpi-value num">${esc(data.current_ratio)}x / ${esc(data.quick_ratio)}x</div></div>
              <div class="kpi-card"><div class="kpi-label">Debt-Equity Ratio</div><div class="kpi-value num">${esc(data.debt_equity_ratio)}x</div></div>
              <div class="kpi-card kpi-success"><div class="kpi-label">GP % / NP % / ROI %</div><div class="kpi-value num">${esc(data.gross_profit_pct)}% / ${esc(data.net_profit_pct)}%</div><div class="kpi-meta">ROI: ${esc(data.roi_pct)}% · Inv Turnover: ${esc(data.inventory_turnover)}x</div></div>
            </div>
          `;
          lastPrintHtml = { title: "Ratio Analysis", subtitle: "Liquidity, Solvency & Profitability Ratios", html };
        } else if (tab === "ageing") {
          const rb = data.receivable_buckets || {};
          html = `
            <div class="kpi-grid" style="margin-bottom:12px;">
              <div class="kpi-card kpi-success"><div class="kpi-label">AR 0–30 Days</div><div class="kpi-value num">${inrNum(rb["0_30d"])}</div></div>
              <div class="kpi-card"><div class="kpi-label">AR 31–60 Days</div><div class="kpi-value num">${inrNum(rb["31_60d"])}</div></div>
              <div class="kpi-card kpi-warning"><div class="kpi-label">AR 61–90 Days</div><div class="kpi-value num">${inrNum(rb["61_90d"])}</div></div>
              <div class="kpi-card"><div class="kpi-label">AR &gt; 90 Days</div><div class="kpi-value num">${inrNum(rb.gt_90d)}</div></div>
            </div>
            <div class="table-wrap"><table class="data-table"><thead><tr><th>Side</th><th>Party</th><th>Bill Ref</th><th>Due Date</th><th class="text-right">Overdue</th><th class="text-right">Pending</th></tr></thead><tbody>${(data.bills || []).map((b) => `<tr><td>${esc(b.side)}</td><td>${esc(b.ledger_name)}</td><td class="num">${esc(b.bill_ref)}</td><td class="num">${esc(b.due_date)}</td><td class="num text-right">${b.overdue_days}d</td><td class="num text-right">${inrNum(b.pending_amount)}</td></tr>`).join("")}</tbody></table></div>
          `;
          lastPrintHtml = { title: "Receivables & Payables Ageing", subtitle: `As of ${data.as_of}`, html };
        }
        container.innerHTML = html;
      } catch (err) {
        container.innerHTML = `<div class="notice notice-danger">${esc(err.message || err)}</div>`;
      }
    },

    // Payroll
    async loadPayroll() {
      try {
        const [empsRes, runsRes] = await Promise.all([api(`/accounting/companies/${cid()}/payroll/employees`), api(`/accounting/companies/${cid()}/payroll/runs`)]);
        const emps = empsRes.employees || [];
        document.getElementById("employeesContainer").innerHTML = emps.length
          ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Code</th><th>Name</th><th>Dept</th><th class="text-right">Basic</th><th class="text-right">HRA</th><th>PF / ESI</th></tr></thead><tbody>${emps.map((e) => `<tr><td class="num">${esc(e.emp_code)}</td><td style="font-weight:600;">${esc(e.full_name)}</td><td>${esc(e.department)}</td><td class="num text-right">${inrNum(e.basic_pay)}</td><td class="num text-right">${inrNum(e.hra)}</td><td>${e.pf_applicable ? "PF" : "—"} / ${e.esi_applicable ? "ESI" : "—"}</td></tr>`).join("")}</tbody></table></div>`
          : '<div class="notice">No employees added yet. Add staff above or Seed Sample.</div>';

        const runs = runsRes.runs || [];
        document.getElementById("payrollRunsContainer").innerHTML = runs.length
          ? runs.map((r) => `
              <div class="card" style="background:var(--bg-subtle);margin-bottom:10px;">
                <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:8px;">
                  <div><strong>Month ${esc(r.month_yyyy_mm)}</strong> (${r.employee_count} Staff) · Gross ${inrNum(r.gross_total)} · Net Payable <strong style="color:var(--success);">${inrNum(r.net_payable_total)}</strong></div>
                  <div>${r.posted_voucher_id ? `<span class="badge badge-success">Posted ${esc(r.posted_voucher_id)}</span>` : `<button type="button" onclick="BooksTallyPro.postPayrollJournal('${esc(r.run_id)}')" class="btn btn-xs btn-success">Post Salary Journal</button>`}</div>
                </div>
                <div class="table-wrap"><table class="data-table"><thead><tr><th>Code</th><th>Name</th><th class="text-right">Gross</th><th class="text-right">EPF</th><th class="text-right">ESI</th><th class="text-right">PT</th><th class="text-right">Net Pay</th><th class="text-right action-col">Payslip</th></tr></thead><tbody>${(r.payslips || []).map((p) => `<tr><td class="num">${esc(p.emp_code)}</td><td>${esc(p.full_name)}</td><td class="num text-right">${inrNum(p.gross)}</td><td class="num text-right">${inrNum(p.epf_ee)}</td><td class="num text-right">${inrNum(p.esi_ee)}</td><td class="num text-right">${inrNum(p.pt)}</td><td class="num text-right" style="font-weight:700;">${inrNum(p.net_payable)}</td><td class="text-right action-col"><button type="button" onclick="BooksTallyPro.printPayslip('${esc(r.run_id)}','${esc(p.emp_code)}')" class="btn btn-xs">Payslip PDF</button></td></tr>`).join("")}</tbody></table></div>
              </div>
            `).join("")
          : '<div class="notice">No monthly payroll runs yet. Select month and click Compute Payroll.</div>';
      } catch (_e) {}
    },

    async saveEmployee(e) {
      e.preventDefault();
      await api(`/accounting/companies/${cid()}/payroll/employees`, { method: "POST", body: JSON.stringify({ emp_code: document.getElementById("empCode").value.trim(), full_name: document.getElementById("empName").value.trim(), department: document.getElementById("empDept").value.trim(), basic_pay: Number(document.getElementById("empBasic").value), hra: Number(document.getElementById("empHra").value || 0), conveyance: Number(document.getElementById("empConv").value || 0), pf_applicable: document.getElementById("empPf").checked, esi_applicable: document.getElementById("empEsi").checked }) });
      await this.loadPayroll();
    },

    async runPayroll() {
      try {
        const m = document.getElementById("payRunMonth").value || new Date().toISOString().slice(0, 7);
        const res = await api(`/accounting/companies/${cid()}/payroll/run`, { method: "POST", body: JSON.stringify({ month_yyyy_mm: m }) });
        msg("payrollFeedback", `Computed Payroll ${m}: ${res.employee_count} staff · Net Payable ${inrNum(res.net_payable_total)}.`, false);
        await this.loadPayroll();
      } catch (err) { msg("payrollFeedback", String(err.message || err), true); }
    },

    async postPayrollJournal(runId) {
      await api(`/accounting/companies/${cid()}/payroll/runs/${encodeURIComponent(runId)}/post-journal`, { method: "POST", body: JSON.stringify({}) });
      await core().syncWithBackend();
      await this.loadPayroll();
    },

    async printPayslip(runId, empCode) {
      const dto = await api(`/accounting/companies/${cid()}/payroll/payslip?run_id=${encodeURIComponent(runId)}&emp_code=${encodeURIComponent(empCode)}`);
      window.BooksProPrint?.openPayslipSheet(dto);
    },

    // F11 Controls, Forex, Split FY, RBAC & WhatsApp
    async loadControlsAndForex() {
      const [ctrl, fx] = await Promise.all([api(`/accounting/companies/${cid()}/controls`), api(`/accounting/companies/${cid()}/currencies`)]);
      if (document.getElementById("ctrlLockDate")) document.getElementById("ctrlLockDate").value = ctrl.books_locked_before || "";
      if (document.getElementById("ctrlGstType")) document.getElementById("ctrlGstType").value = ctrl.gst_reg_type || "REGULAR";
      if (document.getElementById("ctrlTan")) document.getElementById("ctrlTan").value = ctrl.tan_number || "";
      document.getElementById("currenciesContainer").innerHTML = `<div class="table-wrap"><table class="data-table"><thead><tr><th>Code</th><th>Symbol</th><th>Formal Name</th><th>Latest Std Rate (INR)</th></tr></thead><tbody>${(fx.currencies || []).map((c) => `<tr><td class="num" style="font-weight:700;">${esc(c.code)}</td><td>${esc(c.symbol)}</td><td>${esc(c.formal_name)}</td><td class="num">${c.latest_rate ? esc(c.latest_rate.std_rate) : "1.0000"}</td></tr>`).join("")}</tbody></table></div>`;
    },

    async saveControls(e) {
      e.preventDefault();
      try {
        await api(`/accounting/companies/${cid()}/controls`, { method: "PUT", body: JSON.stringify({ books_locked_before: document.getElementById("ctrlLockDate").value || "", gst_reg_type: document.getElementById("ctrlGstType").value, tan_number: document.getElementById("ctrlTan").value.trim().toUpperCase() }) });
        msg("controlsFeedback", "F11 Controls & Period Lock updated.", false);
      } catch (err) { msg("controlsFeedback", String(err.message || err), true); }
    },

    async saveForexRate(e) {
      e.preventDefault();
      await api(`/accounting/companies/${cid()}/currencies/rates`, { method: "POST", body: JSON.stringify({ code: document.getElementById("fxCode").value.trim().toUpperCase(), symbol: document.getElementById("fxSymbol").value.trim(), std_rate: Number(document.getElementById("fxRate").value) }) });
      await this.loadControlsAndForex();
    },

    async splitFinancialYear(e) {
      e.preventDefault();
      try {
        const res = await api(`/accounting/companies/${cid()}/split-fy`, { method: "POST", body: JSON.stringify({ split_date: document.getElementById("splitDate").value, new_company_name: document.getElementById("splitName").value.trim() }) });
        msg("splitFyFeedback", `Split Complete: New Company "${res.new_company_name}" (${res.new_company_id}) · Profit Carried ${inrNum(res.net_profit_carried)} · TB Variance: ${res.new_trial_balance_parity.variance}`, false);
      } catch (err) { msg("splitFyFeedback", String(err.message || err), true); }
    },

    async loadUsersRbac() {
      const res = await api(`/accounting/companies/${cid()}/users`);
      const users = res.users || [];
      document.getElementById("rbacUsersContainer").innerHTML = users.length
        ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Status</th><th class="text-right action-col">Test Role</th></tr></thead><tbody>${users.map((u) => `<tr><td style="font-weight:600;">${esc(u.username)}</td><td>${esc(u.email)}</td><td><span class="badge badge-info">${esc(u.role)}</span></td><td>${u.is_active ? "Active" : "Disabled"}</td><td class="text-right action-col"><button type="button" onclick="BooksTallyPro.staffSignInTest('${esc(u.email)}','${esc(u.role)}')" class="btn btn-xs">Switch Role</button></td></tr>`).join("")}</tbody></table></div>`
        : '<div class="notice">Only Owner login configured. Add Accountant, Data Entry, or CA Auditor users above.</div>';
    },

    async createStaffUser(e) {
      e.preventDefault();
      try {
        await api(`/accounting/companies/${cid()}/users`, { method: "POST", body: JSON.stringify({ username: document.getElementById("rbacUser").value.trim(), email: document.getElementById("rbacEmail").value.trim(), role: document.getElementById("rbacRole").value, pin: document.getElementById("rbacPin").value }) });
        msg("rbacFeedback", "Staff user role saved cleanly.", false);
        await this.loadUsersRbac();
      } catch (err) { msg("rbacFeedback", String(err.message || err), true); }
    },

    async staffSignInTest(email, role) {
      const pin = window.prompt(`Enter PIN for ${email} (${role}) — or Cancel to stay OWNER:`);
      if (!pin) return;
      try {
        const res = await api(`/accounting/companies/${cid()}/staff-login`, { method: "POST", body: JSON.stringify({ email, pin }) });
        window.__tallyStaffToken = res.staff_token;
        const badge = document.getElementById("staffRoleBadge");
        if (badge) badge.textContent = res.role;
        msg("rbacFeedback", `Active session switched to ${res.username} (${res.role}). RBAC guards enforced live.`, false);
      } catch (err) { alert(String(err.message || err)); }
    },

    async shareWhatsApp(docType, docId) {
      if (!docId) return;
      try {
        const res = await api(`/accounting/companies/${cid()}/whatsapp-share`, { method: "POST", body: JSON.stringify({ doc_type: docType, doc_id: docId }) });
        window.open(res.wa_me_url, "_blank", "noopener,noreferrer");
      } catch (err) { alert(String(err.message || err)); }
    },
  };
})();
