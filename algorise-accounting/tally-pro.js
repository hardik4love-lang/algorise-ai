/* Algorise BooksOS TallyPro Frontend Module — Full Tally.ERP 9 (6.6) & TallyPrime (1.0–6.0) UI Controllers */
(function () {
  "use strict";

  let ordersCache = [];
  let alterDraft = null;
  let lastBsLayout = "vertical";
  let lastPrintHtml = { title: "", subtitle: "", html: "" };
  let _lastProSelectEpoch = -1;
  const _tabCache = new Map();
  const cloneObj = typeof structuredClone === "function" ? structuredClone : (o) => JSON.parse(JSON.stringify(o));

  function clearTabCache(prefix) {
    if (!prefix) { _tabCache.clear(); return; }
    for (const k of _tabCache.keys()) {
      if (k.startsWith(prefix)) _tabCache.delete(k);
    }
  }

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

    setLastPrintHtml(title, subtitle, html) {
      lastPrintHtml = { title: title || "Report", subtitle: subtitle || "", html: html || "" };
    },

    onRenderAll() {
      const st = core().getState() || {};
      const lEpoch = `${st._ledgerEpoch || 0}|${(st.stockItems || []).length}`;
      if (_lastProSelectEpoch !== lEpoch) {
        _lastProSelectEpoch = lEpoch;
        const itemNames = (st.stockItems || []).map((i) => i.name);
        const partyNames = (st.ledgers || []).map((l) => l.name);
        const bankNames = (st.ledgers || []).filter((l) => l.parentGroup === "Bank Accounts" || l.parentGroup === "Bank OD A/c").map((l) => l.name);

        for (const id of ["ordItem", "sjItem", "btItem", "plItem", "bomFgItem", "bomRmItem", "phyItem"]) {
          fillSelect(id, itemNames, "Goods Supply");
        }
        fillSelect("intPartySelect", partyNames, "Patel Silk Emporium");
        fillSelect("fxSettleParty", partyNames, "Patel Silk Emporium");
        fillSelect("brsBankSelect", bankNames.length ? bankNames : ["HDFC Bank Current A/c"], "HDFC Bank Current A/c");
        fillSelect("chqBankSelect", bankNames.length ? bankNames : ["HDFC Bank Current A/c"], "HDFC Bank Current A/c");
        fillSelect("fxSettleBank", bankNames.length ? bankNames : ["HDFC Bank Current A/c"], "HDFC Bank Current A/c");
        const paySel = document.getElementById("payBankSelect");
        if (paySel) {
          const prev = paySel.value;
          paySel.innerHTML = `<option value="">Salary Payable (Accrual)</option>${bankNames.map((b) => `<option value="${esc(b)}">${esc(b)}</option>`).join("")}`;
          if (prev) paySel.value = prev;
        }
      }

      const payMonth = document.getElementById("payRunMonth");
      if (payMonth && !payMonth.value) payMonth.value = new Date().toISOString().slice(0, 7);
      const ordDt = document.getElementById("ordDate");
      if (ordDt && !ordDt.value) ordDt.value = core().isoToday ? core().isoToday() : new Date().toISOString().slice(0, 10);
      const sjDt = document.getElementById("sjDate");
      if (sjDt && !sjDt.value) sjDt.value = core().isoToday ? core().isoToday() : new Date().toISOString().slice(0, 10);
      clearTabCache();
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
        window.BooksToast?.success("Sample company populated with GST invoices, stock, godowns, BRS, TDS 26Q, payroll & budgets.");
      } catch (err) {
        window.BooksToast?.error(String(err.message || err));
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
        const rawSess = localStorage.getItem("algorise_books_session_v2") || localStorage.getItem("algorise_booksos_session");
        if (st && rawSess) {
          const sess = JSON.parse(rawSess || "{}");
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
        window.BooksToast?.success(`Exported booksos_${report}_${cid()}.csv`);
      } catch (err) { window.BooksToast?.error(String(err.message || err)); }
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
              const canChallan = o.status === "OPEN" && (o.order_type === "SALES_ORDER" || o.order_type === "PURCHASE_ORDER" || o.order_type === "QUOTATION");
              const nextChallan = o.order_type === "PURCHASE_ORDER" ? "RECEIPT_NOTE" : "DELIVERY_NOTE";
              const nextInv = (o.order_type === "SALES_ORDER" || o.order_type === "DELIVERY_NOTE" || o.order_type === "QUOTATION") ? "SALES" : "PURCHASE";
              const canInvoice = o.status === "OPEN" && ["QUOTATION", "SALES_ORDER", "PURCHASE_ORDER", "DELIVERY_NOTE", "RECEIPT_NOTE"].includes(o.order_type);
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

    orderDraftItems: [],

    addOrderDraftItem() {
      const itName = document.getElementById("ordItem").value;
      const found = (core().getState().stockItems || []).find((s) => s.name === itName);
      this.orderDraftItems.push({
        item_name: itName,
        qty: Number(document.getElementById("ordQty").value || 1),
        rate: Number(document.getElementById("ordRate").value || 0),
        gst_rate: found ? Number(found.gst_rate || 5) : 5,
        hsn_code: found ? (found.hsn_code || "5407") : "5407",
        unit: found ? (found.base_unit || "Nos") : "Nos",
        godown: document.getElementById("ordGodown").value.trim() || "Main Location",
      });
      this.renderOrderDraftItems();
    },

    rmOrderDraftItem(idx) {
      this.orderDraftItems.splice(idx, 1);
      this.renderOrderDraftItems();
    },

    renderOrderDraftItems() {
      const box = document.getElementById("orderDraftItemsBox");
      if (!box) return;
      if (!this.orderDraftItems.length) { box.classList.add("hidden"); box.innerHTML = ""; return; }
      box.classList.remove("hidden");
      box.innerHTML = `<div class="table-wrap"><table class="data-table"><thead><tr><th>Staged Item</th><th class="text-right">Qty</th><th class="text-right">Rate</th><th class="text-right">Action</th></tr></thead><tbody>${this.orderDraftItems.map((r, i) => `<tr><td>${esc(r.item_name)}</td><td class="num text-right">${esc(r.qty)} ${esc(r.unit)}</td><td class="num text-right">${inrNum(r.rate)}</td><td class="text-right"><button type="button" onclick="BooksTallyPro.rmOrderDraftItem(${i})" class="btn btn-xs" style="color:var(--danger);">Remove</button></td></tr>`).join("")}</tbody></table></div>`;
    },

    async submitOrder(e) {
      e.preventDefault();
      const itName = document.getElementById("ordItem").value;
      const found = (core().getState().stockItems || []).find((s) => s.name === itName);
      const fallbackRow = { item_name: itName, qty: Number(document.getElementById("ordQty").value), rate: Number(document.getElementById("ordRate").value), gst_rate: found ? Number(found.gst_rate || 5) : 5, hsn_code: found ? (found.hsn_code || "5407") : "5407", unit: found ? (found.base_unit || "Nos") : "Nos", godown: document.getElementById("ordGodown").value.trim() || "Main Location" };
      const items = this.orderDraftItems.length ? this.orderDraftItems : [fallbackRow];
      try {
        await api(`/accounting/companies/${cid()}/orders`, {
          method: "POST",
          body: JSON.stringify({
            order_type: document.getElementById("ordType").value,
            doc_no: document.getElementById("ordNo").value.trim() || null,
            doc_date: document.getElementById("ordDate").value || null,
            party_name: document.getElementById("ordParty").value.trim(),
            items,
          }),
        });
        this.orderDraftItems = [];
        this.renderOrderDraftItems();
        msg("ordersFeedback", `Order / Challan created (${items.length} item line${items.length > 1 ? "s" : ""}).`, false);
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
      alterDraft = cloneObj(v);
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

    cancelVoucher(voucherId) {
      window.BooksUI?.openActionModal({
        title: "Cancel Voucher (MCA Rule 11g)",
        subtitle: "Cancellation preserves an immutable audit trail entry without erasing the voucher number.",
        submitLabel: "Confirm Cancellation",
        danger: true,
        fields: [{ name: "reason", label: "Cancellation Reason *", value: "Incorrect entry", required: true }],
        async onSubmit(vals) {
          await api(`/accounting/companies/${cid()}/vouchers/${encodeURIComponent(voucherId)}/cancel`, { method: "POST", body: JSON.stringify({ reason: vals.reason }) });
          await core().syncWithBackend();
          window.BooksToast?.warn("Voucher cancelled cleanly with MCA Rule 11g audit trail.");
        },
      });
    },

    async maturePdc(voucherId) {
      try {
        await api(`/accounting/companies/${cid()}/vouchers/${encodeURIComponent(voucherId)}/regularize`, { method: "POST", body: JSON.stringify({}) });
        await core().syncWithBackend();
        await this.loadPdcRegister();
        window.BooksToast?.success("PDC matured into live posting.");
      } catch (err) { window.BooksToast?.error(String(err.message || err)); }
    },

    // Banking: BRS & Cheques
    renderBankingAccountsStrip(activeBank) {
      const strip = document.getElementById("bankingAccountsStrip");
      if (!strip) return;
      const st = core().getState() || {};
      const ledgers = (st.ledgers || []).filter((l) => ["Bank Accounts", "Bank OD A/c", "Cash-in-Hand"].includes(l.parentGroup));
      if (!ledgers.length) { strip.innerHTML = ""; return; }
      const balMap = {};
      for (const l of ledgers) balMap[l.name] = (l.openingDrCr === "DR" ? 1 : -1) * Number(l.openingPaise || 0);
      for (const v of st.vouchers || []) {
        if (v.status === "CANCELLED" || v.isPdc) continue;
        for (const e of v.entries || []) {
          if (e.ledgerName in balMap) balMap[e.ledgerName] += (e.drCr === "DR" ? 1 : -1) * Number(e.amountPaise || 0);
        }
      }
      strip.innerHTML = `<div class="accounts-strip-grid">${ledgers.map((l) => {
        const net = (balMap[l.name] || 0) / 100;
        const isBank = l.parentGroup !== "Cash-in-Hand";
        const isActive = l.name === activeBank;
        return `<button type="button" onclick="${isBank ? `const s=document.getElementById('brsBankSelect'); if(s){s.value='${esc(l.name)}'; BooksTallyPro.loadBrs();}` : `BooksCore.openLedgerDrawer('${esc(l.name)}')`}" class="acct-mini-card" style="text-align:left;${isActive ? "border-color:var(--brand);background:var(--brand-soft);" : ""}">
          <div style="font-size:10.5px;color:var(--text-muted);font-weight:700;text-transform:uppercase;">${esc(l.parentGroup)}</div>
          <div style="font-weight:700;font-size:12.5px;margin:2px 0;">${esc(l.name)}</div>
          <div class="num" style="font-weight:800;font-size:14px;color:${net >= 0 ? "var(--success)" : "var(--danger)"};">${inrNum(Math.abs(net))} ${net >= 0 ? "Dr" : "Cr"}</div>
        </button>`;
      }).join("")}</div>`;
    },

    async loadBrs() {
      const bank = document.getElementById("brsBankSelect")?.value || "HDFC Bank Current A/c";
      this.renderBankingAccountsStrip(bank);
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

    createBankFeedVoucher(feedId) {
      const ledgers = (core().getState().ledgers || []).map((l) => l.name);
      if (!ledgers.includes("Bank Charges")) ledgers.unshift("Bank Charges");
      window.BooksUI?.openActionModal({
        title: "Auto-Post Voucher from Bank Line",
        subtitle: "Choose the matching expense, income, or party account to offset this bank statement row.",
        submitLabel: "Post Bank Voucher",
        fields: [{ name: "contra_ledger", label: "Contra / Party / Expense Account *", type: "select", options: ledgers, value: "Bank Charges", required: true }],
        async onSubmit(vals) {
          await api(`/accounting/companies/${cid()}/banking/brs/feed/${feedId}/create-voucher`, { method: "POST", body: JSON.stringify({ contra_ledger: vals.contra_ledger }) });
          await core().syncWithBackend();
          await window.BooksTallyPro.loadBrs();
          window.BooksToast?.success(`Posted bank feed entry to ${vals.contra_ledger}`);
        },
      });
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
      try {
        const fromNo = Number(document.getElementById("chqFrom").value);
        const toNo = Number(document.getElementById("chqTo").value);
        await api(`/accounting/companies/${cid()}/banking/cheque-books`, { method: "POST", body: JSON.stringify({ bank_ledger: document.getElementById("chqBankSelect").value, cheque_from: fromNo, cheque_to: toNo }) });
        msg("chequeFeedback", `Issued cheque book leaves #${fromNo} to #${toNo}.`, false);
        await this.loadCheques();
      } catch (err) { msg("chequeFeedback", String(err.message || err), true); }
    },

    markChequeIssued(bank, no) {
      window.BooksUI?.openActionModal({
        title: `Issue Cheque #${no}`,
        subtitle: `Bank Account: ${bank}`,
        submitLabel: "Mark Issued",
        fields: [
          { name: "payee", label: "Payee Name *", value: "Supplier Textiles Pvt Ltd", required: true },
          { name: "amount", label: "Cheque Amount (₹) *", type: "number", step: "0.01", value: "25000", required: true },
          { name: "date", label: "Cheque Date *", type: "date", value: core().isoToday ? core().isoToday() : new Date().toISOString().slice(0, 10), required: true },
        ],
        async onSubmit(vals) {
          await api(`/accounting/companies/${cid()}/banking/cheques/${no}/status`, { method: "POST", body: JSON.stringify({ bank_ledger: bank, status: "ISSUED", payee_name: vals.payee, cheque_date: vals.date, amount: Number(vals.amount || 0) }) });
          await window.BooksTallyPro.loadCheques();
          window.BooksToast?.success(`Cheque #${no} issued to ${vals.payee}`);
        },
      });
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
      try {
        const name = document.getElementById("gdName").value.trim();
        await api(`/accounting/companies/${cid()}/godowns`, { method: "POST", body: JSON.stringify({ name, address: document.getElementById("gdAddress").value.trim() }) });
        document.getElementById("gdName").value = "";
        msg("godownFeedback", `Saved Godown "${name}".`, false);
        await this.loadStockModules();
      } catch (err) { msg("godownFeedback", String(err.message || err), true); }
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
      try {
        await api(`/accounting/companies/${cid()}/inventory/batches`, { method: "POST", body: JSON.stringify({ item_name: document.getElementById("btItem").value, batch_no: document.getElementById("btNo").value.trim(), godown: document.getElementById("btGodown").value.trim(), mfg_date: document.getElementById("btMfg").value, expiry_date: document.getElementById("btExp").value, opening_qty: Number(document.getElementById("btQty").value) }) });
        window.BooksToast?.success("Batch saved cleanly.");
        await this.loadBatches();
      } catch (err) { window.BooksToast?.error(String(err.message || err)); }
    },

    async loadPriceLevelsOptions() {
      const sel = document.getElementById("ivPriceLevel");
      if (!sel) return;
      const ck = `pl_opts:${cid()}`;
      try {
        const res = _tabCache.get(ck) || await api(`/accounting/companies/${cid()}/inventory/price-levels`);
        _tabCache.set(ck, res);
        const names = [...new Set((res.price_levels || []).map((p) => p.level_name).filter(Boolean))];
        const prev = sel.value;
        sel.innerHTML = `<option value="">Standard Rate</option>${names.map((n) => `<option value="${esc(n)}">${esc(n)} Price</option>`).join("")}`;
        if (prev && names.includes(prev)) sel.value = prev;
      } catch (_e) {}
    },

    async applyPriceLevelToDraft() {
      const level = document.getElementById("ivPriceLevel")?.value || "";
      if (!level) return;
      const rows = [...document.querySelectorAll("tr[data-iv-row]")];
      let updated = 0;
      for (const tr of rows) {
        const idx = Number(tr.getAttribute("data-iv-row"));
        const name = tr.querySelector('[data-iv-field="item_name"]')?.value?.trim();
        const qty = Number(tr.querySelector('[data-iv-field="qty"]')?.value || 1);
        if (!name) continue;
        try {
          const res = await api(`/accounting/companies/${cid()}/inventory/price-levels?level_name=${encodeURIComponent(level)}&item_name=${encodeURIComponent(name)}&qty=${encodeURIComponent(qty)}`);
          const resolvedRate = Number(res?.rate ?? res?.effective_rate ?? 0);
          if (resolvedRate > 0) {
            window.__books?.upItem(idx, "rate", resolvedRate);
            const rEl = tr.querySelector('[data-iv-field="rate"]');
            if (rEl) rEl.value = resolvedRate.toFixed(2);
            const disc = Number(res?.discount_pct || 0);
            if (disc >= 0) {
              window.__books?.upItem(idx, "discount_pct", disc);
              const dEl = tr.querySelector('[data-iv-field="discount_pct"]');
              if (dEl) dEl.value = String(disc);
            }
            updated++;
          }
        } catch (_e) {}
      }
      if (updated) window.BooksToast?.success(`Applied ${level} tier pricing to ${updated} item(s).`);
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
      try {
        await api(`/accounting/companies/${cid()}/inventory/price-levels`, { method: "POST", body: JSON.stringify({ level_name: document.getElementById("plName").value.trim(), item_name: document.getElementById("plItem").value, from_qty: Number(document.getElementById("plFromQty").value), rate: Number(document.getElementById("plRate").value), discount_pct: Number(document.getElementById("plDisc").value) }) });
        clearTabCache("pl_opts:");
        window.BooksToast?.success("Price level slab saved.");
        await this.loadPriceLevels();
      } catch (err) { window.BooksToast?.error(String(err.message || err)); }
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
      try {
        await api(`/accounting/companies/${cid()}/inventory/boms`, { method: "POST", body: JSON.stringify({ bom_name: document.getElementById("bomName").value.trim(), finished_item_name: document.getElementById("bomFgItem").value, components: [{ component_item: document.getElementById("bomRmItem").value, qty_per_unit: Number(document.getElementById("bomRmQty").value) }] }) });
        msg("mfgFeedback", "BOM Recipe created cleanly.", false);
        await this.loadBoms();
      } catch (err) { msg("mfgFeedback", String(err.message || err), true); }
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
      try {
        const res = await api(`/accounting/companies/${cid()}/inventory/physical-stock`, { method: "POST", body: JSON.stringify({ voucher_date: core().isoToday(), godown: "Main Location", counts: [{ item_name: document.getElementById("phyItem").value, physical_qty: Number(document.getElementById("phyQty").value) }] }) });
        const d = res.deltas[0];
        msg("phyFeedback", `Physical verification posted (${d.item_name}): Book ${d.book_qty} -> Physical ${d.physical_qty} (Variance ${d.variance_qty}).`, false);
        await core().syncWithBackend();
      } catch (err) { msg("phyFeedback", String(err.message || err), true); }
    },

    async loadInventoryAnalytics(type) {
      const mode = type || "summary";
      document.querySelectorAll("[data-kmode]").forEach((b) => {
        const on = b.getAttribute("data-kmode") === mode;
        b.className = on ? "btn btn-sm btn-primary" : "btn btn-sm";
      });
      const res = await api(`/accounting/companies/${cid()}/inventory/reports?type=${mode}`);
      const rows = mode === "reorder" ? (res.alerts || []) : (res.items || []);
      document.getElementById("stockAnalyticsContainer").innerHTML = rows.length
        ? `<div class="notice num" style="margin-bottom:10px;">Total Closing Valuation: <strong>${inrNum(res.total_closing_value || 0)}</strong></div><div class="table-wrap"><table class="data-table"><thead><tr><th>Item</th><th>HSN</th><th class="text-right">In</th><th class="text-right">Out</th><th class="text-right">Closing</th><th class="text-right">Avg Rate</th><th class="text-right">Value</th><th>${mode === "reorder" ? "Reorder Status" : "Ageing (0-30 / 31-60 / >90d)"}</th></tr></thead><tbody>${rows.map((r) => `<tr><td style="font-weight:600;">${esc(r.name)}</td><td class="num">${esc(r.hsn_code || "—")}</td><td class="num text-right">${esc(r.inward_qty ?? 0)}</td><td class="num text-right">${esc(r.outward_qty ?? 0)}</td><td class="num text-right">${esc(r.closing_qty ?? 0)}</td><td class="num text-right">${inrNum(r.avg_cost_rate)}</td><td class="num text-right">${inrNum(r.closing_value)}</td><td class="num">${r.ageing ? `${esc(r.ageing["0_30d"] ?? 0)} / ${esc(r.ageing["31_60d"] ?? 0)} / ${esc(r.ageing.gt_90d ?? 0)}` : `Shortfall: ${esc(r.shortfall ?? r.reorder_level ?? "Low")}`}</td></tr>`).join("")}</tbody></table></div>`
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
      try {
        await api(`/accounting/companies/${cid()}/interest-rules`, { method: "PUT", body: JSON.stringify({ ledger_name: document.getElementById("intPartySelect").value, rate_pct_pa: Number(document.getElementById("intRatePct").value) }) });
        window.BooksToast?.success("Interest rate rule saved & accrued balances updated.");
        await this.loadBillsAndInterest();
      } catch (err) { window.BooksToast?.error(String(err.message || err)); }
    },

    async postInterest(ledger, amt, side) {
      try {
        await api(`/accounting/companies/${cid()}/interest-post`, { method: "POST", body: JSON.stringify({ ledger_name: ledger, amount: amt, side }) });
        await core().syncWithBackend();
        await this.loadBillsAndInterest();
        window.BooksToast?.success(`Posted interest note for ${ledger}`);
      } catch (err) { window.BooksToast?.error(String(err.message || err)); }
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
      try {
        await api(`/accounting/companies/${cid()}/cost-centres`, { method: "POST", body: JSON.stringify({ category_name: document.getElementById("ccCat").value.trim(), name: document.getElementById("ccName").value.trim() }) });
        document.getElementById("ccName").value = "";
        window.BooksToast?.success("Cost centre created.");
        await this.loadCostCentres();
      } catch (err) { window.BooksToast?.error(String(err.message || err)); }
    },

    async loadBudgets(selectedId = null) {
      try {
        const res = await api(`/accounting/companies/${cid()}/budgets`);
        const bds = res.budgets || [];
        if (!bds.length) { document.getElementById("budgetsContainer").innerHTML = '<div class="notice">No budgets configured yet.</div>'; return; }
        const activeId = (selectedId && bds.some((b) => b.budget_id === selectedId)) ? selectedId : bds[0].budget_id;
        const latestVar = await api(`/accounting/companies/${cid()}/budgets/${encodeURIComponent(activeId)}/variance`);
        const selectorHtml = bds.length > 1
          ? `<select onchange="BooksTallyPro.loadBudgets(this.value)" class="select-sm" style="width:220px;">${bds.map((b) => `<option value="${esc(b.budget_id)}" ${b.budget_id === activeId ? "selected" : ""}>${esc(b.name)}</option>`).join("")}</select>`
          : "";
        document.getElementById("budgetsContainer").innerHTML = `<div class="notice" style="margin-bottom:10px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;"><span>Active Budget: <strong>${esc(latestVar.name)}</strong> (${esc(latestVar.period_from)} to ${esc(latestVar.period_to)})</span>${selectorHtml}</div><div class="table-wrap"><table class="data-table"><thead><tr><th>Scope</th><th>Target</th><th class="text-right">Budget</th><th class="text-right">Actual</th><th class="text-right">Variance</th><th class="text-center">Status</th></tr></thead><tbody>${latestVar.lines.map((l) => `<tr><td><span class="badge badge-neutral">${esc(l.target_type || "GROUP")}</span></td><td style="font-weight:600;">${esc(l.target_name)}</td><td class="num text-right">${inrNum(l.budget_amount)}</td><td class="num text-right">${inrNum(l.actual_amount)}</td><td class="num text-right">${inrNum(l.variance)} (${esc(l.variance_pct)}%)</td><td class="text-center"><span class="badge ${l.status === "WITHIN_BUDGET" ? "badge-success" : "badge-danger"}">${esc(l.status)}</span></td></tr>`).join("")}</tbody></table></div>`;
      } catch (err) { window.BooksToast?.error(String(err.message || err)); }
    },

    async createBudget(e) {
      e.preventDefault();
      try {
        const pWin = window.__tallyPeriod || {};
        const tType = document.getElementById("bdgTargetType")?.value || "GROUP";
        const created = await api(`/accounting/companies/${cid()}/budgets`, {
          method: "POST",
          body: JSON.stringify({
            name: document.getElementById("bdgName").value.trim(),
            period_from: pWin.from || "2026-04-01",
            period_to: pWin.to || "2027-03-31",
            lines: [{ target_type: tType, target_name: document.getElementById("bdgTarget").value.trim(), amount: Number(document.getElementById("bdgAmt").value) }],
          }),
        });
        window.BooksToast?.success("Budget variance computed.");
        await this.loadBudgets(created?.budget_id);
      } catch (err) { window.BooksToast?.error(String(err.message || err)); }
    },

    // Compliance: Live GSTR-2B, EWB JSON, GST Returns (RCM/CMP-08/Set-off/HSN), TDS 26Q, Audit Diffs
    async runLiveGstr2bMatch() {
      try {
        const purchases = (core().getState().vouchers || []).filter((v) => v.voucherType === "PURCHASE" && v.status === "POSTED");
        const ledMap = Object.fromEntries((core().getState().ledgers || []).map((l) => [l.name, l]));
        const booksRows = purchases.map((p) => {
          const partyLeg = (p.entries || []).find((e) => ledMap[e.ledgerName]?.parentGroup === "Sundry Creditors") || (p.entries || [])[0] || {};
          const gstin = ledMap[partyLeg.ledgerName]?.gstin || "24AABCN4411K1Z3";
          const taxAmt = (p.entries || []).filter((e) => /\b(cgst|sgst|igst|input)\b/i.test(e.ledgerName || "")).reduce((s, e) => s + Number(e.amountPaise || 0), 0) / 100;
          const totAmt = (p.entries || []).filter((e) => e.drCr === "DR").reduce((s, e) => s + Number(e.amountPaise || 0), 0) / 100;
          const taxable = Math.max(0, totAmt - taxAmt);
          return {
            supplier_gstin: gstin,
            invoice_no: String(p.voucherNo),
            invoice_date: p.date,
            taxable_value: Number(taxable.toFixed(2)),
            total_tax: Number(taxAmt.toFixed(2)),
          };
        });
        const booksPurchases = booksRows.length ? booksRows : [{ supplier_gstin: "24AABCN4411K1Z3", invoice_no: "PUR/26-27/0045", taxable_value: 20000, total_tax: 1000 }];

        let portalEntries = [];
        const rawJson = (document.getElementById("gstr2bPortalJsonInput")?.value || "").trim();
        if (rawJson) {
          portalEntries = JSON.parse(rawJson);
        } else {
          portalEntries = booksPurchases.map((b, idx) => ({
            supplier_gstin: b.supplier_gstin,
            invoice_no: String(b.invoice_no).replace(/^(?:INV|BILL|TAX)(?:\/\d{2,4}-\d{2,4})?[/-]?/i, "") || b.invoice_no || `2B-${idx + 1}`,
            invoice_date: b.invoice_date,
            taxable_value: b.taxable_value,
            total_tax: b.total_tax,
          }));
        }

        const res = await api(`/accounting/companies/${cid()}/reconcile-gstr2b`, {
          method: "POST",
          body: JSON.stringify({ books_purchases: booksPurchases, portal_2b_entries: portalEntries }),
        });
        const sm = res.summary || {};
        document.getElementById("gstr2bSummaryGrid").innerHTML = `
          <div class="kpi-card kpi-success"><div class="kpi-label">Auto-Matched</div><div class="kpi-value num">${sm.matched_count || 0}</div><div class="kpi-meta">of ${sm.total_books || booksPurchases.length} purchase bills</div></div>
          <div class="kpi-card kpi-warning"><div class="kpi-label">Value Mismatch</div><div class="kpi-value num">${sm.value_mismatch_count || 0}</div><div class="kpi-meta">Tax diff &gt; ₹2.00</div></div>
          <div class="kpi-card"><div class="kpi-label">Missing in 2B / Books</div><div class="kpi-value num">${sm.missing_in_2b_itc_risk_count || 0} / ${sm.missing_in_books_count || 0}</div><div class="kpi-meta">ITC Risk: ${inrNum(sm.itc_at_risk_amount || 0)}</div></div>
        `;
        const allRows = [
          ...(res.matched || []).map((r) => ({ ...r, badge: "badge-success", statusLabel: r.status || "MATCHED", notes: r.notes || `Matched (${r.match_mode || "EXACT"})` })),
          ...(res.value_mismatches || []).map((r) => ({ ...r, badge: "badge-warning", statusLabel: "MISMATCH", notes: `Tax diff ${inrNum(r.tax_diff)}` })),
          ...(res.missing_in_2b || []).map((r) => ({ ...r, supplier_gstin: r.supplier_gstin, books_invoice_no: r.books_invoice_no || r.invoice_no, portal_invoice_no: "—", badge: "badge-danger", statusLabel: "MISSING IN 2B", ims_action: r.ims_action || r.ims_recommendation || "HOLD_ITC", notes: `Hold ITC ${inrNum(r.books_tax)}` })),
          ...(res.missing_in_books || []).map((r) => ({ ...r, supplier_gstin: r.supplier_gstin, books_invoice_no: "—", portal_invoice_no: r.portal_invoice_no || r.invoice_no, badge: "badge-info", statusLabel: "MISSING IN BOOKS", ims_action: r.ims_action || r.ims_recommendation || "PENDING", notes: `Portal tax ${inrNum(r.portal_tax)}` })),
        ];
        document.getElementById("gstr2bBody").innerHTML = allRows.length
          ? allRows.map((r) => `<tr><td><span class="badge ${r.badge}">${esc(r.statusLabel)}</span></td><td class="num">${esc(r.supplier_gstin)}</td><td class="num">${esc(r.books_invoice_no || r.invoice_no || "—")}</td><td class="num">${esc(r.portal_invoice_no || r.invoice_no || "—")}</td><td><span class="badge badge-info">${esc(r.ims_action || "ACCEPT")}</span></td><td>${esc(r.notes || "")}</td></tr>`).join("")
          : '<tr><td colspan="6" class="text-center" style="padding:14px;color:var(--text-muted);">No purchase entries found to reconcile.</td></tr>';
        window.BooksToast?.success(`GSTR-2B reconciled: ${sm.matched_count || 0} matched, ITC at risk ${inrNum(sm.itc_at_risk_amount || 0)}`);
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
      const m = res.gst_setoff_matrix || {};
      const out = m.output_liability || {};
      const inp = m.input_credit || {};
      const cash = m.cash_payable || {};
      const cf = m.credit_carried_forward || {};
      const rcm = res.rcm_summary;
      const cmp = res.cmp08_quarterly;
      const hsn = res.hsn_summary_b2b_b2c || [];
      document.getElementById("gstTallyReturnsContainer").innerHTML = `
        <div class="kpi-grid">
          <div class="kpi-card kpi-brand"><div class="kpi-label">Rule 88A Net Cash GST Payable</div><div class="kpi-value num">${inrNum(cash.total)}</div><div class="kpi-meta">IGST ${inrNum(cash.igst)} · CGST ${inrNum(cash.cgst)} · SGST ${inrNum(cash.sgst)}</div></div>
          <div class="kpi-card kpi-warning"><div class="kpi-label">RCM 3.1(d) Cash Tax / ITC</div><div class="kpi-value num">${inrNum(rcm.cash_liability_3_1_d)}</div><div class="kpi-meta">Taxable RCM Inward: ${inrNum(rcm.taxable_inward_rcm)}</div></div>
          <div class="kpi-card"><div class="kpi-label">CMP-08 Composition Tax</div><div class="kpi-value num">${inrNum(cmp.tax_payable_cmp08)}</div><div class="kpi-meta">Scheme: ${esc(cmp.gst_reg_type)} (${esc(cmp.composition_rate_pct)}%)</div></div>
        </div>
        <div class="table-wrap"><table class="data-table"><thead><tr><th>GST Head</th><th class="text-right">Output Tax</th><th class="text-right">Available ITC</th><th class="text-right">Net Cash Payable</th><th class="text-right">ITC Carried Forward</th></tr></thead><tbody>
          ${["igst", "cgst", "sgst"].map((h) => `<tr><td style="font-weight:700;">${h.toUpperCase()}</td><td class="num text-right">${inrNum(out[h])}</td><td class="num text-right">${inrNum(inp[h])}</td><td class="num text-right" style="font-weight:700;color:var(--brand);">${inrNum(cash[h])}</td><td class="num text-right" style="color:var(--success);">${inrNum(cf[h])}</td></tr>`).join("")}
        </tbody></table></div>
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
        ${(tds.challans || []).length ? `<div style="margin-top:10px;"><strong style="font-size:12px;">ITNS 281 Paid Challans</strong><div class="table-wrap" style="margin-top:6px;"><table class="data-table"><thead><tr><th>Challan Date</th><th>BSR / Serial</th><th>Qtr · Section</th><th class="text-right">Amount Paid</th></tr></thead><tbody>${tds.challans.map((ch) => `<tr><td class="num">${esc(ch.challan_date)}</td><td class="num">${esc(ch.bsr_code)} / ${esc(ch.challan_serial_no)}</td><td class="num">${esc(ch.quarter)} · ${esc(ch.section_code)}</td><td class="num text-right" style="font-weight:700;">${inrNum(ch.amount)}</td></tr>`).join("")}</tbody></table></div></div>` : ""}
      `;
      const tcsEl = document.getElementById("tcsRegisterContainer");
      if (tcsEl) {
        const tcsRows = tcs.entries || [];
        const tcsTot = tcsRows.reduce((s, r) => s + Number(r.tcs_amount || 0), 0);
        tcsEl.innerHTML = tcsRows.length
          ? `<div style="display:flex;justify-content:space-between;align-items:center;margin:6px 0 8px;"><strong style="font-size:12.5px;">TCS Collected Register (Sec 206C · Total ${inrNum(tcsTot)})</strong></div><div class="table-wrap"><table class="data-table"><thead><tr><th>Date</th><th>Qtr</th><th>Buyer Ledger</th><th class="text-right">Receipt Base</th><th class="text-right">Rate %</th><th class="text-right">TCS Collected</th></tr></thead><tbody>${tcsRows.map((x) => `<tr><td class="num">${esc(x.collection_date)}</td><td>${esc(x.quarter)}</td><td style="font-weight:600;">${esc(x.buyer_ledger)}</td><td class="num text-right">${inrNum(x.receipt_amount)}</td><td class="num text-right">${esc(x.tcs_rate_pct)}%</td><td class="num text-right" style="font-weight:700;">${inrNum(x.tcs_amount)}</td></tr>`).join("")}</tbody></table></div>`
          : '<div class="notice">No TCS 206C collections recorded yet. Expand "+ Record TCS Collection" above when collecting over ₹50L.</div>';
      }
    },

    async submitTcsEntry(e) {
      e.preventDefault();
      try {
        const sec = document.getElementById("tcsSection")?.value || "206C_1H";
        const rateMap = { "206C_1H": "0.10", "206C_SCRAP": "1.00", "206C_TIMBER": "2.50" };
        const res = await api(`/accounting/companies/${cid()}/tcs/record`, {
          method: "POST",
          body: JSON.stringify({
            buyer_ledger: document.getElementById("tcsBuyer").value.trim(),
            receipt_amount: Number(document.getElementById("tcsBaseAmt").value || 0),
            tcs_rate_pct: rateMap[sec] || "0.10",
            is_pan_available: true,
          }),
        });
        msg("tdsFeedback", `Posted TCS ${res.tcs_id}: ₹${res.tcs_amount} to TCS Payable.`, false);
        await core().syncWithBackend();
        await this.loadTdsTcs();
      } catch (err) { msg("tdsFeedback", String(err.message || err), true); }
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

    recordItns281(tdsId, sec, qtr) {
      window.BooksUI?.openActionModal({
        title: `Pay ITNS 281 Challan (${sec} · ${qtr})`,
        subtitle: "Enter bank BSR & challan serial details to clear TDS payable.",
        submitLabel: "Record ITNS 281 Payment",
        fields: [
          { name: "bsr", label: "7-Digit Bank BSR Code *", value: "0510308", required: true },
          { name: "serial", label: "Challan Serial No *", value: "00452", required: true },
        ],
        async onSubmit(vals) {
          await api(`/accounting/companies/${cid()}/tds/challan`, { method: "POST", body: JSON.stringify({ bsr_code: vals.bsr, challan_serial_no: vals.serial, section_code: sec, quarter: qtr, tds_ids: [tdsId] }) });
          await core().syncWithBackend();
          await window.BooksTallyPro.loadTdsTcs();
          window.BooksToast?.success(`Recorded ITNS 281 Challan #${vals.serial}`);
        },
      });
    },

    async loadAuditDiffs() {
      try {
        const res = await api(`/accounting/companies/${cid()}/audit-trail/diffs?limit=50`);
        const diffs = res.diffs || [];
        document.getElementById("auditDiffsBody").innerHTML = diffs.map((d) => {
          const fText = (d.changed_fields || []).slice(0, 4).map((c) => `${c.field}: ${JSON.stringify(c.before)} → ${JSON.stringify(c.after)}`).join(" · ");
          const ld = d.line_diffs && (d.line_diffs.before_lines || d.line_diffs.after_lines)
            ? `Lines: ${(d.line_diffs.before_lines || []).length} → ${(d.line_diffs.after_lines || []).length}`
            : "";
          const summary = [fText, ld].filter(Boolean).join(" · ") || "Created / Immutable seal";
          return `<tr><td class="num">#${d.block_index}</td><td class="num">${esc(String(d.timestamp_utc || "").slice(0, 19))}</td><td><span class="badge badge-info">${esc(d.action)}</span></td><td class="num">${esc(d.entity_id)}</td><td style="font-size:11px;">${esc(summary)}</td><td class="num">${esc(String(d.block_hash || "").slice(0, 14))}...</td></tr>`;
        }).join("");
      } catch (_e) {}
    },

    setBsLayout(mode) {
      lastBsLayout = mode === "horizontal" ? "horizontal" : "vertical";
      const c = document.getElementById("reportContainer");
      if (c) this.renderFinancialReport("bs", c);
    },

    toggleReportDetail() {
      window.__tallyReportDetailed = window.__tallyReportDetailed === undefined ? false : !window.__tallyReportDetailed;
      const tab = window.__activeReportTab || "bs";
      const c = document.getElementById("reportContainer");
      if (c && ["pnl", "bs"].includes(tab)) this.renderFinancialReport(tab, c);
      core().renderRightFKeyRail?.();
      window.BooksToast?.show(window.__tallyReportDetailed === false ? "Switched to Condensed Group view (Alt+F1)" : "Switched to Detailed Ledger view (Alt+F1)", "info", { durationMs: 2200 });
    },

    // Full Tally Financial Reports
    async renderFinancialReport(tab, container) {
      const isDetailed = window.__tallyReportDetailed !== false;
      const pWin = window.__tallyPeriod || {};
      const qs = new URLSearchParams({ report: tab });
      if (pWin.from) qs.set("date_from", pWin.from);
      if (pWin.to) qs.set("date_to", pWin.to);
      try {
        const qsFf = new URLSearchParams(qs);
        qsFf.set("report", "fundsflow");
        const [data, ff] = tab === "cashflow"
          ? await Promise.all([
              api(`/accounting/companies/${cid()}/reports/financials?${qs.toString()}`),
              api(`/accounting/companies/${cid()}/reports/financials?${qsFf.toString()}`),
            ])
          : [await api(`/accounting/companies/${cid()}/reports/financials?${qs.toString()}`), null];
        let html = "";
        if (tab === "pnl") {
          const sumGroup = (arr, title) => {
            if (!isDetailed) {
              const tot = (arr || []).reduce((s, x) => s + Number(x.amount || 0), 0);
              return tot > 0 ? [{ ledger_name: title, amount: tot, strong: true, expandOnClick: true }] : [];
            }
            return arr || [];
          };
          const drLines = [
            { ledger_name: "Opening Stock", amount: data.opening_stock },
            ...sumGroup(data.sections.purchases, "Purchase Accounts (Alt+F1 to expand)"),
            ...sumGroup(data.sections.direct_expenses, "Direct Expenses"),
            ...(Number(data.gross_profit || 0) >= 0 ? [{ ledger_name: "Gross Profit c/d", amount: data.gross_profit, strong: true }] : []),
            ...sumGroup(data.sections.indirect_expenses, "Indirect Expenses (Alt+F1 to expand)"),
            ...(Number(data.net_profit || 0) >= 0 ? [{ ledger_name: "Net Profit (Transferred to Capital)", amount: data.net_profit, highlight: true }] : []),
          ];
          const crLines = [
            ...sumGroup(data.sections.sales, "Sales Accounts (Alt+F1 to expand)"),
            ...sumGroup(data.sections.direct_incomes, "Direct Incomes"),
            { ledger_name: "Closing Stock", amount: data.closing_stock },
            ...(Number(data.gross_profit || 0) >= 0 ? [{ ledger_name: "Gross Profit b/d", amount: data.gross_profit, strong: true }] : []),
            ...sumGroup(data.sections.indirect_incomes, "Indirect Incomes"),
            ...(Number(data.net_profit || 0) < 0 ? [{ ledger_name: "Net Loss", amount: Math.abs(Number(data.net_profit || 0)), highlight: true }] : []),
          ];
          const rowHtml = (l) => `<tr class="${l.strong || l.highlight ? "group-parent-row" : ""} ${l.parent_group || l.expandOnClick ? "clickable-row" : ""}" ${l.expandOnClick ? `onclick="BooksTallyPro.toggleReportDetail()"` : l.parent_group ? `onclick="BooksCore.openLedgerDrawer('${esc(l.ledger_name)}')"` : ""}><td>${esc(l.ledger_name)}${l.parent_group ? ` <span style="font-size:10px;color:var(--text-muted);">(${esc(l.parent_group)})</span>` : ""}</td><td class="num text-right" style="${l.highlight ? "color:var(--brand);" : ""}">${inrNum(l.amount)}</td></tr>`;
          html = `
            <div style="display:flex;justify-content:flex-end;margin-bottom:8px;"><button type="button" onclick="BooksTallyPro.toggleReportDetail()" class="btn btn-xs">${isDetailed ? "Alt+F1: Condensed View" : "Alt+F1: Detailed Ledgers"}</button></div>
            <div class="kpi-grid" style="margin-bottom:12px;">
              <div class="kpi-card"><div class="kpi-label">Sales Turnover</div><div class="kpi-value num">${inrNum(data.sales_total)}</div></div>
              <div class="kpi-card"><div class="kpi-label">Purchases + Direct</div><div class="kpi-value num">${inrNum(Number(data.purchase_total) + Number(data.direct_expense_total))}</div></div>
              <div class="kpi-card kpi-success"><div class="kpi-label">Gross Profit</div><div class="kpi-value num">${inrNum(data.gross_profit)}</div><div class="kpi-meta">Closing Stock: ${inrNum(data.closing_stock)}</div></div>
              <div class="kpi-card kpi-brand"><div class="kpi-label">Net Profit</div><div class="kpi-value num">${inrNum(data.net_profit)}</div></div>
            </div>
            <div class="t-account-grid">
              <div class="table-wrap"><table class="data-table"><thead><tr><th>Particulars (Debit / Expenses)</th><th class="text-right">Amount</th></tr></thead><tbody>${drLines.map(rowHtml).join("")}</tbody></table></div>
              <div class="table-wrap"><table class="data-table"><thead><tr><th>Particulars (Credit / Income)</th><th class="text-right">Amount</th></tr></thead><tbody>${crLines.map(rowHtml).join("")}</tbody></table></div>
            </div>
          `;
          lastPrintHtml = { title: "Trading & Profit and Loss Account (T-Format)", subtitle: `Opening Stock ${inrNum(data.opening_stock)} · Closing Stock ${inrNum(data.closing_stock)}`, html };
        } else if (tab === "bs") {
          const buildGroupRows = (groupMap) => Object.entries(groupMap || {}).flatMap(([g, rows]) => {
            const gTotal = (rows || []).reduce((s, r) => s + Number(r.amount || 0), 0);
            const grpRow = `<tr class="group-parent-row clickable-row" onclick="BooksTallyPro.toggleReportDetail()"><td>${esc(g)} (${rows.length})</td><td class="num text-right">${inrNum(gTotal)}</td></tr>`;
            if (!isDetailed) return [grpRow];
            return [grpRow, ...rows.map((r) => `<tr class="clickable-row" onclick="BooksCore.openLedgerDrawer('${esc(r.ledger_name)}')"><td style="padding-left:20px;">${esc(r.ledger_name)}</td><td class="num text-right">${inrNum(r.amount)}</td></tr>`)];
          }).join("");
          const liabRows = buildGroupRows(data.liabilities_by_group);
          const assetRows = buildGroupRows(data.assets_by_group);
          const liabTable = `<div class="table-wrap"><table class="data-table"><thead><tr><th>Sources / Liabilities (Click ledger to drill)</th><th class="text-right">Amount</th></tr></thead><tbody>${liabRows}<tr class="group-parent-row"><td>Net Profit (Retained)</td><td class="num text-right">${inrNum(data.net_profit)}</td></tr></tbody></table></div>`;
          const assetTable = `<div class="table-wrap"><table class="data-table"><thead><tr><th>Application / Assets (Click ledger to drill)</th><th class="text-right">Amount</th></tr></thead><tbody>${assetRows}</tbody></table></div>`;
          const gridStyle = lastBsLayout === "horizontal" ? "grid-template-columns:repeat(auto-fit,minmax(280px,1fr));" : "grid-template-columns:minmax(0,1fr);";
          html = `
            <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:12px;">
              <div class="notice num" style="flex:1;">Sources: <strong>${inrNum(data.total_liabilities_and_equity)}</strong> · Assets: <strong>${inrNum(data.total_assets)}</strong> · Variance: <strong>${inrNum(data.difference)}</strong></div>
              <div style="display:flex;gap:4px;">
                <button type="button" onclick="BooksTallyPro.toggleReportDetail()" class="btn btn-sm">${isDetailed ? "Condensed" : "Alt+F1 Detailed"}</button>
                <button type="button" onclick="BooksTallyPro.setBsLayout('horizontal')" class="btn btn-sm ${lastBsLayout === "horizontal" ? "btn-primary" : ""}">Horizontal T-View</button>
                <button type="button" onclick="BooksTallyPro.setBsLayout('vertical')" class="btn btn-sm ${lastBsLayout === "vertical" ? "btn-primary" : ""}">Vertical Schedule III</button>
              </div>
            </div>
            <div style="display:grid;${gridStyle}gap:14px;">${liabTable}${assetTable}</div>
          `;
          lastPrintHtml = { title: `Balance Sheet (${lastBsLayout === "horizontal" ? "T-Format" : "Schedule III"})`, subtitle: `As of ${data.as_of}`, html };
        } else if (tab === "cashflow") {
          const flows = [
            { label: "Operating", val: Number(data.operating.net || 0), color: "var(--brand)" },
            { label: "Investing", val: Number(data.investing.net || 0), color: "var(--warning)" },
            { label: "Financing", val: Number(data.financing.net || 0), color: "var(--success)" },
            { label: "Working Cap", val: Number(ff.net_working_capital || 0), color: "#6366F1" },
          ];
          const maxF = Math.max(1000, ...flows.map((f) => Math.abs(f.val)));
          const barsSvg = `<svg viewBox="0 0 560 124" style="width:100%;height:auto;margin-top:12px;background:var(--bg-subtle);border:1px solid var(--border);border-radius:8px;padding:8px;">
            ${flows.map((f, i) => {
              const y = 14 + i * 26;
              const w = Math.max(6, (Math.abs(f.val) / maxF) * 220);
              return `<text x="10" y="${y + 12}" font-size="11" font-weight="600" fill="var(--text-primary)">${f.label}</text><rect x="112" y="${y}" width="${w.toFixed(1)}" height="16" rx="4" fill="${f.val < 0 ? "var(--danger)" : f.color}" /><text x="${120 + w}" y="${y + 12}" font-size="11" font-weight="700" fill="var(--text-primary)">${inrNum(f.val)}</text>`;
            }).join("")}
          </svg>`;
          html = `
            <div class="kpi-grid">
              <div class="kpi-card kpi-brand"><div class="kpi-label">Operating Cash Flow</div><div class="kpi-value num">${inrNum(data.operating.net)}</div><div class="kpi-meta">In ${inrNum(data.operating.inflow)} / Out ${inrNum(data.operating.outflow)}</div></div>
              <div class="kpi-card"><div class="kpi-label">Investing Cash Flow</div><div class="kpi-value num">${inrNum(data.investing.net)}</div></div>
              <div class="kpi-card"><div class="kpi-label">Financing Cash Flow</div><div class="kpi-value num">${inrNum(data.financing.net)}</div></div>
              <div class="kpi-card kpi-success"><div class="kpi-label">Net Working Capital</div><div class="kpi-value num">${inrNum(ff.net_working_capital)}</div><div class="kpi-meta">CA ${inrNum(ff.current_assets)} / CL ${inrNum(ff.current_liabilities)}</div></div>
            </div>
            ${barsSvg}
          `;
          lastPrintHtml = { title: "Cash Flow & Funds Flow Statement", subtitle: "Operating, Investing, Financing & Working Capital", html };
        } else if (tab === "ratios") {
          const gp = Math.max(0, Math.min(100, Number(data.gross_profit_pct || 0)));
          const np = Math.max(0, Math.min(100, Number(data.net_profit_pct || 0)));
          html = `
            <div class="kpi-grid">
              <div class="kpi-card kpi-brand"><div class="kpi-label">Working Capital</div><div class="kpi-value num">${inrNum(data.working_capital)}</div></div>
              <div class="kpi-card"><div class="kpi-label">Current / Quick Ratio</div><div class="kpi-value num">${esc(data.current_ratio)}x / ${esc(data.quick_ratio)}x</div></div>
              <div class="kpi-card"><div class="kpi-label">Debt-Equity Ratio</div><div class="kpi-value num">${esc(data.debt_equity_ratio)}x</div></div>
              <div class="kpi-card kpi-success"><div class="kpi-label">GP % / NP % / ROI %</div><div class="kpi-value num">${esc(data.gross_profit_pct)}% / ${esc(data.net_profit_pct)}%</div><div class="kpi-meta">ROI: ${esc(data.roi_pct)}% · Inv Turnover: ${esc(data.inventory_turnover)}x</div></div>
            </div>
            <div class="card" style="background:var(--bg-subtle);margin-top:12px;">
              <div style="font-size:12px;font-weight:700;margin-bottom:8px;">Profitability Margins</div>
              <div style="margin-bottom:8px;"><div style="display:flex;justify-content:space-between;font-size:11.5px;"><span>Gross Margin</span><strong class="num">${esc(data.gross_profit_pct)}%</strong></div><div class="ageing-bar-track"><div class="ageing-seg" style="width:${gp}%;background:var(--success);"></div></div></div>
              <div><div style="display:flex;justify-content:space-between;font-size:11.5px;"><span>Net Margin</span><strong class="num">${esc(data.net_profit_pct)}%</strong></div><div class="ageing-bar-track"><div class="ageing-seg" style="width:${np}%;background:var(--brand);"></div></div></div>
            </div>
          `;
          lastPrintHtml = { title: "Ratio Analysis", subtitle: "Liquidity, Solvency & Profitability Ratios", html };
        } else if (tab === "ageing") {
          const rb = data.receivable_buckets || {};
          const pb = data.payable_buckets || {};
          const vList = core().getState().vouchers || [];
          const findVid = (billRef) => (vList.find((v) => v.voucherNo === billRef)?.id || "");
          html = `
            <div style="font-size:12px;font-weight:700;margin-bottom:6px;">Receivables (Customer Debtors) Ageing</div>
            <div class="kpi-grid" style="margin-bottom:14px;">
              <div class="kpi-card kpi-success"><div class="kpi-label">AR 0–30 Days</div><div class="kpi-value num">${inrNum(rb["0_30d"])}</div></div>
              <div class="kpi-card"><div class="kpi-label">AR 31–60 Days</div><div class="kpi-value num">${inrNum(rb["31_60d"])}</div></div>
              <div class="kpi-card kpi-warning"><div class="kpi-label">AR 61–90 Days</div><div class="kpi-value num">${inrNum(rb["61_90d"])}</div></div>
              <div class="kpi-card"><div class="kpi-label">AR &gt; 90 Days</div><div class="kpi-value num">${inrNum(rb.gt_90d)}</div></div>
            </div>
            <div style="font-size:12px;font-weight:700;margin-bottom:6px;">Payables (Supplier Creditors) Ageing</div>
            <div class="kpi-grid" style="margin-bottom:14px;">
              <div class="kpi-card kpi-success"><div class="kpi-label">AP 0–30 Days</div><div class="kpi-value num">${inrNum(pb["0_30d"])}</div></div>
              <div class="kpi-card"><div class="kpi-label">AP 31–60 Days</div><div class="kpi-value num">${inrNum(pb["31_60d"])}</div></div>
              <div class="kpi-card kpi-warning"><div class="kpi-label">AP 61–90 Days</div><div class="kpi-value num">${inrNum(pb["61_90d"])}</div></div>
              <div class="kpi-card"><div class="kpi-label">AP &gt; 90 Days</div><div class="kpi-value num">${inrNum(pb.gt_90d)}</div></div>
            </div>
            <div class="table-wrap"><table class="data-table"><thead><tr><th>Side</th><th>Party</th><th>Bill Ref</th><th>Due Date</th><th class="text-right">Overdue</th><th class="text-right">Pending</th><th class="text-right action-col">Action</th></tr></thead><tbody>${(data.bills || []).map((b) => { const vid = findVid(b.bill_ref); return `<tr class="clickable-row" onclick="BooksCore.openLedgerDrawer('${esc(b.ledger_name)}')"><td><span class="badge ${b.side === "RECEIVABLE" ? "badge-success" : "badge-warning"}">${esc(b.side)}</span></td><td>${esc(b.ledger_name)}</td><td class="num">${esc(b.bill_ref)}</td><td class="num">${esc(b.due_date)}</td><td class="num text-right">${b.overdue_days}d</td><td class="num text-right">${inrNum(b.pending_amount)}</td><td class="text-right action-col" onclick="event.stopPropagation()">${vid ? `<button type="button" onclick="BooksCore.openBillSettleModal('${esc(vid)}')" class="btn btn-xs btn-primary">${b.side === "RECEIVABLE" ? "Collect" : "Pay"}</button>` : "—"}</td></tr>`; }).join("")}</tbody></table></div>
          `;
          lastPrintHtml = { title: "Receivables & Payables Ageing", subtitle: `As of ${data.as_of}`, html };
        }
        container.innerHTML = html;
      } catch (err) {
        container.innerHTML = `<div class="notice notice-danger">${esc(err.message || err)}</div>`;
      }
    },

    // Payroll & Attendance
    async loadPayroll() {
      try {
        const [empsRes, runsRes] = await Promise.all([api(`/accounting/companies/${cid()}/payroll/employees`), api(`/accounting/companies/${cid()}/payroll/runs`)]);
        const emps = empsRes.employees || [];
        const attSel = document.getElementById("attEmpCode");
        if (attSel) {
          const prevEmp = attSel.value;
          attSel.innerHTML = emps.length
            ? emps.map((e) => `<option value="${esc(e.emp_code)}">${esc(e.emp_code)} — ${esc(e.full_name)}</option>`).join("")
            : '<option value="EMP001">Add employee above first</option>';
          if (prevEmp && emps.some((e) => e.emp_code === prevEmp)) attSel.value = prevEmp;
        }
        document.getElementById("employeesContainer").innerHTML = emps.length
          ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Code</th><th>Name &amp; Designation</th><th>Dept</th><th class="text-right">Basic</th><th class="text-right">HRA</th><th>UAN / PF / ESI</th></tr></thead><tbody>${emps.map((e) => `<tr><td class="num">${esc(e.emp_code)}</td><td><div style="font-weight:600;">${esc(e.full_name)}</div>${e.designation ? `<div style="font-size:10.5px;color:var(--text-muted);">${esc(e.designation)}</div>` : ""}</td><td>${esc(e.department)}</td><td class="num text-right">${inrNum(e.basic_pay)}</td><td class="num text-right">${inrNum(e.hra)}</td><td>${e.pf_applicable ? "PF" : "—"} / ${e.esi_applicable ? "ESI" : "—"}${e.uan ? `<div class="num" style="font-size:10.5px;color:var(--text-muted);">UAN ${esc(e.uan)}</div>` : ""}</td></tr>`).join("")}</tbody></table></div>`
          : '<div class="notice">No employees added yet. Add staff above or Load Sample Data.</div>';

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
      try {
        await api(`/accounting/companies/${cid()}/payroll/employees`, {
          method: "POST",
          body: JSON.stringify({
            emp_code: document.getElementById("empCode").value.trim(),
            full_name: document.getElementById("empName").value.trim(),
            department: document.getElementById("empDept").value.trim(),
            designation: (document.getElementById("empDesig")?.value || "").trim() || "Executive",
            uan: (document.getElementById("empUan")?.value || "").trim(),
            esic_no: (document.getElementById("empEsic")?.value || "").trim(),
            bank_account: (document.getElementById("empBankAc")?.value || "").trim(),
            ifsc: (document.getElementById("empIfsc")?.value || "").trim().toUpperCase(),
            basic_pay: Number(document.getElementById("empBasic").value),
            hra: Number(document.getElementById("empHra").value || 0),
            conveyance: Number(document.getElementById("empConv").value || 0),
            pf_applicable: document.getElementById("empPf").checked,
            esi_applicable: document.getElementById("empEsi").checked,
          }),
        });
        window.BooksToast?.success("Employee profile saved.");
        await this.loadPayroll();
      } catch (err) { window.BooksToast?.error(String(err.message || err)); }
    },

    async saveAttendance(e) {
      e.preventDefault();
      try {
        const month = document.getElementById("payRunMonth")?.value || new Date().toISOString().slice(0, 7);
        await api(`/accounting/companies/${cid()}/payroll/attendance`, {
          method: "POST",
          body: JSON.stringify({
            month_yyyy_mm: month,
            records: [{ emp_code: document.getElementById("attEmpCode").value.trim().toUpperCase(), present_days: Number(document.getElementById("attPresentDays").value || 26), lop_days: Number(document.getElementById("attLopDays").value || 0), overtime_hours: Number(document.getElementById("attOtHours").value || 0) }],
          }),
        });
        msg("payrollFeedback", `Attendance saved for ${month}. Re-run payroll to compute adjusted payslips.`, false);
      } catch (err) { msg("payrollFeedback", String(err.message || err), true); }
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
      const bank = document.getElementById("payBankSelect")?.value || "";
      await api(`/accounting/companies/${cid()}/payroll/runs/${encodeURIComponent(runId)}/post-journal`, { method: "POST", body: JSON.stringify({ pay_via_bank_ledger: bank || null }) });
      await core().syncWithBackend();
      await this.loadPayroll();
      window.BooksToast?.success("Salary journal posted cleanly.");
    },

    async printPayslip(runId, empCode) {
      const dto = await api(`/accounting/companies/${cid()}/payroll/payslip?run_id=${encodeURIComponent(runId)}&emp_code=${encodeURIComponent(empCode)}`);
      window.BooksProPrint?.openPayslipSheet(dto);
    },

    // F11 Controls, Forex, Split FY, RBAC & WhatsApp
    async loadControlsAndForex() {
      const [ctrl, fx, fxRest] = await Promise.all([
        api(`/accounting/companies/${cid()}/controls`),
        api(`/accounting/companies/${cid()}/currencies`),
        api(`/accounting/companies/${cid()}/forex-gain-loss`),
      ]);
      if (document.getElementById("ctrlLockDate")) document.getElementById("ctrlLockDate").value = ctrl.books_locked_before || "";
      if (document.getElementById("ctrlGstType")) document.getElementById("ctrlGstType").value = ctrl.gst_reg_type || "REGULAR";
      if (document.getElementById("ctrlTan")) document.getElementById("ctrlTan").value = ctrl.tan_number || "";
      const boolMap = {
        ctrlGodowns: "enable_godowns",
        ctrlBatches: "enable_batches",
        ctrlCostCentres: "enable_cost_centres",
        ctrlPayroll: "enable_payroll",
        ctrlTds: "tds_enabled",
        ctrlTcs: "tcs_enabled",
      };
      for (const [elId, field] of Object.entries(boolMap)) {
        const el = document.getElementById(elId);
        if (el && field in ctrl) el.checked = Boolean(ctrl[field]);
      }
      document.getElementById("currenciesContainer").innerHTML = `<div class="table-wrap"><table class="data-table"><thead><tr><th>Code</th><th>Symbol</th><th>Formal Name</th><th>Latest Std Rate (INR)</th></tr></thead><tbody>${(fx.currencies || []).map((c) => `<tr><td class="num" style="font-weight:700;">${esc(c.code)}</td><td>${esc(c.symbol)}</td><td>${esc(c.formal_name)}</td><td class="num">${c.latest_rate ? esc(c.latest_rate.std_rate) : "1.0000"}</td></tr>`).join("")}</tbody></table></div>`;
      const fxContainer = document.getElementById("forexGainLossContainer");
      if (fxContainer) {
        const net = Number(fxRest.realized_forex_net || 0);
        fxContainer.innerHTML = `<div class="notice ${net >= 0 ? "notice-success" : "notice-danger"} num">Realized Forex Gain / Loss (Net): <strong>${inrNum(net)}</strong></div>`;
      }
    },

    async settleForexInvoice(e) {
      e.preventDefault();
      try {
        const res = await api(`/accounting/companies/${cid()}/forex-settle`, {
          method: "POST",
          body: JSON.stringify({
            party_ledger: document.getElementById("fxSettleParty").value,
            bank_ledger: document.getElementById("fxSettleBank").value,
            bill_ref: document.getElementById("fxSettleBill").value.trim(),
            fcy_amount: Number(document.getElementById("fxSettleAmt").value || 0),
            currency_code: document.getElementById("fxCode")?.value?.trim().toUpperCase() || "USD",
            invoice_rate: Number(document.getElementById("fxInvRate").value || 83.5),
            settlement_rate: Number(document.getElementById("fxPayRate").value || 84.5),
            direction: "RECEIPT",
          }),
        });
        await core().syncWithBackend();
        await this.loadControlsAndForex();
        window.BooksToast?.success(`Forex settled · Realized Gain/Loss: ${inrNum(res.realized_forex_gain_loss)}`);
      } catch (err) { msg("controlsFeedback", String(err.message || err), true); }
    },

    async saveControls(e) {
      e.preventDefault();
      try {
        const payload = {
          books_locked_before: document.getElementById("ctrlLockDate").value || "",
          gst_reg_type: document.getElementById("ctrlGstType").value,
          tan_number: document.getElementById("ctrlTan").value.trim().toUpperCase(),
        };
        if (document.getElementById("ctrlGodowns")) payload.enable_godowns = Boolean(document.getElementById("ctrlGodowns").checked);
        if (document.getElementById("ctrlBatches")) payload.enable_batches = Boolean(document.getElementById("ctrlBatches").checked);
        if (document.getElementById("ctrlCostCentres")) payload.enable_cost_centres = Boolean(document.getElementById("ctrlCostCentres").checked);
        if (document.getElementById("ctrlPayroll")) payload.enable_payroll = Boolean(document.getElementById("ctrlPayroll").checked);
        if (document.getElementById("ctrlTds")) payload.tds_enabled = Boolean(document.getElementById("ctrlTds").checked);
        if (document.getElementById("ctrlTcs")) payload.tcs_enabled = Boolean(document.getElementById("ctrlTcs").checked);
        await api(`/accounting/companies/${cid()}/controls`, { method: "PUT", body: JSON.stringify(payload) });
        msg("controlsFeedback", "F11 Controls, Feature Toggles & Period Lock updated.", false);
        window.BooksToast?.success("F11 Controls updated.");
      } catch (err) { msg("controlsFeedback", String(err.message || err), true); }
    },

    async saveForexRate(e) {
      e.preventDefault();
      try {
        await api(`/accounting/companies/${cid()}/currencies/rates`, { method: "POST", body: JSON.stringify({ code: document.getElementById("fxCode").value.trim().toUpperCase(), symbol: document.getElementById("fxSymbol").value.trim(), std_rate: Number(document.getElementById("fxRate").value) }) });
        window.BooksToast?.success("Forex rate saved.");
        await this.loadControlsAndForex();
      } catch (err) { msg("controlsFeedback", String(err.message || err), true); }
    },

    async splitFinancialYear(e) {
      e.preventDefault();
      try {
        const res = await api(`/accounting/companies/${cid()}/split-fy`, { method: "POST", body: JSON.stringify({ split_date: document.getElementById("splitDate").value, new_company_name: document.getElementById("splitName").value.trim() }) });
        msg("splitFyFeedback", `Split Complete: New Company "${res.new_company_name}" (${res.new_company_id}) · Profit Carried ${inrNum(res.net_profit_carried)} · TB Variance: ${res.new_trial_balance_parity.variance}`, false);
        window.BooksToast?.success(`Created next FY workspace ${res.new_company_name} (${res.new_company_id})`);
      } catch (err) { msg("splitFyFeedback", String(err.message || err), true); }
    },

    async loadUsersRbac() {
      const res = await api(`/accounting/companies/${cid()}/users`);
      const users = res.users || [];
      const banner = document.getElementById("rbacActiveBanner");
      if (banner) {
        const hasStaff = Boolean(window.__tallyStaffToken);
        banner.classList.toggle("hidden", !hasStaff);
        banner.style.display = hasStaff ? "flex" : "";
      }
      document.getElementById("rbacUsersContainer").innerHTML = users.length
        ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Status</th><th class="text-right action-col">Actions</th></tr></thead><tbody>${users.map((u) => `<tr><td style="font-weight:600;">${esc(u.username)}</td><td>${esc(u.email)}</td><td><span class="badge badge-info">${esc(u.role)}</span></td><td><span class="badge ${u.is_active ? "badge-success" : "badge-neutral"}">${u.is_active ? "Active" : "Disabled"}</span></td><td class="text-right action-col"><div style="display:inline-flex;gap:4px;"><button type="button" onclick="BooksTallyPro.staffSignInTest('${esc(u.email)}','${esc(u.role)}')" class="btn btn-xs">Switch Role</button><button type="button" onclick="BooksTallyPro.toggleStaffActive('${esc(u.user_id || u.id || "")}','${esc(u.role)}',${!u.is_active})" class="btn btn-xs">${u.is_active ? "Disable" : "Enable"}</button></div></td></tr>`).join("")}</tbody></table></div>`
        : '<div class="notice">Only Owner login configured. Add Accountant, Data Entry, or CA Auditor users above.</div>';
    },

    async toggleStaffActive(userId, role, nextActive) {
      if (!userId) return;
      try {
        await api(`/accounting/companies/${cid()}/users/${encodeURIComponent(userId)}`, { method: "PUT", body: JSON.stringify({ role, is_active: Boolean(nextActive) }) });
        window.BooksToast?.success(nextActive ? "Staff access re-enabled." : "Staff access disabled.");
        await this.loadUsersRbac();
      } catch (err) { msg("rbacFeedback", String(err.message || err), true); }
    },

    exitStaffRole() {
      window.__tallyStaffToken = "";
      const badge = document.getElementById("staffRoleBadge");
      if (badge) badge.textContent = "OWNER";
      const banner = document.getElementById("rbacActiveBanner");
      if (banner) { banner.classList.add("hidden"); banner.style.display = ""; }
      msg("rbacFeedback", "Reverted to Owner admin session.", false);
      window.BooksToast?.success("Reverted to Owner session.");
    },

    async createStaffUser(e) {
      e.preventDefault();
      try {
        await api(`/accounting/companies/${cid()}/users`, { method: "POST", body: JSON.stringify({ username: document.getElementById("rbacUser").value.trim(), email: document.getElementById("rbacEmail").value.trim(), role: document.getElementById("rbacRole").value, pin: document.getElementById("rbacPin").value }) });
        msg("rbacFeedback", "Staff user role saved cleanly.", false);
        await this.loadUsersRbac();
      } catch (err) { msg("rbacFeedback", String(err.message || err), true); }
    },

    staffSignInTest(email, role) {
      window.BooksUI?.openActionModal({
        title: `Switch Staff Session (${role})`,
        subtitle: `Authenticate as ${email} to test live Tally RBAC role permissions.`,
        submitLabel: "Switch Role",
        fields: [{ name: "pin", label: "Staff Security PIN *", type: "password", placeholder: "Enter 4+ digit PIN", required: true }],
        async onSubmit(vals) {
          const res = await api(`/accounting/companies/${cid()}/staff-login`, { method: "POST", body: JSON.stringify({ email, pin: vals.pin }) });
          window.__tallyStaffToken = res.staff_token;
          const badge = document.getElementById("staffRoleBadge");
          if (badge) badge.textContent = res.role;
          const banner = document.getElementById("rbacActiveBanner");
          if (banner) {
            banner.classList.remove("hidden");
            banner.style.display = "flex";
            const txt = document.getElementById("rbacActiveText");
            if (txt) txt.textContent = `Running as ${res.username} (${res.role})`;
          }
          msg("rbacFeedback", `Active session switched to ${res.username} (${res.role}). RBAC guards enforced live.`, false);
          window.BooksToast?.success(`Switched active role to ${res.role}`);
        },
      });
    },

    async shareWhatsApp(docType, docId) {
      if (!docId) return;
      try {
        const res = await api(`/accounting/companies/${cid()}/whatsapp-share`, { method: "POST", body: JSON.stringify({ doc_type: docType, doc_id: docId }) });
        window.open(res.wa_me_url, "_blank", "noopener,noreferrer");
      } catch (err) { window.BooksToast?.error(String(err.message || err)); }
    },
  };
})();
