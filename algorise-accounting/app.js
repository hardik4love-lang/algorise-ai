/**
 * Algorise BooksOS — Commercial GST Billing, Stock/HSN, Multi-GSTIN SaaS & Zero-Knowledge Vault
 */
(function () {
  "use strict";

  const SESSION_KEY = "algorise_books_session_v2";
  const GENESIS_HASH = "0".repeat(64);
  const ALGBK_MAGIC = new TextEncoder().encode("ALGBK01");
  const PBKDF2_ITERATIONS = 600000;

  const GROUP_NATURE = {
    "Capital Account": "LIABILITY",
    "Loans (Liability)": "LIABILITY",
    "Current Liabilities": "LIABILITY",
    "Sundry Creditors": "LIABILITY",
    "Duties & Taxes": "LIABILITY",
    "Fixed Assets": "ASSET",
    "Current Assets": "ASSET",
    "Sundry Debtors": "ASSET",
    "Bank Accounts": "ASSET",
    "Cash-in-Hand": "ASSET",
    "Stock-in-Hand": "ASSET",
    "Sales Accounts": "INCOME",
    "Direct Incomes": "INCOME",
    "Indirect Incomes": "INCOME",
    "Purchase Accounts": "EXPENSE",
    "Direct Expenses": "EXPENSE",
    "Indirect Expenses": "EXPENSE",
  };

  const VIEW_TITLES = {
    dashboard: "Dashboard",
    voucher: "Invoices & Billing",
    stock: "Items & Stock",
    parties: "Parties & Khata",
    compliance: "GST & Compliance",
    reports: "Financial Reports",
    whatsapp: "WhatsApp Reminders",
    "backup-import": "Import & Backups",
    "settings-billing": "Settings & Plan",
  };

  const BEGINNER_HINTS = {
    SALES: "Sales (F8): Pick Stock Items for automatic HSN & Tax Invoice PDF with UPI QR, or switch to Accounting mode for manual Dr/Cr.",
    PURCHASE: "Purchase (F9): Enter supplier bills to track Input Tax Credit (ITC) & Sec 43B(h) MSME payment due dates.",
    PAYMENT: "Payment (F5): Supplier or Expense on Debit (Dr); Cash or Bank on Credit (Cr).",
    RECEIPT: "Receipt (F6): Cash or Bank on Debit (Dr); Customer paying you on Credit (Cr).",
    CONTRA: "Contra (F4): Cash <-> Bank transfers only (deposits & withdrawals).",
    JOURNAL: "Journal (F7): Non-cash adjustments, depreciation, brokerage, or year-end provisions.",
  };

  const DEFAULT_PLANS = {
    STARTER: { name: "Starter Business", annual_fee_inr: "2499.00", badge: "₹2,499/yr per GSTIN", features: ["1 GSTIN · Unlimited Invoices", "Stock & HSN + A4 Tax Invoice PDF", "Encrypted Cloud Sync", "Own Gmail & Drive Backup"] },
    GROWTH: { name: "Growth Multi-GSTIN", annual_fee_inr: "5999.00", badge: "Most Popular", features: ["Up to 3 GSTIN Companies", "Tally Port 9000 Live Sync", "GSTR-2B Match & 43B(h) Radar", "WhatsApp Khata + Gmail Vault"] },
    ENTERPRISE: { name: "CA Partner & Enterprise", annual_fee_inr: "14999.00", badge: "25% CA Rev-Share", features: ["Up to 25 GSTIN Companies", "CA Super-Console & Schedule III", "Batch Rule 11(g) Verification", "25% Lifetime Partner Share"] },
  };

  const THEMES = [
    { cls: "theme-light", label: "Light" },
    { cls: "theme-dark", label: "Dark" },
    { cls: "theme-tally", label: "Tally" },
  ];
  let themeIdx = 0;

  let session = loadSession();
  let state = createEmptyState();
  let plansCatalog = DEFAULT_PLANS;
  let currentVoucherType = "SALES";
  let billingEntryMode = "item";
  let currentView = "dashboard";
  let voucherLineDrafts = [];
  let itemInvoiceDrafts = [];
  let uploadedXlsxBase64 = null;
  let uploadedFileName = "import.csv";
  let activeCheckoutOrder = null;
  let lastPartyStatement = null;

  function resolveApiBase() {
    const loc = window.location;
    if (loc && (loc.hostname === "127.0.0.1" || loc.hostname === "localhost" || (loc.protocol === "http:" && loc.port === "8000"))) {
      return `${loc.origin}/api/v1`;
    }
    const raw = ((window.ALGORISE_CONFIG && window.ALGORISE_CONFIG.apiBase) || "/api/v1").replace(/\/+$/, "");
    return raw.endsWith("/api/v1") ? raw : `${raw}/api/v1`;
  }

  async function apiFetch(path, options = {}) {
    const base = resolveApiBase();
    const headers = { ...(options.headers || {}) };
    if (session && session.apiKey && !headers["X-Algorise-Key"]) headers["X-Algorise-Key"] = session.apiKey;
    if (options.body && !(options.body instanceof FormData) && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
    const resp = await fetch(`${base}${path}`, { ...options, headers });
    const text = await resp.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch (_e) { data = { detail: text }; }
    if (resp.status === 402) {
      window.openPlansTab();
      showElMsg("billingFeedback", data.detail || "Upgrade required to unlock this feature.", true);
    }
    if (!resp.ok) throw new Error(data.detail || `Request failed (${resp.status})`);
    return data;
  }

  function toPaise(val) {
    const num = Number(String(val ?? "0").replace(/,/g, "").trim());
    return Number.isFinite(num) ? Math.round(num * 100) : 0;
  }

  function formatINR(paise) {
    const absVal = (Math.abs(paise) / 100).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return (paise < 0 ? "-₹" : "₹") + absVal;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function isoToday() { return new Date().toISOString().slice(0, 10); }
  function daysAgoIso(days) {
    const d = new Date();
    d.setDate(d.getDate() - days);
    return d.toISOString().slice(0, 10);
  }

  function showElMsg(id, msg, isError) {
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.remove("hidden");
    el.className = isError ? "notice notice-danger" : "notice notice-success";
    el.textContent = msg;
  }

  async function sha256Hex(text) {
    if (window.crypto && window.crypto.subtle) {
      const buf = await window.crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
      return Array.from(new Uint8Array(buf)).map((b) => b.toString(16).padStart(2, "0")).join("");
    }
    let h = 2166136261;
    for (let i = 0; i < text.length; i++) { h ^= text.charCodeAt(i); h = Math.imul(h, 16777619); }
    return ("00000000" + (h >>> 0).toString(16)).repeat(8).slice(0, 64);
  }

  // Zero-Knowledge ALGBK01 Cryptography
  async function gzipIfSupported(rawBytes) {
    if (typeof CompressionStream === "undefined") return { flag: 0x00, data: rawBytes };
    const cs = new CompressionStream("gzip");
    const w = cs.writable.getWriter(); w.write(rawBytes); w.close();
    return { flag: 0x01, data: new Uint8Array(await new Response(cs.readable).arrayBuffer()) };
  }
  async function gunzipIfFlag(flag, payloadBytes) {
    if (flag === 0x00) return payloadBytes;
    if (typeof DecompressionStream === "undefined") throw new Error("Browser lacks gzip decompression.");
    const ds = new DecompressionStream("gzip");
    const w = ds.writable.getWriter(); w.write(payloadBytes); w.close();
    return new Uint8Array(await new Response(ds.readable).arrayBuffer());
  }
  async function deriveKey(passphrase, saltBytes, iterations) {
    const baseKey = await window.crypto.subtle.importKey("raw", new TextEncoder().encode(passphrase), "PBKDF2", false, ["deriveKey"]);
    return window.crypto.subtle.deriveKey({ name: "PBKDF2", salt: saltBytes, iterations, hash: "SHA-256" }, baseKey, { name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
  }
  async function sealAlgobkBrowser(payloadObject, passphrase) {
    if (!passphrase || passphrase.length < 6) throw new Error("Backup passphrase must be at least 6 characters.");
    const { flag, data } = await gzipIfSupported(new TextEncoder().encode(JSON.stringify(payloadObject)));
    const salt = window.crypto.getRandomValues(new Uint8Array(16));
    const nonce = window.crypto.getRandomValues(new Uint8Array(12));
    const header = new Uint8Array(40);
    header.set(ALGBK_MAGIC, 0); header[7] = flag; header.set(salt, 8);
    new DataView(header.buffer).setUint32(24, PBKDF2_ITERATIONS, false); header.set(nonce, 28);
    const aesKey = await deriveKey(passphrase, salt, PBKDF2_ITERATIONS);
    const cipherBytes = new Uint8Array(await window.crypto.subtle.encrypt({ name: "AES-GCM", iv: nonce, additionalData: header }, aesKey, data));
    const full = new Uint8Array(40 + cipherBytes.length); full.set(header, 0); full.set(cipherBytes, 40);
    return full;
  }
  async function unsealAlgobkBrowser(envelopeBytes, passphrase) {
    if (!envelopeBytes || envelopeBytes.length < 56) throw new Error("Corrupted backup file.");
    const header = envelopeBytes.slice(0, 40);
    if (new TextDecoder().decode(header.slice(0, 7)) !== "ALGBK01") throw new Error("Invalid .algobook file header.");
    const aesKey = await deriveKey(passphrase, header.slice(8, 24), new DataView(header.buffer, header.byteOffset, 40).getUint32(24, false));
    const plain = new Uint8Array(await window.crypto.subtle.decrypt({ name: "AES-GCM", iv: header.slice(28, 40), additionalData: header }, aesKey, envelopeBytes.slice(40)));
    return JSON.parse(new TextDecoder().decode(await gunzipIfFlag(header[7], plain)));
  }
  function uint8ToBase64(bytes) {
    let bin = "";
    for (let i = 0; i < bytes.length; i += 8192) bin += String.fromCharCode(...bytes.subarray(i, i + 8192));
    return btoa(bin);
  }
  function base64ToUint8(b64) {
    const bin = atob(b64); const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  function createEmptyState() {
    return {
      company: { id: "demo_booksos_01", name: "Select Business", stateCode: "24", gstin: "" },
      license: { plan_tier: "TRIAL", license_status: "TRIAL_ACTIVE", valid_until: "", invoice_prefix: "INV/26-27/", upi_vpa: "", bank_details: {} },
      ledgers: [], stockItems: [], vouchers: [], auditBlocks: [], einvoices: [],
    };
  }
  function loadSession() {
    try { const raw = localStorage.getItem(SESSION_KEY); return raw ? JSON.parse(raw) : null; } catch (_e) { return null; }
  }
  function saveSession() {
    try { if (session) localStorage.setItem(SESSION_KEY, JSON.stringify(session)); else localStorage.removeItem(SESSION_KEY); } catch (_e) {}
  }

  function normalizeBootstrap(b) {
    const comp = b.company || {};
    const lic = b.license || {};
    if (b.plans) plansCatalog = b.plans;
    return {
      company: {
        id: comp.company_id || "demo_booksos_01",
        name: lic.business_name || comp.name || "Business Workspace",
        stateCode: comp.state_code || "24",
        gstin: lic.gstin ?? comp.gstin ?? "",
      },
      license: lic,
      ledgers: (b.ledgers || []).map((l) => ({
        name: l.name, parentGroup: l.parent_group, nature: l.nature || GROUP_NATURE[l.parent_group] || "ASSET",
        gstin: l.gstin || "", msmeCategory: l.msme_category || "NONE", udyamNo: l.udyam_no || "",
        openingPaise: toPaise(l.opening_balance), openingDrCr: l.opening_dr_cr || "DR",
      })),
      stockItems: b.stock_items || [],
      vouchers: (b.vouchers || []).map((v) => ({
        id: v.voucher_id, voucherType: v.voucher_type, voucherNo: v.voucher_no, date: v.voucher_date,
        narration: v.narration || "", status: v.status || "POSTED", isPdc: Boolean(v.is_pdc),
        pdcDate: v.pdc_date || "", hasWrittenAgreement: Boolean(v.has_written_agreement), agreedCreditDays: Number(v.agreed_credit_days || 15),
        entries: (v.entries || []).map((e) => ({ ledgerName: e.ledger_name, drCr: e.dr_cr, amountPaise: toPaise(e.amount), billRef: e.bill_ref || "" })),
      })),
      auditBlocks: state.auditBlocks || [],
      einvoices: b.einvoices || [],
    };
  }

  function buildSampleCompanyData() {
    return {
      company: { id: "demo_booksos_01", name: "Apex Fabrics & Traders (Sample)", stateCode: "24", gstin: "24AABCA1234F1Z5" },
      license: { plan_tier: "SAMPLE", license_status: "SAMPLE_ACTIVE", valid_until: "", invoice_prefix: "INV/26-27/", upi_vpa: "", bank_details: {} },
      ledgers: [
        { name: "Cash", parentGroup: "Cash-in-Hand", nature: "ASSET", gstin: "", msmeCategory: "NONE", openingPaise: 14500000, openingDrCr: "DR" },
        { name: "HDFC Bank Current A/c", parentGroup: "Bank Accounts", nature: "ASSET", gstin: "", msmeCategory: "NONE", openingPaise: 84250000, openingDrCr: "DR" },
        { name: "Capital Account", parentGroup: "Capital Account", nature: "LIABILITY", gstin: "", msmeCategory: "NONE", openingPaise: 98750000, openingDrCr: "CR" },
        { name: "Mahalaxmi Saree House (Surat)", parentGroup: "Sundry Debtors", nature: "ASSET", gstin: "24AABCM7721Q1Z9", msmeCategory: "NONE", openingPaise: 0, openingDrCr: "DR" },
        { name: "Navkar Dyeing Mills", parentGroup: "Sundry Creditors", nature: "LIABILITY", gstin: "24AABCN4411K1Z3", msmeCategory: "MICRO", udyamNo: "UDYAM-GJ-22-0041920", openingPaise: 0, openingDrCr: "CR" },
        { name: "Sales GST", parentGroup: "Sales Accounts", nature: "INCOME", gstin: "", msmeCategory: "NONE", openingPaise: 0, openingDrCr: "CR" },
        { name: "Purchase GST", parentGroup: "Purchase Accounts", nature: "EXPENSE", gstin: "", msmeCategory: "NONE", openingPaise: 0, openingDrCr: "DR" },
        { name: "CGST Output", parentGroup: "Duties & Taxes", nature: "LIABILITY", gstin: "", msmeCategory: "NONE", openingPaise: 0, openingDrCr: "CR" },
        { name: "SGST Output", parentGroup: "Duties & Taxes", nature: "LIABILITY", gstin: "", msmeCategory: "NONE", openingPaise: 0, openingDrCr: "CR" },
        { name: "IGST Output", parentGroup: "Duties & Taxes", nature: "LIABILITY", gstin: "", msmeCategory: "NONE", openingPaise: 0, openingDrCr: "CR" },
        { name: "CGST Input", parentGroup: "Duties & Taxes", nature: "ASSET", gstin: "", msmeCategory: "NONE", openingPaise: 0, openingDrCr: "DR" },
        { name: "SGST Input", parentGroup: "Duties & Taxes", nature: "ASSET", gstin: "", msmeCategory: "NONE", openingPaise: 0, openingDrCr: "DR" },
        { name: "IGST Input", parentGroup: "Duties & Taxes", nature: "ASSET", gstin: "", msmeCategory: "NONE", openingPaise: 0, openingDrCr: "DR" },
      ],
      stockItems: [{ name: "60gm Dola Silk Grey Fabric", hsn_code: "5407", gst_rate: "5.00", base_unit: "Mtr", selling_rate: "450.00", purchase_rate: "360.00", opening_qty: "500.00", closing_qty: "400.00" }],
      vouchers: [
        {
          id: "VCH-DEMO-001", voucherType: "SALES", voucherNo: "INV/26-27/101", date: daysAgoIso(12),
          narration: "60gm Dola Silk Grey Lot - 100 Mtr", status: "POSTED", isPdc: false, hasWrittenAgreement: false, agreedCreditDays: 15,
          entries: [{ ledgerName: "Mahalaxmi Saree House (Surat)", drCr: "DR", amountPaise: 4725000, billRef: "INV/26-27/101" }, { ledgerName: "Sales GST", drCr: "CR", amountPaise: 4500000, billRef: "" }, { ledgerName: "CGST Output", drCr: "CR", amountPaise: 112500, billRef: "" }, { ledgerName: "SGST Output", drCr: "CR", amountPaise: 112500, billRef: "" }],
        },
        {
          id: "VCH-DEMO-002", voucherType: "PURCHASE", voucherNo: "NDM/045", date: daysAgoIso(17),
          narration: "Dyeing Lot (Micro MSME > 15d limit)", status: "POSTED", isPdc: false, hasWrittenAgreement: false, agreedCreditDays: 15,
          entries: [{ ledgerName: "Purchase GST", drCr: "DR", amountPaise: 12000000, billRef: "" }, { ledgerName: "CGST Input", drCr: "DR", amountPaise: 300000, billRef: "" }, { ledgerName: "SGST Input", drCr: "DR", amountPaise: 300000, billRef: "" }, { ledgerName: "Navkar Dyeing Mills", drCr: "CR", amountPaise: 12600000, billRef: "NDM/045" }],
        },
      ],
      auditBlocks: [], einvoices: [],
    };
  }

  async function syncAuditTrailFromBackend() {
    if (!session || !session.activeCompanyId) return;
    try {
      const res = await apiFetch(`/accounting/companies/${session.activeCompanyId}/audit-trail?limit=100`);
      state.auditBlocks = (res.blocks || []).map((b) => ({
        blockIndex: b.block_index, timestampUtc: b.timestamp_utc, actor: b.actor, action: b.action, entityId: b.entity_id, blockHash: b.block_hash,
      }));
    } catch (_e) {}
  }

  window.syncWithBackend = async function () {
    const badge = document.getElementById("syncModeBadge");
    if (!session || !session.activeCompanyId) { badge.textContent = "Not Signed In"; return; }
    try {
      const boot = await apiFetch(`/accounting/companies/${session.activeCompanyId}/bootstrap`);
      state = normalizeBootstrap(boot);
      await syncAuditTrailFromBackend();
      badge.textContent = session.mode === "tenant" ? "Synced" : "Sample Mode";
      renderAll();
    } catch (err) {
      badge.textContent = "Offline";
      renderAll();
    }
  };

  // Auth & Branch Management
  window.openAuthModal = function () {
    const dlg = document.getElementById("authDialog");
    if (!dlg.open) dlg.showModal();
  };
  window.toggleAuthTab = function (tab) {
    const isReg = tab === "register";
    document.getElementById("registerForm").classList.toggle("hidden", !isReg);
    document.getElementById("loginForm").classList.toggle("hidden", isReg);
    document.getElementById("tabRegBtn").className = isReg ? "btn btn-primary" : "btn";
    document.getElementById("tabLoginBtn").className = !isReg ? "btn btn-primary" : "btn";
  };
  window.submitRegisterWorkspace = async function (event) {
    event.preventDefault();
    try {
      const res = await apiFetch("/accounting/workspace/register", {
        method: "POST",
        body: JSON.stringify({
          business_name: document.getElementById("regBizName").value.trim(),
          owner_name: document.getElementById("regOwnerName").value.trim(),
          email: document.getElementById("regEmail").value.trim(),
          phone: document.getElementById("regPhone").value.trim(),
          gstin: document.getElementById("regGstin").value.trim().toUpperCase(),
          pin: document.getElementById("regPin").value.trim(),
          ca_partner_id: document.getElementById("regCaCode").value.trim(),
        }),
      });
      session = { mode: "tenant", apiKey: res.api_key, activeCompanyId: res.active_company.company_id, companies: res.companies || [res.active_company] };
      saveSession();
      document.getElementById("authDialog").close();
      await window.syncWithBackend();
    } catch (err) { showElMsg("authFeedback", String(err.message || err), true); }
  };
  window.submitLoginWorkspace = async function (event) {
    event.preventDefault();
    try {
      const res = await apiFetch("/accounting/workspace/login", {
        method: "POST",
        body: JSON.stringify({ email: document.getElementById("loginEmail").value.trim(), pin: document.getElementById("loginPin").value.trim() }),
      });
      session = { mode: "tenant", apiKey: res.api_key, activeCompanyId: res.active_company.company_id, companies: res.companies || [res.active_company] };
      saveSession();
      document.getElementById("authDialog").close();
      await window.syncWithBackend();
    } catch (err) { showElMsg("authFeedback", String(err.message || err), true); }
  };
  window.enterSandboxMode = async function () {
    session = { mode: "sandbox", apiKey: "", activeCompanyId: "demo_booksos_01", companies: [{ company_id: "demo_booksos_01", business_name: "Apex Fabrics & Traders (Sample)", gstin: "24AABCA1234F1Z5", plan_tier: "SAMPLE" }] };
    saveSession();
    state = buildSampleCompanyData();
    document.getElementById("authDialog").close();
    await window.syncWithBackend();
  };
  window.signOutWorkspace = function () {
    session = null; saveSession(); state = createEmptyState(); renderAll(); window.openAuthModal();
  };

  window.openBranchModal = function () {
    if (!session || session.mode !== "tenant") { window.openAuthModal(); return; }
    const list = document.getElementById("brListBox");
    list.innerHTML = (session.companies || []).map((c) => {
      const active = c.company_id === session.activeCompanyId;
      return `<button type="button" data-cid="${escapeHtml(c.company_id)}" class="branch-pick btn" style="width:100%;justify-content:space-between;padding:10px 12px;${active ? "border-color:var(--brand);background:var(--brand-soft);" : ""}">
        <div style="text-align:left;"><div style="font-weight:700;">${escapeHtml(c.business_name)}</div><div class="num" style="font-size:10.5px;color:var(--text-muted);">${escapeHtml(c.gstin || "No GSTIN")} · ${escapeHtml(c.plan_tier || "TRIAL")}</div></div>
        <span class="badge ${active ? "badge-success" : "badge-neutral"}">${active ? "Active" : "Switch"}</span>
      </button>`;
    }).join("");
    list.querySelectorAll(".branch-pick").forEach((btn) => {
      btn.addEventListener("click", async () => {
        session.activeCompanyId = btn.getAttribute("data-cid");
        saveSession();
        document.getElementById("branchDialog").close();
        await window.syncWithBackend();
      });
    });
    const dlg = document.getElementById("branchDialog");
    if (!dlg.open) dlg.showModal();
  };
  window.submitNewBranch = async function (event) {
    event.preventDefault();
    try {
      const created = await apiFetch("/accounting/workspace/companies", {
        method: "POST",
        body: JSON.stringify({ business_name: document.getElementById("brName").value.trim(), gstin: document.getElementById("brGstin").value.trim().toUpperCase() }),
      });
      session.companies.push(created); session.activeCompanyId = created.company_id; saveSession();
      document.getElementById("brName").value = ""; document.getElementById("brGstin").value = "";
      document.getElementById("branchDialog").close();
      await window.syncWithBackend();
    } catch (err) { showElMsg("branchFeedback", String(err.message || err), true); }
  };

  // Calculations & Rendering
  function computeTrialBalance() {
    const map = {};
    for (const l of state.ledgers) {
      map[l.name] = { ledgerName: l.name, parentGroup: l.parentGroup, nature: l.nature || GROUP_NATURE[l.parentGroup] || "ASSET", dr: l.openingDrCr === "DR" ? l.openingPaise : 0, cr: l.openingDrCr === "CR" ? l.openingPaise : 0 };
    }
    for (const v of state.vouchers) {
      if (v.status !== "POSTED" || v.isPdc) continue;
      for (const e of v.entries) {
        if (!map[e.ledgerName]) map[e.ledgerName] = { ledgerName: e.ledgerName, parentGroup: "Indirect Expenses", nature: "EXPENSE", dr: 0, cr: 0 };
        if (e.drCr === "DR") map[e.ledgerName].dr += e.amountPaise; else map[e.ledgerName].cr += e.amountPaise;
      }
    }
    const rows = []; let totalDr = 0; let totalCr = 0;
    for (const key of Object.keys(map).sort()) {
      const b = map[key]; const net = b.dr - b.cr; if (net === 0) continue;
      const closeDr = net > 0 ? net : 0; const closeCr = net < 0 ? Math.abs(net) : 0;
      totalDr += closeDr; totalCr += closeCr;
      rows.push({ ledgerName: key, parentGroup: b.parentGroup, nature: b.nature, closeDr, closeCr });
    }
    return { rows, totalDr, totalCr, isBalanced: totalDr === totalCr, variance: Math.abs(totalDr - totalCr) };
  }

  function computeMsme43bh() {
    const today = new Date(isoToday()); const alerts = []; let exposedPaise = 0; let criticalPaise = 0;
    const ledgerMap = Object.fromEntries(state.ledgers.map((l) => [l.name, l]));
    for (const v of state.vouchers) {
      if (v.status !== "POSTED" || v.voucherType !== "PURCHASE") continue;
      for (const e of v.entries) {
        if (e.drCr !== "CR") continue;
        const led = ledgerMap[e.ledgerName];
        if (!led || !["MICRO", "SMALL"].includes(led.msmeCategory)) continue;
        const capDays = v.hasWrittenAgreement ? Math.min(Math.max(Number(v.agreedCreditDays || 45), 1), 45) : 15;
        const dueDt = new Date(v.date); dueDt.setDate(dueDt.getDate() + capDays);
        const daysLeft = Math.round((dueDt - today) / 86400000);
        let status = "SAFE";
        if (daysLeft < 0) { status = "DISALLOWED"; exposedPaise += e.amountPaise; }
        else if (daysLeft <= 5) { status = "CRITICAL"; criticalPaise += e.amountPaise; }
        else if (daysLeft <= 10) status = "DUE_SOON";
        alerts.push({ supplierName: led.name, billRef: e.billRef || v.voucherNo, billDate: v.date, dueDate: dueDt.toISOString().slice(0, 10), daysLeft, amountPaise: e.amountPaise, status });
      }
    }
    alerts.sort((a, b) => a.daysLeft - b.daysLeft);
    return { alerts, exposedPaise, criticalPaise };
  }

  function renderAll() {
    document.getElementById("activeCompanyLabel").textContent = state.company.name || "Select Workspace";
    document.getElementById("activeCompanyGstin").textContent = `${state.company.gstin || "Unregistered"} · F3`;
    const lic = state.license || {};
    const planBtn = document.getElementById("activePlanBadge");
    planBtn.textContent = lic.license_status === "PAID_ACTIVE" ? `${lic.plan_tier} Active` : `${lic.plan_tier || "TRIAL"} · Upgrade`;
    planBtn.className = lic.license_status === "PAID_ACTIVE" ? "badge badge-success" : "badge badge-warning";

    const tb = computeTrialBalance(); const msme = computeMsme43bh();
    let liquidity = 0; let income = 0; let expense = 0; let debtors = 0;
    for (const r of tb.rows) {
      if (["Cash-in-Hand", "Bank Accounts"].includes(r.parentGroup)) liquidity += r.closeDr - r.closeCr;
      if (r.parentGroup === "Sundry Debtors") debtors += r.closeDr - r.closeCr;
      if (r.nature === "INCOME") income += r.closeCr - r.closeDr;
      if (r.nature === "EXPENSE") expense += r.closeDr - r.closeCr;
    }

    const tbEl = document.getElementById("hdrTbStatus");
    tbEl.innerHTML = tb.isBalanced ? '<span class="dot"></span> Books Balanced' : `<span class="dot"></span> Variance ${formatINR(tb.variance)}`;
    tbEl.className = tb.isBalanced ? "badge badge-success" : "badge badge-danger";

    const riskyCount = msme.alerts.filter((a) => a.status !== "SAFE").length;
    document.getElementById("kpiLiquidity").textContent = formatINR(liquidity);
    document.getElementById("kpiNetProfit").textContent = formatINR(income - expense);
    document.getElementById("kpiIncomeExpense").textContent = `Inc ${formatINR(income)} · Exp ${formatINR(expense)}`;
    document.getElementById("kpiDebtors").textContent = formatINR(debtors);
    document.getElementById("kpiMsmeRisk").textContent = formatINR(msme.exposedPaise + msme.criticalPaise);
    document.getElementById("kpiMsmeCount").textContent = `${riskyCount} bills near 15/45d`;

    const recentBody = document.getElementById("recentVouchersBody");
    const vList = state.vouchers.slice(0, 12);
    recentBody.innerHTML = vList.length
      ? vList.map((v) => {
          const totalPaise = v.entries.filter((e) => e.drCr === "DR").reduce((a, e) => a + e.amountPaise, 0);
          const party = v.entries[0] ? v.entries[0].ledgerName : "-";
          const bCls = v.status === "CANCELLED" ? "badge-danger" : v.isPdc ? "badge-warning" : "badge-success";
          const bText = v.status === "CANCELLED" ? "Cancelled" : v.isPdc ? "PDC" : "Posted";
          return `<tr>
            <td class="num">${escapeHtml(v.date)}</td>
            <td><span class="badge badge-info">${escapeHtml(v.voucherType)}</span></td>
            <td class="num" style="font-weight:600;">${escapeHtml(v.voucherNo)}</td>
            <td>${escapeHtml(party)}</td>
            <td class="num text-right" style="font-weight:600;">${formatINR(totalPaise)}</td>
            <td class="text-center"><span class="badge ${bCls}">${bText}</span></td>
            <td class="text-right"><button type="button" onclick="openTaxInvoiceById('${escapeHtml(v.id)}')" class="btn btn-sm">PDF / Print</button></td>
          </tr>`;
        }).join("")
      : '<tr><td colspan="7" class="text-center" style="padding:24px;color:var(--text-muted);">No transactions recorded yet. Click "+ New Invoice" or import Tally/Excel data.</td></tr>';

    populateLedgerSelects();
    renderStockItemsTable();
    renderMsme43bhTable(msme);
    renderAuditTrailTable();
    renderEinvoicesTable();
    populateSettingsForm();
    renderBillingView();
    previewWhatsAppReminder();
    if (currentView === "reports") window.renderReports("tb");
  }

  function populateLedgerSelects() {
    const opts = state.ledgers.map((l) => `<option value="${escapeHtml(l.name)}">${escapeHtml(l.name)} (${escapeHtml(l.parentGroup)})</option>`).join("");
    for (const id of ["vchPartyLedger", "ivPartyLedger", "stmtPartySelect"]) {
      const sel = document.getElementById(id); if (!sel) continue;
      const prev = sel.value; sel.innerHTML = opts;
      if (prev && state.ledgers.some((l) => l.name === prev)) sel.value = prev;
    }
    const debtors = state.ledgers.filter((l) => l.parentGroup === "Sundry Debtors");
    document.getElementById("waPartySelect").innerHTML = (debtors.length ? debtors : state.ledgers).map((l) => `<option value="${escapeHtml(l.name)}">${escapeHtml(l.name)}</option>`).join("");
  }

  // Stock & Itemized Billing
  window.submitStockItem = async function (event) {
    event.preventDefault();
    const payload = {
      name: document.getElementById("stName").value.trim(),
      hsn_code: document.getElementById("stHsn").value.trim(),
      base_unit: document.getElementById("stUnit").value.trim() || "Nos",
      gst_rate: Number(document.getElementById("stGst").value || 5),
      selling_rate: Number(document.getElementById("stSellRate").value || 0),
      purchase_rate: Number(document.getElementById("stBuyRate").value || 0),
      opening_qty: Number(document.getElementById("stOpenQty").value || 0),
      opening_value: Number(document.getElementById("stOpenQty").value || 0) * Number(document.getElementById("stBuyRate").value || 0),
    };
    try {
      await apiFetch(`/accounting/companies/${state.company.id}/stock-items`, { method: "POST", body: JSON.stringify(payload) });
      document.getElementById("stName").value = "";
      showElMsg("stockFormFeedback", `Saved "${payload.name}" (HSN ${payload.hsn_code || "N/A"}).`, false);
      await window.syncWithBackend();
    } catch (err) { showElMsg("stockFormFeedback", String(err.message || err), true); }
  };

  function renderStockItemsTable() {
    const tbody = document.getElementById("stockItemsBody"); if (!tbody) return;
    tbody.innerHTML = (state.stockItems || []).length
      ? state.stockItems.map((it) => `<tr>
          <td style="font-weight:600;">${escapeHtml(it.name)}</td>
          <td class="num">${escapeHtml(it.hsn_code || "—")}</td>
          <td class="num">${escapeHtml(it.gst_rate)}%</td>
          <td class="num text-right">₹${Number(it.selling_rate || 0).toFixed(2)}</td>
          <td class="num text-right">${escapeHtml(it.opening_qty)} ${escapeHtml(it.base_unit)}</td>
          <td class="num text-right" style="font-weight:700;color:var(--success);">${escapeHtml(it.closing_qty ?? it.opening_qty)} ${escapeHtml(it.base_unit)}</td>
        </tr>`).join("")
      : '<tr><td colspan="6" class="text-center" style="padding:20px;color:var(--text-muted);">No stock items added yet.</td></tr>';
  }

  window.setBillingEntryMode = function (mode) {
    billingEntryMode = mode === "item" && ["SALES", "PURCHASE"].includes(currentVoucherType) ? "item" : "ledger";
    const isItem = billingEntryMode === "item";
    document.getElementById("itemInvoicePanel").classList.toggle("hidden", !isItem);
    document.getElementById("voucherForm").classList.toggle("hidden", isItem);
    document.getElementById("modeItemBtn").className = isItem ? "btn btn-sm btn-primary" : "btn btn-sm";
    document.getElementById("modeLedgerBtn").className = !isItem ? "btn btn-sm btn-primary" : "btn btn-sm";
  };

  function resetItemInvoiceRows() {
    const first = state.stockItems[0];
    itemInvoiceDrafts = [{
      item_name: first ? first.name : "Goods Supply",
      hsn_code: first ? (first.hsn_code || "5407") : "5407",
      qty: 10, unit: first ? (first.base_unit || "Mtr") : "Nos",
      rate: first ? Number(first.selling_rate || 450) : 1000,
      gst_rate: first ? Number(first.gst_rate || 5) : 5,
    }];
    renderItemInvoiceRows();
  }

  window.onItemPartyChanged = function () {
    const led = state.ledgers.find((l) => l.name === document.getElementById("ivPartyLedger").value);
    if (led) document.getElementById("ivPartyGstin").value = led.gstin || "";
    updateItemInvoiceTotals();
  };
  window.addItemInvoiceRow = function () {
    itemInvoiceDrafts.push({ item_name: "", hsn_code: "5407", qty: 1, unit: "Nos", rate: 0, gst_rate: 5 });
    renderItemInvoiceRows();
  };

  function renderItemInvoiceRows() {
    const tbody = document.getElementById("ivLinesBody");
    const stockNames = (state.stockItems || []).map((s) => `<option value="${escapeHtml(s.name)}">${escapeHtml(s.name)}</option>`).join("");
    tbody.innerHTML = itemInvoiceDrafts.map((row, idx) => `<tr>
      <td><input list="stockItemsDatalist" type="text" value="${escapeHtml(row.item_name)}" onchange="window.__books.pickStockItem(${idx}, this.value)" placeholder="Item / Service Name" /></td>
      <td><input type="text" value="${escapeHtml(row.hsn_code)}" oninput="window.__books.upItem(${idx}, 'hsn_code', this.value)" class="num" /></td>
      <td><input type="number" step="0.01" min="0.01" value="${row.qty}" oninput="window.__books.upItem(${idx}, 'qty', Number(this.value))" class="num text-right" /></td>
      <td><input type="text" value="${escapeHtml(row.unit)}" oninput="window.__books.upItem(${idx}, 'unit', this.value)" /></td>
      <td><input type="number" step="0.01" min="0" value="${row.rate}" oninput="window.__books.upItem(${idx}, 'rate', Number(this.value))" class="num text-right" /></td>
      <td><input type="number" step="0.01" min="0" max="28" value="${row.gst_rate}" oninput="window.__books.upItem(${idx}, 'gst_rate', Number(this.value))" class="num text-right" /></td>
      <td class="num text-right" style="font-weight:700;" id="ivRowTot_${idx}">₹0.00</td>
      <td class="text-center"><button type="button" onclick="window.__books.rmItem(${idx})" class="btn btn-ghost btn-sm" style="color:var(--danger);">✕</button></td>
    </tr>`).join("");
    let dl = document.getElementById("stockItemsDatalist");
    if (!dl) { dl = document.createElement("datalist"); dl.id = "stockItemsDatalist"; document.body.appendChild(dl); }
    dl.innerHTML = stockNames;
    updateItemInvoiceTotals();
  }

  function updateItemInvoiceTotals() {
    let taxableP = 0; let taxP = 0;
    itemInvoiceDrafts.forEach((r, idx) => {
      const sub = Math.round(Number(r.qty || 0) * Number(r.rate || 0) * 100);
      const tx = Math.round((sub * Number(r.gst_rate || 0)) / 100);
      taxableP += sub; taxP += tx;
      const cell = document.getElementById(`ivRowTot_${idx}`);
      if (cell) cell.textContent = formatINR(sub + tx);
    });
    document.getElementById("ivTaxSummary").textContent = `Taxable: ${formatINR(taxableP)} · GST: ${formatINR(taxP)} · Total: ${formatINR(taxableP + taxP)}`;
  }

  window.submitItemInvoiceForm = async function (event) {
    event.preventDefault();
    try {
      const res = await apiFetch(`/accounting/companies/${state.company.id}/invoices/itemized`, {
        method: "POST",
        body: JSON.stringify({
          voucher_type: currentVoucherType === "PURCHASE" ? "PURCHASE" : "SALES",
          party_name: document.getElementById("ivPartyLedger").value,
          voucher_no: document.getElementById("ivNo").value.trim(),
          voucher_date: document.getElementById("ivDate").value || isoToday(),
          party_gstin: document.getElementById("ivPartyGstin").value.trim().toUpperCase(),
          narration: document.getElementById("ivNarration").value.trim(),
          items: itemInvoiceDrafts,
        }),
      });
      await window.syncWithBackend();
      const fb = document.getElementById("ivFeedback");
      fb.className = "notice notice-success";
      fb.classList.remove("hidden");
      fb.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;"><span>Saved invoice <strong>${escapeHtml(res.voucher_no)}</strong> (₹${escapeHtml(res.total_amount)})</span><button type="button" onclick="openTaxInvoiceById('${escapeHtml(res.voucher_id)}')" class="btn btn-primary btn-sm">Open Tax Invoice PDF</button></div>`;
      await window.openTaxInvoiceById(res.voucher_id);
    } catch (err) { showElMsg("ivFeedback", String(err.message || err), true); }
  };

  // Standard Accounting Dr/Cr Vouchers
  function renderVoucherLines() {
    document.getElementById("voucherLinesBody").innerHTML = voucherLineDrafts.map((line, idx) => {
      const opts = state.ledgers.map((l) => `<option value="${escapeHtml(l.name)}" ${l.name === line.ledgerName ? "selected" : ""}>${escapeHtml(l.name)}</option>`).join("");
      return `<tr>
        <td><select onchange="window.__books.updateLine(${idx}, 'drCr', this.value)" class="num"><option value="DR" ${line.drCr === "DR" ? "selected" : ""}>Dr</option><option value="CR" ${line.drCr === "CR" ? "selected" : ""}>Cr</option></select></td>
        <td><select onchange="window.__books.updateLine(${idx}, 'ledgerName', this.value)">${opts}</select></td>
        <td><input type="text" value="${escapeHtml(line.billRef || "")}" oninput="window.__books.updateLine(${idx}, 'billRef', this.value)" placeholder="Ref #" class="num" /></td>
        <td><input type="number" step="0.01" min="0" value="${(line.amountPaise / 100).toFixed(2)}" oninput="window.__books.updateLineAmount(${idx}, this.value)" class="num text-right" /></td>
        <td class="text-center"><button type="button" onclick="window.__books.removeLine(${idx})" class="btn btn-ghost btn-sm" style="color:var(--danger);">✕</button></td>
      </tr>`;
    }).join("");
    updateVoucherTotals();
  }

  function updateVoucherTotals() {
    let dr = 0; let cr = 0;
    for (const l of voucherLineDrafts) { if (l.drCr === "DR") dr += l.amountPaise; else cr += l.amountPaise; }
    document.getElementById("sumDebitDisplay").textContent = formatINR(dr);
    document.getElementById("sumCreditDisplay").textContent = formatINR(cr);
    const badge = document.getElementById("balanceCheckBadge");
    if (dr > 0 && dr === cr) { badge.textContent = "BALANCED"; badge.className = "badge badge-success"; }
    else { badge.textContent = `DIFF ${formatINR(Math.abs(dr - cr))}`; badge.className = "badge badge-danger"; }
  }

  function setVoucherType(vtype) {
    currentVoucherType = vtype;
    document.querySelectorAll(".vtype-btn").forEach((btn) => {
      btn.className = btn.getAttribute("data-vtype") === vtype ? "vtype-btn btn btn-sm btn-primary" : "vtype-btn btn btn-sm";
    });
    document.getElementById("beginnerHintText").textContent = BEGINNER_HINTS[vtype] || BEGINNER_HINTS.JOURNAL;
    const prefix = (state.license && state.license.invoice_prefix) || "INV/26-27/";
    const nextNum = String(state.vouchers.length + 101);
    document.getElementById("vchNo").value = vtype === "SALES" ? `${prefix}${nextNum}` : `${vtype.slice(0, 3)}/${nextNum}`;
    document.getElementById("ivNo").value = vtype === "SALES" ? `${prefix}${nextNum}` : `PUR/${nextNum}`;
    document.getElementById("ivDate").value = isoToday();
    document.getElementById("quickGstBox").style.display = vtype === "SALES" || vtype === "PURCHASE" ? "grid" : "none";
    document.getElementById("modeItemBtn").style.display = vtype === "SALES" || vtype === "PURCHASE" ? "inline-flex" : "none";

    const firstLedger = (state.ledgers[0] && state.ledgers[0].name) || "Cash";
    const bankLedger = (state.ledgers.find((l) => l.parentGroup === "Bank Accounts") || state.ledgers[0] || { name: "HDFC Bank Current A/c" }).name;
    const debtor = (state.ledgers.find((l) => l.parentGroup === "Sundry Debtors") || { name: firstLedger }).name;
    const creditor = (state.ledgers.find((l) => l.parentGroup === "Sundry Creditors") || { name: firstLedger }).name;

    if (vtype === "SALES") {
      voucherLineDrafts = [{ drCr: "DR", ledgerName: debtor, billRef: document.getElementById("vchNo").value, amountPaise: 1050000 }, { drCr: "CR", ledgerName: "Sales GST", billRef: "", amountPaise: 1000000 }, { drCr: "CR", ledgerName: "CGST Output", billRef: "", amountPaise: 25000 }, { drCr: "CR", ledgerName: "SGST Output", billRef: "", amountPaise: 25000 }];
    } else if (vtype === "PURCHASE") {
      voucherLineDrafts = [{ drCr: "DR", ledgerName: "Purchase GST", billRef: "", amountPaise: 1000000 }, { drCr: "DR", ledgerName: "CGST Input", billRef: "", amountPaise: 25000 }, { drCr: "DR", ledgerName: "SGST Input", billRef: "", amountPaise: 25000 }, { drCr: "CR", ledgerName: creditor, billRef: document.getElementById("vchNo").value, amountPaise: 1050000 }];
    } else if (vtype === "RECEIPT") {
      voucherLineDrafts = [{ drCr: "DR", ledgerName: bankLedger, billRef: "", amountPaise: 2500000 }, { drCr: "CR", ledgerName: debtor, billRef: "", amountPaise: 2500000 }];
    } else if (vtype === "PAYMENT") {
      voucherLineDrafts = [{ drCr: "DR", ledgerName: creditor, billRef: "", amountPaise: 2500000 }, { drCr: "CR", ledgerName: bankLedger, billRef: "", amountPaise: 2500000 }];
    } else {
      voucherLineDrafts = [{ drCr: "DR", ledgerName: bankLedger, billRef: "", amountPaise: 1000000 }, { drCr: "CR", ledgerName: firstLedger, billRef: "", amountPaise: 1000000 }];
    }
    window.setBillingEntryMode(["SALES", "PURCHASE"].includes(vtype) ? billingEntryMode : "ledger");
    renderVoucherLines();
    resetItemInvoiceRows();
  }

  window.onVoucherPartyChanged = function () {
    const led = state.ledgers.find((l) => l.name === document.getElementById("vchPartyLedger").value);
    if (led && led.gstin && led.gstin.length >= 2) { document.getElementById("quickPartyState").value = led.gstin.slice(0, 2); window.recalcQuickGst(); }
  };

  window.recalcQuickGst = function () {
    const taxablePaise = toPaise(document.getElementById("quickTaxable").value || "10000");
    const rate = Number(document.getElementById("vchGstRate").value || 5);
    const partyState = (document.getElementById("quickPartyState").value || "24").trim().padStart(2, "0");
    const isInter = partyState !== state.company.stateCode;
    const totalTaxPaise = Math.round((taxablePaise * rate) / 100);
    const cgst = isInter ? 0 : Math.floor(totalTaxPaise / 2);
    const sgst = isInter ? 0 : totalTaxPaise - cgst;
    const igst = isInter ? totalTaxPaise : 0;
    const gross = taxablePaise + totalTaxPaise;
    document.getElementById("quickGstPreview").textContent = isInter
      ? `IGST (${rate}%): ${formatINR(igst)} · Total: ${formatINR(gross)}`
      : `CGST: ${formatINR(cgst)} · SGST: ${formatINR(sgst)} · Total: ${formatINR(gross)}`;
    return { taxablePaise, cgst, sgst, igst, gross, isInter };
  };

  window.applyQuickGstToLines = function () {
    const calc = window.recalcQuickGst();
    const party = document.getElementById("vchPartyLedger").value || "Cash";
    const vNo = document.getElementById("vchNo").value || "INV-NEW";
    if (currentVoucherType === "SALES") {
      voucherLineDrafts = [{ drCr: "DR", ledgerName: party, billRef: vNo, amountPaise: calc.gross }, { drCr: "CR", ledgerName: "Sales GST", billRef: "", amountPaise: calc.taxablePaise }];
      if (calc.isInter && calc.igst > 0) voucherLineDrafts.push({ drCr: "CR", ledgerName: "IGST Output", billRef: "", amountPaise: calc.igst });
      else if (calc.cgst > 0 || calc.sgst > 0) { voucherLineDrafts.push({ drCr: "CR", ledgerName: "CGST Output", billRef: "", amountPaise: calc.cgst }, { drCr: "CR", ledgerName: "SGST Output", billRef: "", amountPaise: calc.sgst }); }
    } else if (currentVoucherType === "PURCHASE") {
      voucherLineDrafts = [{ drCr: "DR", ledgerName: "Purchase GST", billRef: "", amountPaise: calc.taxablePaise }];
      if (calc.isInter && calc.igst > 0) voucherLineDrafts.push({ drCr: "DR", ledgerName: "IGST Input", billRef: "", amountPaise: calc.igst });
      else if (calc.cgst > 0 || calc.sgst > 0) { voucherLineDrafts.push({ drCr: "DR", ledgerName: "CGST Input", billRef: "", amountPaise: calc.cgst }, { drCr: "DR", ledgerName: "SGST Input", billRef: "", amountPaise: calc.sgst }); }
      voucherLineDrafts.push({ drCr: "CR", ledgerName: party, billRef: vNo, amountPaise: calc.gross });
    }
    renderVoucherLines();
  };

  window.addVoucherLine = function () {
    voucherLineDrafts.push({ drCr: "DR", ledgerName: (state.ledgers[0] && state.ledgers[0].name) || "Cash", billRef: "", amountPaise: 0 });
    renderVoucherLines();
  };

  window.submitVoucherForm = async function (event) {
    event.preventDefault();
    let dr = 0; let cr = 0;
    for (const l of voucherLineDrafts) {
      if (l.amountPaise <= 0) { showElMsg("voucherFormFeedback", "Every line needs a positive amount.", true); return; }
      if (l.drCr === "DR") dr += l.amountPaise; else cr += l.amountPaise;
    }
    if (dr === 0 || dr !== cr) { showElMsg("voucherFormFeedback", `Double-entry mismatch: ${formatINR(dr)} != ${formatINR(cr)}`, true); return; }
    try {
      const res = await apiFetch(`/accounting/companies/${state.company.id}/vouchers`, {
        method: "POST",
        body: JSON.stringify({
          voucher_type: currentVoucherType,
          voucher_no: document.getElementById("vchNo").value.trim() || "VCH-01",
          voucher_date: document.getElementById("vchDate").value || isoToday(),
          narration: document.getElementById("vchNarration").value.trim() || `${currentVoucherType} entry`,
          is_pdc: document.getElementById("vchIsPdc").checked,
          entries: voucherLineDrafts.map((l) => ({ ledger_name: l.ledgerName, dr_cr: l.drCr, amount: Number((l.amountPaise / 100).toFixed(2)), bill_ref: l.billRef || "" })),
        }),
      });
      await window.syncWithBackend();
      const fb = document.getElementById("voucherFormFeedback");
      fb.className = "notice notice-success";
      fb.classList.remove("hidden");
      fb.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;"><span>Posted ${escapeHtml(res.voucher_no)} (${formatINR(dr)}).</span><button type="button" onclick="openTaxInvoiceById('${escapeHtml(res.voucher_id)}')" class="btn btn-primary btn-sm">Print PDF</button></div>`;
      setVoucherType(currentVoucherType);
    } catch (err) { showElMsg("voucherFormFeedback", String(err.message || err), true); }
  };

  // 1-Line Smart Draft
  function syncQuickHelperFromDraft(draft) {
    const entries = draft.entries || [];
    const isTaxLedger = (name) => /\b(cgst|sgst|igst|output|input)\b/i.test(name || "");
    const partyEntry = entries.find((e) => (draft.voucherType === "SALES" ? e.drCr === "DR" : e.drCr === "CR") && !isTaxLedger(e.ledgerName)) || entries.find((e) => !isTaxLedger(e.ledgerName));
    if (partyEntry) {
      const partyEl = document.getElementById("vchPartyLedger");
      if ([...partyEl.options].some((o) => o.value === partyEntry.ledgerName)) partyEl.value = partyEntry.ledgerName;
      if (partyEntry.billRef) document.getElementById("vchNo").value = partyEntry.billRef;
    }
    const baseEntry = entries.find((e) => /(sales gst|purchase gst)/i.test(e.ledgerName));
    if (baseEntry && baseEntry.amountPaise > 0) {
      document.getElementById("quickTaxable").value = (baseEntry.amountPaise / 100).toFixed(2);
      const taxPaise = entries.filter((e) => isTaxLedger(e.ledgerName)).reduce((s, e) => s + e.amountPaise, 0);
      const pct = String(Math.round((taxPaise * 100) / baseEntry.amountPaise));
      const rateEl = document.getElementById("vchGstRate");
      if ([...rateEl.options].some((o) => o.value === pct)) rateEl.value = pct;
      window.onVoucherPartyChanged(); window.recalcQuickGst();
    }
  }

  window.runNaturalEntryParse = async function (event) {
    event.preventDefault();
    const sentence = document.getElementById("naturalEntryInput").value.trim();
    if (!sentence) return;
    try {
      const d = await apiFetch("/accounting/natural-entry/parse", { method: "POST", body: JSON.stringify({ sentence, company_state_code: state.company.stateCode }) });
      const draft = { voucherType: d.voucher_type, isPdc: Boolean(d.is_pdc), narration: d.narration, entries: d.entries.map((e) => ({ ledgerName: e.ledger_name, drCr: e.dr_cr, amountPaise: toPaise(e.amount), billRef: e.bill_ref || "" })) };
      for (const e of draft.entries) {
        const existing = state.ledgers.find((l) => l.name.toLowerCase() === e.ledgerName.toLowerCase());
        if (existing) e.ledgerName = existing.name;
        else {
          const grp = /\b(cgst|sgst|igst)\b/i.test(e.ledgerName) ? "Duties & Taxes" : draft.voucherType === "SALES" ? "Sundry Debtors" : "Sundry Creditors";
          state.ledgers.push({ name: e.ledgerName, parentGroup: grp, nature: GROUP_NATURE[grp], gstin: "", msmeCategory: "NONE", openingPaise: 0, openingDrCr: "DR" });
        }
      }
      populateLedgerSelects(); window.switchView("voucher"); setVoucherType(draft.voucherType); window.setBillingEntryMode("ledger");
      voucherLineDrafts = draft.entries; syncQuickHelperFromDraft(draft);
      document.getElementById("vchIsPdc").checked = Boolean(draft.isPdc); document.getElementById("vchNarration").value = draft.narration;
      renderVoucherLines();
      showElMsg("naturalEntryStatus", `Drafted ${draft.voucherType} voucher — review lines below and click Post Voucher.`, false);
    } catch (err) { showElMsg("naturalEntryStatus", String(err.message || err), true); }
  };

  // Print & Party Khata
  window.openTaxInvoiceById = async function (voucherId) {
    try { window.BooksPrint.openTaxInvoiceModal(await apiFetch(`/accounting/companies/${state.company.id}/vouchers/${encodeURIComponent(voucherId)}/print`)); }
    catch (err) { alert(String(err.message || err)); }
  };

  window.loadPartyStatementUI = async function () {
    const party = document.getElementById("stmtPartySelect").value; if (!party) return;
    try {
      const stmt = await apiFetch(`/accounting/companies/${state.company.id}/party-statement?ledger_name=${encodeURIComponent(party)}`);
      lastPartyStatement = stmt;
      document.getElementById("stmtBalanceBanner").innerHTML = `<strong>${escapeHtml(stmt.ledger.name)}</strong> · Opening: ₹${escapeHtml(stmt.opening_balance)} ${escapeHtml(stmt.opening_side)} · Closing Balance: <strong style="color:var(--brand);">₹${escapeHtml(stmt.closing_balance)} ${escapeHtml(stmt.closing_side)}</strong>`;
      document.getElementById("stmtTxnsBody").innerHTML = (stmt.transactions || []).length
        ? stmt.transactions.map((t) => `<tr><td class="num">${escapeHtml(t.date)}</td><td><span class="badge badge-neutral">${escapeHtml(t.voucher_type)}</span></td><td class="num">${escapeHtml(t.voucher_no)}</td><td>${escapeHtml(t.narration || t.bill_ref || "-")}</td><td class="num text-right">${Number(t.debit) > 0 ? "₹" + Number(t.debit).toFixed(2) : "—"}</td><td class="num text-right">${Number(t.credit) > 0 ? "₹" + Number(t.credit).toFixed(2) : "—"}</td><td class="num text-right" style="font-weight:700;">₹${Number(t.running_balance).toFixed(2)} ${escapeHtml(t.balance_side)}</td></tr>`).join("")
        : '<tr><td colspan="7" class="text-center" style="padding:18px;color:var(--text-muted);">No transactions recorded for this account.</td></tr>';
    } catch (_e) {}
  };
  window.printCurrentPartyStatement = function () { if (lastPartyStatement) window.BooksPrint.openPartyStatementModal(state.company.name, lastPartyStatement); };

  // Company Settings & Commercial Billing
  function populateSettingsForm() {
    const lic = state.license || {}; const bank = lic.bank_details || {};
    document.getElementById("cfgBizName").value = state.company.name || "";
    document.getElementById("cfgGstin").value = state.company.gstin || "";
    document.getElementById("cfgInvPrefix").value = lic.invoice_prefix || "INV/26-27/";
    document.getElementById("cfgUpiVpa").value = lic.upi_vpa || "";
    document.getElementById("cfgBankName").value = bank.bank_name || "";
    document.getElementById("cfgBankAc").value = bank.account_no || "";
    document.getElementById("cfgBankIfsc").value = bank.ifsc || "";
  }
  window.saveBusinessSettingsUI = async function (event) {
    event.preventDefault();
    try {
      await apiFetch(`/accounting/companies/${state.company.id}/settings`, {
        method: "PUT",
        body: JSON.stringify({
          business_name: document.getElementById("cfgBizName").value.trim(),
          gstin: document.getElementById("cfgGstin").value.trim().toUpperCase(),
          invoice_prefix: document.getElementById("cfgInvPrefix").value.trim(),
          upi_vpa: document.getElementById("cfgUpiVpa").value.trim(),
          bank_details: { bank_name: document.getElementById("cfgBankName").value.trim(), account_no: document.getElementById("cfgBankAc").value.trim(), ifsc: document.getElementById("cfgBankIfsc").value.trim().toUpperCase() },
        }),
      });
      await window.syncWithBackend();
      showElMsg("settingsFeedback", "Business GSTIN, Invoice Prefix & UPI settings saved.", false);
    } catch (err) { showElMsg("settingsFeedback", String(err.message || err), true); }
  };

  function renderBillingView() {
    const lic = state.license || {};
    document.getElementById("billingActiveCard").innerHTML = `Workspace: <strong>${escapeHtml(state.company.name)}</strong> · Plan: <strong>${escapeHtml(lic.plan_tier || "TRIAL")} (${escapeHtml(lic.license_status || "ACTIVE")})</strong> ${lic.valid_until ? `· Valid until ${escapeHtml(String(lic.valid_until).slice(0, 10))}` : ""}`;
    document.getElementById("billingPlansGrid").innerHTML = ["STARTER", "GROWTH", "ENTERPRISE"].map((k) => {
      const p = plansCatalog[k] || DEFAULT_PLANS[k];
      const feats = (p.features || []).map((f) => `<li style="margin-bottom:5px;font-size:12px;color:var(--text-secondary);">✓ ${escapeHtml(f)}</li>`).join("");
      return `<div class="plan-card ${k === "GROWTH" ? "recommended" : ""}">
        <div>
          <span class="badge ${k === "GROWTH" ? "badge-info" : "badge-neutral"}" style="margin-bottom:8px;">${escapeHtml(p.badge || k)}</span>
          <div style="font-size:15px;font-weight:700;">${escapeHtml(p.name)}</div>
          <div class="num" style="font-size:24px;font-weight:700;margin:6px 0 12px;">₹${Number(p.annual_fee_inr).toLocaleString("en-IN")}<span style="font-size:11px;font-weight:400;color:var(--text-muted);"> / year</span></div>
          <ul style="list-style:none;padding:0;margin:0;">${feats}</ul>
        </div>
        <button type="button" onclick="createPlanOrderUI('${k}')" class="btn ${k === "GROWTH" ? "btn-primary" : ""}" style="width:100%;">Upgrade &amp; Pay via UPI</button>
      </div>`;
    }).join("");
  }

  window.createPlanOrderUI = async function (planTier) {
    if (!session || session.mode !== "tenant") {
      showElMsg("billingFeedback", "Please create or sign in to a business account first to purchase a license.", true);
      window.openAuthModal(); return;
    }
    try {
      const ord = await apiFetch(`/accounting/companies/${state.company.id}/billing/orders`, {
        method: "POST", body: JSON.stringify({ plan_tier: planTier, payment_method: "UPI_MANUAL", ca_partner_id: document.getElementById("billingCaCode").value.trim() }),
      });
      activeCheckoutOrder = ord;
      document.getElementById("activeOrderBox").classList.remove("hidden");
      const rails = ord.payment_rails || {};
      const upiNote = rails.upi_configured ? `<div><strong>Pay ₹${escapeHtml(ord.amount_inr)} to UPI:</strong> ${escapeHtml(rails.upi_vpa)}</div>` : `<div>Set <code>FOUNDER_UPI_VPA</code> in server environment to display instant QR. Submit UTR below after transfer.</div>`;
      const bankNote = rails.bank_configured ? `<div><strong>NEFT/IMPS:</strong> ${escapeHtml(rails.bank_name)} · A/C ${escapeHtml(rails.bank_account)} · IFSC ${escapeHtml(rails.bank_ifsc)}</div>` : "";
      document.getElementById("orderDetailsText").innerHTML = `<div style="font-weight:700;font-size:13px;">Order ${escapeHtml(ord.order_id)} — ${escapeHtml(ord.plan_tier)} (₹${escapeHtml(ord.amount_inr)})</div>${upiNote}${bankNote}`;
      if (ord.upi_uri && window.BooksQR) window.BooksQR.drawToCanvas(document.getElementById("orderQrCanvas"), ord.upi_uri, 148);
      await loadCompanyOrdersTable();
    } catch (err) { showElMsg("billingFeedback", String(err.message || err), true); }
  };

  window.submitOrderUtrUI = async function (event) {
    event.preventDefault();
    if (!activeCheckoutOrder) return;
    try {
      const res = await apiFetch(`/accounting/companies/${state.company.id}/billing/orders/${encodeURIComponent(activeCheckoutOrder.order_id)}/utr`, {
        method: "POST", body: JSON.stringify({ utr_reference: document.getElementById("utrInput").value.trim(), payer_upi: document.getElementById("payerUpiInput").value.trim() }),
      });
      showElMsg("billingFeedback", `UTR ${res.utr_reference} submitted for verification. Click Check Activation Status once approved.`, false);
      await loadCompanyOrdersTable();
    } catch (err) { showElMsg("billingFeedback", String(err.message || err), true); }
  };

  async function loadCompanyOrdersTable() {
    if (!session || !session.activeCompanyId) return;
    try {
      const res = await apiFetch(`/accounting/companies/${state.company.id}/billing/orders`);
      document.getElementById("billingOrdersBody").innerHTML = (res.orders || []).length
        ? res.orders.map((o) => `<tr><td class="num">${escapeHtml(o.order_id)}</td><td>${escapeHtml(o.plan_tier)}</td><td class="num">₹${escapeHtml(o.amount_inr)}</td><td class="num">${escapeHtml(o.utr_reference || "—")}</td><td class="text-right"><span class="badge ${o.status === "ACTIVATED" ? "badge-success" : "badge-warning"}">${escapeHtml(o.status)}</span></td></tr>`).join("")
        : '<tr><td colspan="5" class="text-center" style="padding:14px;color:var(--text-muted);">No orders created yet.</td></tr>';
    } catch (_e) {}
  }

  window.refreshBillingStatusUI = async function () {
    await window.syncWithBackend(); await loadCompanyOrdersTable();
    showElMsg("billingFeedback", `License Status: ${state.license.plan_tier} (${state.license.license_status})`, false);
  };

  // Migrator, Vault & Compliance Helpers
  window.loadSampleTallyXML = function () {
    uploadedXlsxBase64 = null; uploadedFileName = "tally_erp9_export.xml";
    document.getElementById("tallyXmlInput").value = `<ENVELOPE><HEADER><TALLYREQUEST>Export Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA><REQUESTDATA><TALLYMESSAGE><LEDGER NAME="Patel Textile Agency" Action="Create"><PARENT>Sundry Debtors</PARENT><PARTYGSTIN>24AABCP9911A1Z4</PARTYGSTIN><OPENINGBALANCE>-50000.00</OPENINGBALANCE></LEDGER></TALLYMESSAGE><TALLYMESSAGE><LEDGER NAME="Opening Capital" Action="Create"><PARENT>Capital Account</PARENT><OPENINGBALANCE>50000.00</OPENINGBALANCE></LEDGER></TALLYMESSAGE></REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>`;
  };
  window.loadSampleVyaparZohoCSV = function () {
    uploadedXlsxBase64 = null; uploadedFileName = "vyapar_zoho_invoices.csv";
    document.getElementById("tallyXmlInput").value = `Invoice Number,Invoice Date,Party Name,GSTIN,Transaction Type,SubTotal,Tax Amount,Total Amount\nVY-204,2026-11-19,Surat Fashion Hub,24AABCS7721Q1Z2,Sale,20000.00,1000.00,21000.00`;
  };
  window.handleUniversalFileUpload = function (event) {
    const file = event.target.files && event.target.files[0]; if (!file) return;
    uploadedFileName = file.name; const reader = new FileReader();
    if (file.name.toLowerCase().endsWith(".xlsx")) {
      reader.onload = () => { uploadedXlsxBase64 = uint8ToBase64(new Uint8Array(reader.result)); document.getElementById("tallyXmlInput").value = `[Loaded Excel: ${file.name} (${file.size} bytes)]`; };
      reader.readAsArrayBuffer(file);
    } else {
      uploadedXlsxBase64 = null; reader.onload = () => { document.getElementById("tallyXmlInput").value = String(reader.result || ""); }; reader.readAsText(file);
    }
  };
  window.previewUniversalMigrationUI = async function () {
    try {
      const data = await apiFetch("/accounting/migrate/preview", { method: "POST", body: JSON.stringify({ filename: uploadedFileName, raw_text: uploadedXlsxBase64 ? null : document.getElementById("tallyXmlInput").value.trim(), raw_base64: uploadedXlsxBase64, source_hint: document.getElementById("migrateSourceHint").value || null }) });
      showElMsg("tallyImportResult", `Format Detected: ${data.detected_source} · Ledgers: ${data.summary.ledgers_count} · Stock: ${data.summary.stock_items_count} · Vouchers: ${data.summary.vouchers_count}`, false);
    } catch (err) { showElMsg("tallyImportResult", String(err.message || err), true); }
  };
  window.commitUniversalMigrationUI = async function () {
    try {
      const data = await apiFetch(`/accounting/companies/${state.company.id}/migrate/commit`, { method: "POST", body: JSON.stringify({ filename: uploadedFileName, raw_text: uploadedXlsxBase64 ? null : document.getElementById("tallyXmlInput").value.trim(), raw_base64: uploadedXlsxBase64, source_hint: document.getElementById("migrateSourceHint").value || null }) });
      await window.syncWithBackend();
      showElMsg("tallyImportResult", `Imported ${data.imported_ledgers} ledgers & ${data.imported_vouchers} vouchers · Trial Balance Parity: ${data.trial_balance_parity.is_balanced ? "0.00 Balanced" : data.trial_balance_parity.variance}`, false);
    } catch (err) { showElMsg("tallyImportResult", String(err.message || err), true); }
  };

  window.downloadEncryptedAlgobook = async function () {
    try {
      const env = await sealAlgobkBrowser({ schema: "algorise_booksos_v2", exported_at: new Date().toISOString(), state }, document.getElementById("vaultPassphrase").value);
      const url = URL.createObjectURL(new Blob([env], { type: "application/octet-stream" }));
      const a = document.createElement("a"); a.href = url; a.download = `${state.company.id}-${isoToday()}.algobook`; a.click(); URL.revokeObjectURL(url);
      showElMsg("vaultStatusBanner", `Encrypted ${env.length} bytes downloaded safely.`, false);
    } catch (err) { showElMsg("vaultStatusBanner", String(err.message || err), true); }
  };
  window.restoreFromAlgobookFile = function (event) {
    const file = event.target.files && event.target.files[0]; if (!file) return;
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        const dec = await unsealAlgobkBrowser(new Uint8Array(reader.result), document.getElementById("vaultPassphrase").value);
        if (dec.state) state = dec.state; renderAll();
        showElMsg("vaultStatusBanner", `Decrypted locally: ${state.vouchers.length} transactions restored.`, false);
      } catch (err) { showElMsg("vaultStatusBanner", `Restore failed: ${err.message}`, true); }
    };
    reader.readAsArrayBuffer(file);
  };
  window.pushVaultToCloud = async function () {
    try {
      const env = await sealAlgobkBrowser({ schema: "algorise_booksos_v2", exported_at: new Date().toISOString(), state }, document.getElementById("vaultPassphrase").value);
      const data = await apiFetch(`/accounting/companies/${state.company.id}/vault/sync-push`, { method: "POST", body: JSON.stringify({ device_id: "browser_e2ee", envelope_b64: uint8ToBase64(env) }) });
      showElMsg("vaultStatusBanner", `Synced encrypted vault v${data.version_seq} (${data.size_bytes} bytes).`, false);
    } catch (err) { showElMsg("vaultStatusBanner", String(err.message || err), true); }
  };
  window.pullVaultFromCloud = async function () {
    try {
      const data = await apiFetch(`/accounting/companies/${state.company.id}/vault/sync-pull`);
      if (!data.exists) throw new Error("No cloud backup pushed yet.");
      const dec = await unsealAlgobkBrowser(base64ToUint8(data.envelope_b64), document.getElementById("vaultPassphrase").value);
      if (dec.state) state = dec.state; renderAll();
      showElMsg("vaultStatusBanner", `Pulled & decrypted vault v${data.version_seq}.`, false);
    } catch (err) { showElMsg("vaultStatusBanner", String(err.message || err), true); }
  };
  window.dispatchGmailSmtpBackup = async function () {
    try {
      const data = await apiFetch(`/accounting/companies/${state.company.id}/vault/gmail-smtp-backup`, { method: "POST", body: JSON.stringify({ passphrase: document.getElementById("vaultPassphrase").value, recipient_email: document.getElementById("vaultGmailEmail").value.trim(), gmail_app_password: document.getElementById("vaultGmailAppPass").value.trim() }) });
      showElMsg("vaultStatusBanner", `Encrypted ${data.file_name} sent directly to ${data.recipient}.`, false);
    } catch (err) { showElMsg("vaultStatusBanner", String(err.message || err), true); }
  };
  window.generateGoogleOAuthLink = async function () {
    try {
      const data = await apiFetch("/accounting/vault/google-oauth-url", { method: "POST", body: JSON.stringify({ client_id: document.getElementById("googleClientId").value.trim(), redirect_uri: window.location.href.split("#")[0], include_sheets_opt_in: document.getElementById("optInSheetsMirror").checked }) });
      window.open(data.authorize_url, "_blank", "noopener,noreferrer");
      showElMsg("vaultStatusBanner", "Google authorization tab opened.", false);
    } catch (err) { showElMsg("vaultStatusBanner", String(err.message || err), true); }
  };
  window.uploadToGoogleDriveVault = async function () {
    try {
      await apiFetch(`/accounting/companies/${state.company.id}/vault/google-cloud-backup`, { method: "POST", body: JSON.stringify({ access_token: document.getElementById("googleAccessToken").value.trim(), passphrase: document.getElementById("vaultPassphrase").value, user_email: document.getElementById("vaultGmailEmail").value.trim() || null, upload_to_drive: true, insert_into_gmail: Boolean(document.getElementById("vaultGmailEmail").value.trim()), sync_optin_sheets: document.getElementById("optInSheetsMirror").checked }) });
      showElMsg("vaultStatusBanner", "Encrypted backup saved to your Google Drive & Gmail.", false);
    } catch (err) { showElMsg("vaultStatusBanner", String(err.message || err), true); }
  };

  window.generateEInvoiceUI = async function (event) {
    event.preventDefault();
    try {
      const rec = await apiFetch(`/accounting/companies/${state.company.id}/einvoice/generate`, { method: "POST", body: JSON.stringify({ seller_gstin: document.getElementById("einvSeller").value.trim().toUpperCase(), buyer_gstin: document.getElementById("einvBuyer").value.trim().toUpperCase(), doc_no: document.getElementById("einvDocNo").value.trim(), doc_date: isoToday(), items: [{ item_name: "Supply", hsn_code: document.getElementById("einvHsn").value.trim(), taxable_value: Number(document.getElementById("einvTaxable").value), gst_rate_pct: Number(document.getElementById("einvRate").value) }] }) });
      showElMsg("einvoiceResultBox", `IRN Generated: ${rec.irn} · Ack: ${rec.ack_no}`, false);
      await window.syncWithBackend();
    } catch (err) { showElMsg("einvoiceResultBox", String(err.message || err), true); }
  };
  window.cancelEinvoiceUI = async function (irn) {
    try { await apiFetch(`/accounting/companies/${state.company.id}/einvoice/${encodeURIComponent(irn)}/cancel`, { method: "POST", body: JSON.stringify({ reason: "Cancelled by user" }) }); await window.syncWithBackend(); } catch (_e) {}
  };
  function renderEinvoicesTable() {
    document.getElementById("einvoicesListBody").innerHTML = (state.einvoices || []).length
      ? state.einvoices.map((e) => `<tr><td class="num">${escapeHtml(e.doc_no)}</td><td class="num">${escapeHtml(e.buyer_gstin)}</td><td class="num" style="font-size:11px;">${escapeHtml(String(e.irn || "").slice(0, 14))}...</td><td class="num">${escapeHtml(e.ewb_no || "—")}</td><td class="num text-right">₹${escapeHtml(e.total_invoice_value)}</td><td class="text-right">${e.status === "ACTIVE" ? `<button type="button" onclick="cancelEinvoiceUI('${escapeHtml(e.irn)}')" class="btn btn-sm">Cancel</button>` : escapeHtml(e.status)}</td></tr>`).join("")
      : '<tr><td colspan="6" class="text-center" style="padding:16px;color:var(--text-muted);">No e-Invoices generated yet.</td></tr>';
  }
  window.probeLocalAlgoBridge = async function () {
    const out = document.getElementById("bridgeProbeResult");
    try { const r = await fetch("http://127.0.0.1:9095/status"); const d = await r.json(); out.innerHTML = `<span class="badge badge-success">Connected</span> Tally Port ${escapeHtml(d.tally_port)}`; }
    catch (_e) { out.innerHTML = `<span class="badge badge-warning">Offline</span> Start AlgoBridge Connector on your Tally PC to sync.`; }
  };
  window.runDemoGstr2bReconciliation = function () {
    document.getElementById("gstr2bSummaryGrid").innerHTML = `<div class="kpi-card kpi-success"><div class="kpi-label">Auto-Matched Invoices</div><div class="kpi-value num">1</div></div><div class="kpi-card kpi-warning"><div class="kpi-label">Value Discrepancies</div><div class="kpi-value num">1</div></div>`;
    document.getElementById("gstr2bBody").innerHTML = `<tr><td><span class="badge badge-success">Matched</span></td><td class="num">24AABCN4411K1Z3</td><td class="num">INV/26-27/0045</td><td class="num">45</td><td><span class="badge badge-info">ACCEPT</span></td><td>Prefix normalized cleanly</td></tr><tr><td><span class="badge badge-warning">Mismatch</span></td><td class="num">24AABCS9123P1Z8</td><td class="num">SYP/019</td><td class="num">SYP/019</td><td><span class="badge badge-neutral">PENDING</span></td><td>Review supplier GST difference</td></tr>`;
  };
  function renderMsme43bhTable(msme) {
    document.getElementById("msmeSummaryGrid").innerHTML = `<div class="kpi-card"><div class="kpi-label">Overdue 43B(h) Risk</div><div class="kpi-value num">${formatINR(msme.exposedPaise)}</div></div><div class="kpi-card kpi-warning"><div class="kpi-label">Due Within 5 Days</div><div class="kpi-value num">${formatINR(msme.criticalPaise)}</div></div><div class="kpi-card"><div class="kpi-label">Tracked Supplier Bills</div><div class="kpi-value num">${msme.alerts.length}</div></div>`;
    document.getElementById("msme43bhBody").innerHTML = msme.alerts.length
      ? msme.alerts.map((a) => `<tr><td>${escapeHtml(a.supplierName)}</td><td class="num">${escapeHtml(a.billRef)}</td><td class="num">${escapeHtml(a.billDate)}</td><td class="num">${escapeHtml(a.dueDate)}</td><td class="num text-right">${a.daysLeft}d</td><td class="num text-right">${formatINR(a.amountPaise)}</td><td class="text-center"><span class="badge ${a.status === "DISALLOWED" ? "badge-danger" : "badge-warning"}">${escapeHtml(a.status)}</span></td></tr>`).join("")
      : '<tr><td colspan="7" class="text-center" style="padding:16px;color:var(--text-muted);">No unpaid MSME supplier exposures found.</td></tr>';
  }
  function renderAuditTrailTable() {
    document.getElementById("auditTrailBody").innerHTML = state.auditBlocks.slice(0, 20).map((b) => `<tr><td class="num">#${b.blockIndex}</td><td class="num">${escapeHtml(String(b.timestampUtc || "").slice(0, 19))}</td><td><span class="badge badge-info">${escapeHtml(b.action)}</span></td><td class="num">${escapeHtml(b.entityId)}</td><td class="num">${escapeHtml(String(b.blockHash || "").slice(0, 18))}...</td></tr>`).join("");
  }
  window.verifyMerkleChainUI = async function () {
    try {
      const res = await apiFetch(`/accounting/companies/${state.company.id}/audit-trail/verify`);
      showElMsg("merkleVerifyBanner", res.valid ? `Audit Chain Intact: ${res.blocks_verified} verified records (MCA Rule 11g Compliant).` : `Tamper alert at record #${res.broken_at_block}`, !res.valid);
    } catch (_e) {}
  };

  window.renderReports = function (tab) {
    const c = document.getElementById("reportContainer"); const tb = computeTrialBalance();
    if (tab === "pdc") {
      const pdcs = state.vouchers.filter((v) => v.isPdc);
      c.innerHTML = pdcs.length ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Voucher No</th><th>Particulars</th><th class="text-right">Amount</th></tr></thead><tbody>${pdcs.map((p) => `<tr><td class="num">${escapeHtml(p.voucherNo)}</td><td>${escapeHtml(p.narration)}</td><td class="num text-right">${formatINR(p.entries.filter((e) => e.drCr === "DR").reduce((a, e) => a + e.amountPaise, 0))}</td></tr>`).join("")}</tbody></table></div>` : '<div class="notice">No pending Post-Dated Cheques.</div>';
      return;
    }
    if (tab === "pnl") {
      let inc = 0; let exp = 0;
      for (const r of tb.rows) { if (r.nature === "INCOME") inc += r.closeCr - r.closeDr; if (r.nature === "EXPENSE") exp += r.closeDr - r.closeCr; }
      c.innerHTML = `<div class="kpi-grid"><div class="kpi-card kpi-success"><div class="kpi-label">Total Income</div><div class="kpi-value num">${formatINR(inc)}</div></div><div class="kpi-card kpi-warning"><div class="kpi-label">Total Expenses</div><div class="kpi-value num">${formatINR(exp)}</div></div><div class="kpi-card kpi-brand"><div class="kpi-label">Net Profit</div><div class="kpi-value num">${formatINR(inc - exp)}</div></div></div>`;
      return;
    }
    c.innerHTML = `<div class="table-wrap"><table class="data-table"><thead><tr><th>Ledger Account</th><th>Group</th><th class="text-right">Debit</th><th class="text-right">Credit</th></tr></thead><tbody>${tb.rows.map((r) => `<tr><td style="font-weight:500;">${escapeHtml(r.ledgerName)}</td><td>${escapeHtml(r.parentGroup)}</td><td class="num text-right">${r.closeDr ? formatINR(r.closeDr) : "—"}</td><td class="num text-right">${r.closeCr ? formatINR(r.closeCr) : "—"}</td></tr>`).join("")}</tbody></table></div>`;
  };

  window.previewWhatsAppReminder = function () {
    const party = document.getElementById("waPartySelect").value || "Customer";
    const lang = document.getElementById("waLangSelect").value || "en";
    const upi = document.getElementById("waUpiInput").value.trim() || (state.license && state.license.upi_vpa) || "";
    const row = computeTrialBalance().rows.find((r) => r.ledgerName === party);
    const due = row ? formatINR(Math.max(0, row.closeDr - row.closeCr)) : "₹0.00";
    const upiLine = upi ? `\nUPI ID: ${upi}` : "";
    document.getElementById("waMessagePreview").textContent = lang === "gu"
      ? `નમસ્તે ${party} જી,\n${state.company.name} તરફથી ખાતાની બાકી રકમ ${due} કન્ફર્મ કરી પેમેન્ટ કરવા વિનંતી છે.${upiLine}`
      : lang === "hi"
      ? `Namaste ${party} ji,\n${state.company.name} ke hisab se aapka pending balance ${due} hai. Kripya payment kar ke CONFIRM reply karein.${upiLine}`
      : `Hello ${party},\nBalance confirmation from ${state.company.name}: ${due} pending.${upiLine}`;
  };
  window.copyWhatsAppMessage = function () { if (navigator.clipboard) navigator.clipboard.writeText(document.getElementById("waMessagePreview").textContent); };

  window.openMasterModal = function () {
    document.getElementById("mName").value = "";
    const dlg = document.getElementById("masterDialog"); if (!dlg.open) dlg.showModal();
  };
  window.submitMasterDialog = async function (event) {
    event.preventDefault();
    try {
      await apiFetch(`/accounting/companies/${state.company.id}/ledgers`, {
        method: "POST", body: JSON.stringify({ name: document.getElementById("mName").value.trim(), parent_group: document.getElementById("mGroup").value, gstin: document.getElementById("mGstin").value.trim().toUpperCase(), msme_category: document.getElementById("mMsme").value, opening_balance: Number(document.getElementById("mOpening").value || 0), opening_dr_cr: document.getElementById("mDrCr").value }),
      });
      document.getElementById("masterDialog").close();
      await window.syncWithBackend();
    } catch (err) { alert(String(err.message || err)); }
  };

  // Consolidated Navigation & Sub-tabs
  window.switchView = function (view) {
    currentView = view;
    document.querySelectorAll(".view-section").forEach((el) => el.classList.add("hidden"));
    const target = document.getElementById(`view-${view}`);
    if (target) target.classList.remove("hidden");
    document.querySelectorAll(".nav-link").forEach((btn) => btn.classList.toggle("active", btn.getAttribute("data-view") === view));
    document.getElementById("pageHeaderTitle").textContent = VIEW_TITLES[view] || "Dashboard";
    document.getElementById("appSidebar")?.classList.remove("mobile-open");
    if (view === "reports") window.renderReports("tb");
    if (view === "parties") window.loadPartyStatementUI();
    if (view === "settings-billing") { renderBillingView(); loadCompanyOrdersTable(); }
  };

  function switchGroupTab(prefix, selector, tab) {
    document.querySelectorAll(`.${prefix}-pane`).forEach((el) => el.classList.add("hidden"));
    document.getElementById(`${prefix}-${tab}`)?.classList.remove("hidden");
    document.querySelectorAll(`[${selector}]`).forEach((b) => b.classList.toggle("active", b.getAttribute(selector) === tab));
  }
  window.switchComplianceTab = function (tab) { switchGroupTab("ctab", "data-ctab", tab); if (tab === "audit") window.verifyMerkleChainUI(); };
  window.switchBackupTab = function (tab) { switchGroupTab("btab", "data-btab", tab); };
  window.switchSettingsTab = function (tab) { switchGroupTab("stab", "data-stab", tab); if (tab === "billing") { renderBillingView(); loadCompanyOrdersTable(); } };
  window.openPlansTab = function () { window.switchView("settings-billing"); window.switchSettingsTab("billing"); };

  const GO_TO_COMMANDS = [
    { label: "Dashboard — Overview & Day Book", action: () => window.switchView("dashboard") },
    { label: "V / F8 — Invoices & GST Billing", action: () => { window.switchView("voucher"); setVoucherType("SALES"); } },
    { label: "K — Items & Stock Masters", action: () => window.switchView("stock") },
    { label: "P — Parties & Khata Statements", action: () => window.switchView("parties") },
    { label: "G — GSTR-2B / e-Invoice / MSME 43B(h)", action: () => { window.switchView("compliance"); window.switchComplianceTab("gstr2b"); } },
    { label: "B — Encrypted Gmail & Google Drive Backups", action: () => { window.switchView("backup-import"); window.switchBackupTab("vault"); } },
    { label: "I — Import Tally, Vyapar, Zoho, Excel", action: () => { window.switchView("backup-import"); window.switchBackupTab("import"); } },
    { label: "U — Plans, UPI Payment & Annual License", action: () => window.openPlansTab() },
    { label: "S — Company Profile & Merchant UPI QR", action: () => { window.switchView("settings-billing"); window.switchSettingsTab("company"); } },
    { label: "F3 — Switch or Add GSTIN Branch", action: () => window.openBranchModal() },
    { label: "R — Trial Balance, P&L & PDC Reports", action: () => window.switchView("reports") },
    { label: "W — WhatsApp Payment Reminders", action: () => window.switchView("whatsapp") },
    { label: "Alt+C — New Ledger Account", action: () => window.openMasterModal() },
    { label: "CA Super-Console", action: () => { window.location.href = "algorise-accounting/ca-console.html"; } },
  ];

  window.openGoToPalette = function () {
    const dlg = document.getElementById("goToDialog"); if (!dlg.open) dlg.showModal();
    const inp = document.getElementById("goToSearchInput"); inp.value = ""; window.filterGoToCommands();
  };
  window.filterGoToCommands = function () {
    const q = (document.getElementById("goToSearchInput").value || "").toLowerCase();
    const matches = GO_TO_COMMANDS.filter((c) => c.label.toLowerCase().includes(q));
    const list = document.getElementById("goToResultsList");
    list.innerHTML = matches.map((c, idx) => `<button type="button" data-idx="${idx}" class="goto-item btn btn-ghost" style="width:100%;justify-content:space-between;"><span>${escapeHtml(c.label)}</span><span style="color:var(--text-muted);">↵</span></button>`).join("");
    list.querySelectorAll(".goto-item").forEach((el, i) => el.addEventListener("click", () => { document.getElementById("goToDialog").close(); matches[i].action(); }));
  };

  window.cycleTheme = function () {
    themeIdx = (themeIdx + 1) % THEMES.length;
    document.body.classList.remove("theme-light", "theme-dark", "theme-tally");
    document.body.classList.add(THEMES[themeIdx].cls);
    document.getElementById("themeToggleLabel").textContent = THEMES[themeIdx].label;
  };
  window.lockVaultPrivacyScreen = function () {
    document.getElementById("unlockPinInput").value = "";
    const dlg = document.getElementById("privacyLockDialog"); if (!dlg.open) dlg.showModal();
  };
  window.unlockVaultPrivacyScreen = function (e) { e.preventDefault(); document.getElementById("privacyLockDialog").close(); };

  window.addEventListener("keydown", (e) => {
    if (document.getElementById("privacyLockDialog")?.open) return;
    if (e.altKey && e.key.toLowerCase() === "c") { e.preventDefault(); window.openMasterModal(); return; }
    if (e.altKey && e.key.toLowerCase() === "g") { e.preventDefault(); window.openGoToPalette(); return; }
    if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "t") { e.preventDefault(); window.cycleTheme(); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "l") { e.preventDefault(); window.lockVaultPrivacyScreen(); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "a" && currentView === "voucher") { e.preventDefault(); document.getElementById("voucherForm").requestSubmit(); return; }
    if (e.key === "F3") { e.preventDefault(); window.openBranchModal(); return; }
    if (e.key === "F4") { e.preventDefault(); window.switchView("voucher"); setVoucherType("CONTRA"); return; }
    if (e.key === "F5") { e.preventDefault(); window.switchView("voucher"); setVoucherType("PAYMENT"); return; }
    if (e.key === "F6") { e.preventDefault(); window.switchView("voucher"); setVoucherType("RECEIPT"); return; }
    if (e.key === "F7") { e.preventDefault(); window.switchView("voucher"); setVoucherType("JOURNAL"); return; }
    if (e.key === "F8") { e.preventDefault(); window.switchView("voucher"); setVoucherType("SALES"); return; }
    if (e.key === "F9") { e.preventDefault(); window.switchView("voucher"); setVoucherType("PURCHASE"); return; }

    const active = document.activeElement;
    if (e.key === "Enter" && active?.classList?.contains("enter-chain")) {
      e.preventDefault();
      if (active.dataset.enterAccept === "true") document.getElementById("voucherForm").requestSubmit();
      else if (active.dataset.enterNext) document.getElementById(active.dataset.enterNext)?.focus();
      return;
    }
    const tag = active ? active.tagName.toLowerCase() : "";
    if (!e.ctrlKey && !e.altKey && !e.metaKey && !["input", "textarea", "select"].includes(tag)) {
      const k = e.key.toLowerCase();
      if (k === "v") { e.preventDefault(); window.switchView("voucher"); }
      else if (k === "k") { e.preventDefault(); window.switchView("stock"); }
      else if (k === "p") { e.preventDefault(); window.switchView("parties"); }
      else if (k === "g") { e.preventDefault(); window.switchView("compliance"); }
      else if (k === "e") { e.preventDefault(); window.switchView("compliance"); window.switchComplianceTab("einvoice"); }
      else if (k === "i") { e.preventDefault(); window.switchView("backup-import"); window.switchBackupTab("import"); }
      else if (k === "b") { e.preventDefault(); window.switchView("backup-import"); window.switchBackupTab("vault"); }
      else if (k === "s") { e.preventDefault(); window.switchView("settings-billing"); window.switchSettingsTab("company"); }
      else if (k === "u") { e.preventDefault(); window.openPlansTab(); }
      else if (k === "r") { e.preventDefault(); window.switchView("reports"); }
      else if (k === "w") { e.preventDefault(); window.switchView("whatsapp"); }
    }
  });

  window.__books = {
    updateLine(idx, field, val) { if (voucherLineDrafts[idx]) { voucherLineDrafts[idx][field] = val; updateVoucherTotals(); } },
    updateLineAmount(idx, val) { if (voucherLineDrafts[idx]) { voucherLineDrafts[idx].amountPaise = toPaise(val); updateVoucherTotals(); } },
    removeLine(idx) { if (voucherLineDrafts.length > 2) { voucherLineDrafts.splice(idx, 1); renderVoucherLines(); } },
    pickStockItem(idx, itemName) {
      const row = itemInvoiceDrafts[idx]; if (!row) return; row.item_name = itemName;
      const found = (state.stockItems || []).find((s) => s.name === itemName);
      if (found) { row.hsn_code = found.hsn_code || "5407"; row.unit = found.base_unit || "Nos"; row.gst_rate = Number(found.gst_rate || 5); row.rate = currentVoucherType === "PURCHASE" ? Number(found.purchase_rate || 0) : Number(found.selling_rate || 0); }
      renderItemInvoiceRows();
    },
    upItem(idx, field, val) { if (itemInvoiceDrafts[idx]) { itemInvoiceDrafts[idx][field] = val; updateItemInvoiceTotals(); } },
    rmItem(idx) { if (itemInvoiceDrafts.length > 1) { itemInvoiceDrafts.splice(idx, 1); renderItemInvoiceRows(); } },
  };
  window.setVoucherType = setVoucherType;

  // Dialog ergonomics: returnValue hygiene, data-close-dialog wiring & light-dismiss polyfill
  function setupDialogs() {
    document.querySelectorAll("[data-close-dialog]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const dlg = document.getElementById(btn.getAttribute("data-close-dialog")) || btn.closest("dialog");
        if (dlg && dlg.open) dlg.close("cancel");
      });
    });

    document.querySelectorAll("dialog.erp-dialog").forEach((dlg) => {
      dlg.addEventListener("close", () => { dlg.returnValue = ""; });
    });

    if (!("closedBy" in HTMLDialogElement.prototype)) {
      const outside = (e, dlg) => {
        const r = dlg.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      for (const dlg of document.querySelectorAll('dialog[closedby="any"]')) {
        let pressedOutside = false;
        dlg.addEventListener("pointerdown", (e) => { pressedOutside = outside(e, dlg); });
        dlg.addEventListener("pointerup", (e) => { if (pressedOutside && outside(e, dlg) && dlg.open) dlg.close("backdrop"); });
      }
    }
  }

  document.addEventListener("DOMContentLoaded", async () => {
    setupDialogs();
    document.getElementById("vchDate").value = isoToday();
    document.getElementById("ivDate").value = isoToday();
    setVoucherType("SALES");
    window.runDemoGstr2bReconciliation();
    window.recalcQuickGst();

    if (session && session.activeCompanyId) await window.syncWithBackend();
    else { renderAll(); window.openAuthModal(); }
  });
})();
