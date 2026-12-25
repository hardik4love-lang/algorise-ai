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
    "Branch / Divisions": "LIABILITY",
    "Capital Account": "LIABILITY",
    "Reserves & Surplus": "LIABILITY",
    "Loans (Liability)": "LIABILITY",
    "Bank OD A/c": "LIABILITY",
    "Secured Loans": "LIABILITY",
    "Unsecured Loans": "LIABILITY",
    "Current Liabilities": "LIABILITY",
    "Sundry Creditors": "LIABILITY",
    "Duties & Taxes": "LIABILITY",
    "Provisions": "LIABILITY",
    "Suspense A/c": "LIABILITY",
    "Fixed Assets": "ASSET",
    "Investments": "ASSET",
    "Misc. Expenses (ASSET)": "ASSET",
    "Current Assets": "ASSET",
    "Sundry Debtors": "ASSET",
    "Bank Accounts": "ASSET",
    "Cash-in-Hand": "ASSET",
    "Deposits (Asset)": "ASSET",
    "Loans & Advances (Asset)": "ASSET",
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
    stock: "Items, Godowns & Manufacturing",
    parties: "Parties, Khata & Cost Centres",
    banking: "Banking, BRS & Cheques",
    compliance: "GST, TDS & Statutory Compliance",
    reports: "Financial Reports & Ratios",
    payroll: "Payroll (EPF, ESI & PT)",
    whatsapp: "WhatsApp Reminders",
    "backup-import": "Import & Backups",
    "settings-billing": "Settings, Controls & RBAC",
  };

  const BEGINNER_HINTS = {
    SALES: "Sales (F8): Pick Stock Items for automatic HSN & Tax Invoice PDF with UPI QR, or switch to Accounting mode for manual Dr/Cr.",
    PURCHASE: "Purchase (F9): Enter supplier bills to track Input Tax Credit (ITC) & Sec 43B(h) MSME payment due dates.",
    CREDIT_NOTE: "Credit Note (Sales Return): Select Customer & returned Stock Items to restore inventory and reverse output GST.",
    DEBIT_NOTE: "Debit Note (Purchase Return): Select Supplier & returned Stock Items to reduce payables and input GST.",
    PAYMENT: "Payment (F5): Supplier or Expense on Debit (Dr); Cash or Bank on Credit (Cr).",
    RECEIPT: "Receipt (F6): Cash or Bank on Debit (Dr); Customer paying you on Credit (Cr).",
    CONTRA: "Contra (F4): Cash <-> Bank transfers only (deposits & withdrawals).",
    JOURNAL: "Journal (F7): Non-cash adjustments, depreciation, brokerage, or year-end provisions.",
  };

  const DEFAULT_PLANS = {
    MONTHLY: { name: "Single Business · Monthly", annual_fee_inr: "500.00", billing_cycle: "month", badge: "₹500/mo · vs Tally ₹750", features: ["1 GSTIN · Unlimited Invoices & POS", "0-Loss Cloud Mirror + Desktop Vault", "Own Gmail & Drive Encrypted Backup", "Cancel anytime · No lock-in"] },
    STARTER: { name: "Single Business · Annual", annual_fee_inr: "5000.00", billing_cycle: "year", badge: "Save ₹1,000 · vs Tally ₹8,100", features: ["1 GSTIN · Unlimited Invoices & POS", "Fuzzy GSTR-2B Match & 43B(h) Radar", "WhatsApp Reminders + Gmail Vault", "Save 17% vs Monthly plan"] },
    GROWTH: { name: "Single Business · Lifetime", annual_fee_inr: "15000.00", billing_cycle: "lifetime", badge: "Most Popular · vs Tally ₹22,500", features: ["1 GSTIN · Pay Once, Own Forever", "Tally XML, Vyapar & Zoho Import", "Stock/HSN, Barcode POS & A4/80mm", "0-Loss Cloud Mirror + Drive Vault"] },
    ENTERPRISE: { name: "Multi-GST & CA Enterprise", annual_fee_inr: "30000.00", billing_cycle: "lifetime", badge: "Up to 25 GSTINs · Lifetime", features: ["Up to 25 GSTINs · Multi-Branch/User", "AlgoBridge Tally Port 9000 Sync", "CA Super-Console & Batch Rule 11(g)", "25% Lifetime Partner Rev-Share"] },
  };

  const THEME_STORAGE_KEY = "booksos_theme_v1";
  const THEMES = [
    { cls: "theme-light", label: "Light" },
    { cls: "theme-dark", label: "Dark" },
    { cls: "theme-tally", label: "Tally Blue" },
    { cls: "theme-tally-green", label: "Tally Green" },
  ];
  let themeIdx = 0;

  function applyThemeByIdx(idx, persist = false) {
    themeIdx = ((idx % THEMES.length) + THEMES.length) % THEMES.length;
    document.body.classList.remove("theme-light", "theme-dark", "theme-tally", "theme-tally-green");
    document.body.classList.add(THEMES[themeIdx].cls);
    const lbl = document.getElementById("themeToggleLabel");
    if (lbl) lbl.textContent = THEMES[themeIdx].label;
    if (persist) {
      try { localStorage.setItem(THEME_STORAGE_KEY, THEMES[themeIdx].cls); } catch (_e) {}
    }
  }

  function debounce(fn, waitMs = 130) {
    let timer = null;
    return function (...args) {
      clearTimeout(timer);
      timer = setTimeout(() => fn.apply(this, args), waitMs);
    };
  }

  const _dirtyViews = new Set();
  let _lastSelectLedgerEpoch = -1;
  let _tbMemo = { key: "", value: null };
  let _settleMemo = { key: "", value: null };
  let _msmeMemo = { key: "", value: null };
  let _hideChecklistCached = null;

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
    if (window.__tallyStaffToken && !headers["X-Books-Staff-Token"]) headers["X-Books-Staff-Token"] = window.__tallyStaffToken;
    if (options.body && !(options.body instanceof FormData) && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
    let resp;
    try {
      resp = await fetch(`${base}${path}`, { ...options, headers });
    } catch (netErr) {
      if (window.BooksOffline && window.BooksOffline.isOfflineQueueable(path, options)) {
        const queued = await window.BooksOffline.handleOfflineMutation(state.company && state.company.id, path, options);
        if (queued) return queued;
      }
      throw new Error("Offline / server unreachable. Connect to sync or sign in once online first.");
    }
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

  // Non-blocking Top-Layer Toast Manager + Accessible Action Prompt Modal (modern-web-guidance)
  const toastTimers = new WeakMap();
  const prevFocusedMap = new WeakMap();

  function announceToastText(text) {
    if (typeof document.ariaNotify === "function") {
      try { document.ariaNotify(text); return; } catch (_e) {}
    }
    const sr = document.getElementById("toastSrLive");
    if (sr) { sr.textContent = ""; setTimeout(() => { sr.textContent = text; }, 20); }
  }

  function syncToastStackVisibility() {
    const stack = document.getElementById("toastStack");
    if (!stack) return;
    const hasToasts = stack.children.length > 0;
    try {
      if (hasToasts && typeof stack.showPopover === "function" && !stack.matches(":popover-open")) stack.showPopover();
      else if (!hasToasts && typeof stack.hidePopover === "function" && stack.matches(":popover-open")) stack.hidePopover();
    } catch (_e) {
      stack.classList.toggle(":popover-open", hasToasts);
    }
  }

  function removeToast(toastEl) {
    if (!toastEl || !toastEl.parentNode) return;
    const timer = toastTimers.get(toastEl);
    if (timer) clearTimeout(timer);
    const wasFocused = toastEl.contains(document.activeElement);
    const prevEl = prevFocusedMap.get(toastEl);
    const stack = toastEl.parentNode;
    toastEl.remove();
    syncToastStackVisibility();
    if (wasFocused && stack) {
      const nextBtn = stack.querySelector(".toast-close");
      if (nextBtn) nextBtn.focus();
      else if (prevEl && typeof prevEl.focus === "function" && document.contains(prevEl)) prevEl.focus();
    }
  }

  const deferredToasts = [];

  function pushToast(text, tone = "info", opts = {}) {
    if (document.querySelector("dialog[open]:not(#detailDrawerDialog)")) {
      deferredToasts.push({ text, tone, opts });
      announceToastText(text);
      return null;
    }
    const stack = document.getElementById("toastStack");
    if (!stack) return null;
    const toast = document.createElement("div");
    toast.className = `erp-toast toast-${tone}`;
    toast.setAttribute("role", "status");
    prevFocusedMap.set(toast, document.activeElement);

    const body = document.createElement("div");
    body.style.flex = "1";
    body.style.minWidth = "0";
    const titleEl = document.createElement("div");
    titleEl.style.fontWeight = "600";
    titleEl.textContent = text;
    body.appendChild(titleEl);
    if (opts.actionLabel && typeof opts.onAction === "function") {
      const actBtn = document.createElement("button");
      actBtn.type = "button";
      actBtn.className = "btn btn-xs";
      actBtn.style.marginTop = "6px";
      actBtn.textContent = opts.actionLabel;
      actBtn.addEventListener("click", () => { removeToast(toast); opts.onAction(); });
      body.appendChild(actBtn);
    }
    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "toast-close";
    closeBtn.setAttribute("aria-label", "Dismiss notification");
    closeBtn.textContent = "✕";
    closeBtn.addEventListener("click", () => removeToast(toast));

    toast.appendChild(body);
    toast.appendChild(closeBtn);
    stack.appendChild(toast);
    syncToastStackVisibility();
    announceToastText(opts.actionLabel ? `${text}. Actions available.` : text);

    const ms = tone === "danger" ? 0 : (opts.durationMs ?? 4500);
    if (ms > 0) {
      const armTimer = () => {
        const t = setTimeout(() => removeToast(toast), ms);
        toastTimers.set(toast, t);
      };
      armTimer();
      toast.addEventListener("mouseenter", () => { clearTimeout(toastTimers.get(toast)); });
      toast.addEventListener("focusin", () => { clearTimeout(toastTimers.get(toast)); });
      toast.addEventListener("mouseleave", armTimer);
      toast.addEventListener("focusout", armTimer);
    }
    return toast;
  }

  window.BooksToast = {
    show: pushToast,
    success: (m, o) => pushToast(m, "success", o),
    warn: (m, o) => pushToast(m, "warning", o),
    error: (m, o) => pushToast(m, "danger", o),
  };

  window.BooksUI = {
    positionPopoverAnchor(pop, btn) {
      if (!pop || !btn || typeof btn.getBoundingClientRect !== "function") return;
      const r = btn.getBoundingClientRect();
      const vw = window.innerWidth || document.documentElement.clientWidth || 1024;
      const popW = Math.min(360, vw - 16);
      const rightOffset = Math.max(8, Math.round(vw - r.right));
      pop.style.top = `${Math.round(r.bottom + 8)}px`;
      pop.style.right = `${Math.min(rightOffset, Math.max(8, vw - popW - 8))}px`;
      pop.style.left = "auto";
    },
    togglePopoverById(id, btn) {
      const pop = document.getElementById(id);
      if (!pop) return;
      const otherId = id === "notificationsPopover" ? "workspaceUtilityPopover" : "notificationsPopover";
      const otherPop = document.getElementById(otherId);
      if (otherPop) {
        try { if (typeof otherPop.hidePopover === "function" && otherPop.matches(":popover-open")) otherPop.hidePopover(); } catch (_e) {}
        otherPop.classList.remove(":popover-open");
      }
      this.positionPopoverAnchor(pop, btn);
      if (!Object.hasOwn(HTMLElement.prototype, "popover")) {
        const openNow = pop.classList.toggle(":popover-open");
        if (btn) btn.setAttribute("aria-expanded", String(openNow));
      } else if (btn) {
        setTimeout(() => {
          if (pop.matches(":popover-open")) this.positionPopoverAnchor(pop, btn);
          btn.setAttribute("aria-expanded", String(pop.matches(":popover-open")));
        }, 0);
      }
    },
    toggleUtilityPopover(btn) {
      this.togglePopoverById("workspaceUtilityPopover", btn);
    },
    closeUtilityPopover() {
      const pop = document.getElementById("workspaceUtilityPopover");
      const btn = document.getElementById("workspaceUtilityBtn");
      if (!pop) return;
      try { if (typeof pop.hidePopover === "function" && pop.matches(":popover-open")) pop.hidePopover(); } catch (_e) {}
      pop.classList.remove(":popover-open");
      if (btn) btn.setAttribute("aria-expanded", "false");
    },
    closeNotifPopover() {
      const pop = document.getElementById("notificationsPopover");
      const btn = document.getElementById("notifBellBtn");
      if (!pop) return;
      try { if (typeof pop.hidePopover === "function" && pop.matches(":popover-open")) pop.hidePopover(); } catch (_e) {}
      pop.classList.remove(":popover-open");
      if (btn) btn.setAttribute("aria-expanded", "false");
    },
    fillNaturalPrompt(txt) {
      const inp = document.getElementById("naturalEntryInput");
      if (!inp) return;
      inp.value = txt;
      inp.focus();
    },
    openActionModal({ title, subtitle = "", fields = [], submitLabel = "Confirm", danger = false, onSubmit }) {
      const dlg = document.getElementById("actionPromptDialog");
      const heading = document.getElementById("actionPromptHeading");
      const subEl = document.getElementById("actionPromptSubtitle");
      const fieldsWrap = document.getElementById("actionPromptFields");
      const fb = document.getElementById("actionPromptFeedback");
      const form = document.getElementById("actionPromptForm");
      const subBtn = document.getElementById("actionPromptSubmitBtn");
      if (!dlg || !form || !fieldsWrap) return;

      heading.textContent = title || "Confirm Action";
      subEl.textContent = subtitle;
      subEl.classList.toggle("hidden", !subtitle);
      fb.classList.add("hidden");
      subBtn.textContent = submitLabel;
      subBtn.className = "btn btn-primary";
      subBtn.style.background = danger ? "var(--danger)" : "";
      subBtn.style.borderColor = danger ? "var(--danger)" : "";

      fieldsWrap.innerHTML = fields.map((f, idx) => {
        const id = `apField_${f.name}`;
        const req = f.required ? "required" : "";
        const auto = idx === 0 ? "autofocus" : "";
        if (f.type === "select") {
          const optsHtml = (f.options || []).map((opt) => {
            const val = typeof opt === "object" ? opt.value : opt;
            const lbl = typeof opt === "object" ? opt.label : opt;
            const sel = String(val) === String(f.value ?? "") ? "selected" : "";
            return `<option value="${escapeHtml(val)}" ${sel}>${escapeHtml(lbl)}</option>`;
          }).join("");
          return `<div><label for="${id}" class="field-label">${escapeHtml(f.label)}</label><select id="${id}" name="${escapeHtml(f.name)}" ${req}>${optsHtml}</select></div>`;
        }
        return `<div><label for="${id}" class="field-label">${escapeHtml(f.label)}</label><input type="${escapeHtml(f.type || "text")}" id="${id}" name="${escapeHtml(f.name)}" value="${escapeHtml(f.value ?? "")}" ${f.step ? `step="${escapeHtml(f.step)}"` : ""} placeholder="${escapeHtml(f.placeholder || "")}" class="${["number", "date", "password"].includes(f.type) ? "num" : ""}" ${req} ${auto} /></div>`;
      }).join("");

      form.onsubmit = async (ev) => {
        ev.preventDefault();
        fb.classList.add("hidden");
        const vals = {};
        for (const f of fields) {
          const el = document.getElementById(`apField_${f.name}`);
          vals[f.name] = el ? (f.type === "number" ? Number(el.value || 0) : el.value) : "";
        }
        subBtn.disabled = true;
        try {
          await onSubmit(vals);
          if (dlg.open) dlg.close("ok");
        } catch (err) {
          fb.textContent = String(err.message || err);
          fb.classList.remove("hidden");
        } finally {
          subBtn.disabled = false;
        }
      };
      if (!dlg.open) dlg.showModal();
    },
  };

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

  let _stateEpochCounter = 0;

  function normalizeBootstrap(b) {
    const comp = b.company || {};
    const lic = b.license || {};
    if (b.plans) plansCatalog = b.plans;
    _stateEpochCounter += 1;
    const ledgers = (b.ledgers || []).map((l) => ({
      name: l.name, parentGroup: l.parent_group, nature: l.nature || GROUP_NATURE[l.parent_group] || "ASSET",
      gstin: l.gstin || "", msmeCategory: l.msme_category || "NONE", udyamNo: l.udyam_no || "",
      phone: l.phone || "",
      openingPaise: toPaise(l.opening_balance), openingDrCr: l.opening_dr_cr || "DR",
    }));
    const ledgerMap = new Map();
    for (const l of ledgers) ledgerMap.set(l.name, l);
    return {
      _dataEpoch: _stateEpochCounter,
      _ledgerEpoch: _stateEpochCounter,
      _ledgerMap: ledgerMap,
      company: {
        id: comp.company_id || "demo_booksos_01",
        name: lic.business_name || comp.name || "Business Workspace",
        stateCode: comp.state_code || "24",
        gstin: lic.gstin ?? comp.gstin ?? "",
        upiVpa: lic.upi_vpa || "",
        bankDetails: lic.bank_details || {},
      },
      license: lic,
      ledgers,
      stockItems: b.stock_items || [],
      vouchers: (b.vouchers || []).map((v) => ({
        id: v.voucher_id, voucherType: v.voucher_type, voucherNo: v.voucher_no, date: v.voucher_date,
        narration: v.narration || "", status: v.status || "POSTED", isPdc: Boolean(v.is_pdc),
        pdcDate: v.pdc_date || "", isOptional: Boolean(v.is_optional), isMemorandum: Boolean(v.is_memorandum),
        isReversing: Boolean(v.is_reversing), hasWrittenAgreement: Boolean(v.has_written_agreement), agreedCreditDays: Number(v.agreed_credit_days || 15),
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
      if (window.BooksOffline) {
        await window.BooksOffline.mergeQueuedVouchersIntoState(session.activeCompanyId, state);
        window.BooksOffline.saveSnapshot(session.activeCompanyId, { boot, auditBlocks: state.auditBlocks });
        window.BooksOffline.refreshStatusUi();
      }
      badge.textContent = session.mode === "tenant" ? "Synced" : "Sample Mode";
      document.getElementById("headerSyncDot")?.classList.remove("is-offline");
      renderAll();
      refreshStorageProtectionUI();
      if (currentView === "compliance" || currentView === "backup-import") syncAuditTrailFromBackend();
      window.autoPushCloudMirrorIfEnabled?.();
    } catch (err) {
      if (window.BooksOffline) {
        const snap = await window.BooksOffline.loadSnapshot(session.activeCompanyId);
        if (snap && snap.boot) {
          state = normalizeBootstrap(snap.boot);
          state.auditBlocks = snap.auditBlocks || [];
        }
        await window.BooksOffline.mergeQueuedVouchersIntoState(session.activeCompanyId, state);
        window.BooksOffline.refreshStatusUi();
      }
      badge.textContent = "Offline (Cached)";
      document.getElementById("headerSyncDot")?.classList.add("is-offline");
      renderAll();
    }
  };

  let lockMaskActive = false;

  async function hashPinLocal(cid, pin) {
    try {
      if (!window.crypto?.subtle) return "";
      const data = new TextEncoder().encode(`booksos-pin-v1:${cid}:${pin}`);
      const digest = await window.crypto.subtle.digest("SHA-256", data);
      return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
    } catch (_e) { return ""; }
  }

  function setAppLocked(locked) {
    document.body.classList.toggle("app-locked", Boolean(locked));
    const authDlg = document.getElementById("authDialog");
    if (authDlg) authDlg.setAttribute("closedby", locked ? "none" : "any");
  }

  function renderLockCompanySelect() {
    const wrap = document.getElementById("lockCompanyPickerWrap");
    const sel = document.getElementById("lockCompanySelect");
    const maskBtn = document.getElementById("lockMaskToggleBtn");
    if (!sel || !wrap) return;
    if (!session || session.mode !== "tenant" || !(session.companies || []).length) {
      wrap.classList.add("hidden");
      return;
    }
    wrap.classList.remove("hidden");
    const list = session.companies || [];
    sel.innerHTML = list.map((c, idx) => {
      const label = lockMaskActive
        ? `****** (${escapeHtml(c.company_id || `Vault #${idx + 1}`)})`
        : `${escapeHtml(c.business_name || c.company_id)}${c.gstin ? ` · ${escapeHtml(c.gstin)}` : ""}`;
      return `<option value="${escapeHtml(c.company_id)}">${label}</option>`;
    }).join("");
    if (session.activeCompanyId && list.some((c) => c.company_id === session.activeCompanyId)) {
      sel.value = session.activeCompanyId;
    }
    if (maskBtn) maskBtn.textContent = lockMaskActive ? "Show Name" : "Mask Name (******)";
  }

  window.toggleLockVaultMask = function () {
    lockMaskActive = !lockMaskActive;
    renderLockCompanySelect();
  };

  window.switchAccountFromLock = function () {
    const lockDlg = document.getElementById("privacyLockDialog");
    if (lockDlg && lockDlg.open) lockDlg.close();
    window.toggleAuthTab("login");
    window.openAuthModal();
  };

  window.enterSandboxFromLock = async function () {
    const lockDlg = document.getElementById("privacyLockDialog");
    if (lockDlg && lockDlg.open) lockDlg.close();
    await window.enterSandboxMode();
  };

  async function finishAuthenticatedBoot(preferredMode) {
    setAppLocked(false);
    const authDlg = document.getElementById("authDialog");
    if (authDlg && authDlg.open) authDlg.close();
    const lockDlg = document.getElementById("privacyLockDialog");
    if (lockDlg && lockDlg.open) lockDlg.close();
    if (preferredMode && typeof window.setDashboardMode === "function") {
      window.setDashboardMode(preferredMode);
    }
    await window.syncWithBackend();
  }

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
      const pin = document.getElementById("regPin").value.trim();
      const res = await apiFetch("/accounting/workspace/register", {
        method: "POST",
        body: JSON.stringify({
          business_name: document.getElementById("regBizName").value.trim(),
          owner_name: document.getElementById("regOwnerName").value.trim(),
          email: document.getElementById("regEmail").value.trim(),
          phone: document.getElementById("regPhone").value.trim(),
          gstin: document.getElementById("regGstin").value.trim().toUpperCase(),
          pin,
          ca_partner_id: document.getElementById("regCaCode").value.trim(),
        }),
      });
      const cid = res.active_company.company_id;
      const pinHash = await hashPinLocal(cid, pin);
      session = {
        mode: "tenant",
        apiKey: res.api_key,
        activeCompanyId: cid,
        companies: res.companies || [res.active_company],
        localPinHashes: pinHash ? { [cid]: pinHash } : {},
      };
      saveSession();
      await finishAuthenticatedBoot("gateway");
    } catch (err) { showElMsg("authFeedback", String(err.message || err), true); }
  };
  window.submitLoginWorkspace = async function (event) {
    event.preventDefault();
    try {
      const pin = document.getElementById("loginPin").value.trim();
      const res = await apiFetch("/accounting/workspace/login", {
        method: "POST",
        body: JSON.stringify({ email: document.getElementById("loginEmail").value.trim(), pin }),
      });
      const companies = res.companies || [res.active_company];
      const localPinHashes = {};
      for (const c of companies) {
        const h = await hashPinLocal(c.company_id, pin);
        if (h) localPinHashes[c.company_id] = h;
      }
      session = {
        mode: "tenant",
        apiKey: res.api_key,
        activeCompanyId: res.active_company.company_id,
        companies,
        localPinHashes,
      };
      saveSession();
      await finishAuthenticatedBoot("gateway");
    } catch (err) { showElMsg("authFeedback", String(err.message || err), true); }
  };
  window.enterSandboxMode = async function () {
    session = { mode: "sandbox", apiKey: "", activeCompanyId: "demo_booksos_01", companies: [{ company_id: "demo_booksos_01", business_name: "Apex Fabrics & Traders (Sample)", gstin: "24AABCA1234F1Z5", plan_tier: "SAMPLE" }] };
    try { localStorage.removeItem(SESSION_KEY); } catch (_e) {}
    state = buildSampleCompanyData();
    setAppLocked(false);
    document.getElementById("authDialog").close();
    const lockDlg = document.getElementById("privacyLockDialog");
    if (lockDlg && lockDlg.open) lockDlg.close();
    await window.syncWithBackend();
  };
  window.signOutWorkspace = function () {
    session = null; saveSession(); state = createEmptyState(); setAppLocked(true); renderAll(); window.toggleAuthTab("login"); window.openAuthModal();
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

  function getLedgerMap() {
    if (state._ledgerMap instanceof Map && state._ledgerMap.size === (state.ledgers || []).length) {
      return state._ledgerMap;
    }
    const m = new Map();
    for (const l of state.ledgers || []) m.set(l.name, l);
    state._ledgerMap = m;
    return m;
  }

  function memoKeyForState() {
    return `${state._dataEpoch || 0}|${(state.vouchers || []).length}|${(state.ledgers || []).length}|${isoToday()}`;
  }

  // Calculations & Rendering (memoized per data epoch)
  function computeTrialBalance() {
    const k = memoKeyForState();
    if (_tbMemo.key === k && _tbMemo.value) return _tbMemo.value;
    const map = {};
    for (const l of state.ledgers) {
      map[l.name] = { ledgerName: l.name, parentGroup: l.parentGroup, nature: l.nature || GROUP_NATURE[l.parentGroup] || "ASSET", dr: l.openingDrCr === "DR" ? l.openingPaise : 0, cr: l.openingDrCr === "CR" ? l.openingPaise : 0 };
    }
    for (const v of state.vouchers) {
      if ((v.status !== "POSTED" && v.status !== "QUEUED_OFFLINE") || v.isPdc || v.isOptional || v.isMemorandum || v.isReversing) continue;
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
    const res = { rows, totalDr, totalCr, isBalanced: totalDr === totalCr, variance: Math.abs(totalDr - totalCr) };
    _tbMemo = { key: k, value: res };
    return res;
  }

  function extractVoucherParty(v) {
    if (!v || !v.entries || !v.entries.length) return "-";
    if (v.partyName) return v.partyName;
    const ledMap = getLedgerMap();
    const partyRow = v.entries.find((e) => {
      const grp = ledMap.get(e.ledgerName)?.parentGroup;
      return grp === "Sundry Debtors" || grp === "Sundry Creditors";
    });
    if (partyRow) return partyRow.ledgerName;
    const nonTaxRow = v.entries.find((e) => !/\b(cgst|sgst|igst|sales gst|purchase gst|round off|output|input)\b/i.test(e.ledgerName || ""));
    if (nonTaxRow) return nonTaxRow.ledgerName;
    return v.entries[0].ledgerName || "-";
  }

  function computeVoucherSettlements() {
    const k = memoKeyForState();
    if (_settleMemo.key === k && _settleMemo.value) return _settleMemo.value;
    const settledByRef = {};
    for (const v of state.vouchers || []) {
      if ((v.status !== "POSTED" && v.status !== "QUEUED_OFFLINE") || v.isPdc || v.isOptional || v.isMemorandum || v.isReversing) continue;
      if (!["RECEIPT", "PAYMENT", "CREDIT_NOTE", "DEBIT_NOTE"].includes(v.voucherType)) continue;
      for (const e of v.entries || []) {
        const ref = String(e.billRef || "").trim();
        if (!ref) continue;
        const isPartyLeg =
          (["RECEIPT", "CREDIT_NOTE"].includes(v.voucherType) && e.drCr === "CR") ||
          (["PAYMENT", "DEBIT_NOTE"].includes(v.voucherType) && e.drCr === "DR");
        if (isPartyLeg) settledByRef[ref] = (settledByRef[ref] || 0) + Number(e.amountPaise || 0);
      }
    }
    _settleMemo = { key: k, value: settledByRef };
    return settledByRef;
  }

  function getVoucherBillPendingPaise(v, settledByRef) {
    const entries = v.entries || [];
    let totalPaise = 0;
    if (["SALES", "PURCHASE", "CREDIT_NOTE", "DEBIT_NOTE"].includes(v.voucherType)) {
      const expectedSide = (v.voucherType === "SALES" || v.voucherType === "DEBIT_NOTE") ? "DR" : "CR";
      const ledMap = getLedgerMap();
      const vNo = String(v.voucherNo || "").trim();
      const sideEntries = entries.filter((e) => e.drCr === expectedSide && !/^round off$/i.test(String(e.ledgerName || "").trim()));
      const partyEntries = sideEntries.filter((e) => {
        const grp = ledMap.get(e.ledgerName)?.parentGroup || "";
        return (vNo && String(e.billRef || "").trim() === vNo) ||
          grp === "Sundry Debtors" || grp === "Sundry Creditors" || grp === "Cash-in-Hand" || grp === "Bank Accounts";
      });
      const chosen = partyEntries.length ? partyEntries : sideEntries;
      totalPaise = chosen.reduce((a, e) => a + Number(e.amountPaise || 0), 0);
    } else {
      totalPaise = entries.filter((e) => e.drCr === "DR").reduce((a, e) => a + Number(e.amountPaise || 0), 0);
    }
    const settled = settledByRef[String(v.voucherNo || "").trim()] || 0;
    return { totalPaise, settledPaise: settled, pendingPaise: Math.max(0, totalPaise - settled) };
  }

  function computeMsme43bh(settledByRef) {
    const k = memoKeyForState();
    if (!settledByRef && _msmeMemo.key === k && _msmeMemo.value) return _msmeMemo.value;
    const sMap = settledByRef || computeVoucherSettlements();
    const today = new Date(isoToday()); const alerts = []; let exposedPaise = 0; let criticalPaise = 0;
    const ledgerMap = getLedgerMap();
    for (const v of state.vouchers) {
      if ((v.status !== "POSTED" && v.status !== "QUEUED_OFFLINE") || v.voucherType !== "PURCHASE") continue;
      for (const e of v.entries) {
        if (e.drCr !== "CR") continue;
        const led = ledgerMap.get(e.ledgerName);
        if (!led || !["MICRO", "SMALL"].includes(led.msmeCategory)) continue;
        const refKey = String(e.billRef || v.voucherNo || "").trim();
        const settled = sMap[refKey] || sMap[v.voucherNo] || 0;
        const pendingPaise = Math.max(0, Number(e.amountPaise || 0) - settled);
        if (pendingPaise <= 0) continue;
        const capDays = v.hasWrittenAgreement ? Math.min(Math.max(Number(v.agreedCreditDays || 45), 1), 45) : 15;
        const dueDt = new Date(v.date); dueDt.setDate(dueDt.getDate() + capDays);
        const daysLeft = Math.round((dueDt - today) / 86400000);
        let status = "SAFE";
        if (daysLeft < 0) { status = "DISALLOWED"; exposedPaise += pendingPaise; }
        else if (daysLeft <= 5) { status = "CRITICAL"; criticalPaise += pendingPaise; }
        else if (daysLeft <= 10) status = "DUE_SOON";
        alerts.push({ supplierName: led.name, billRef: refKey, billDate: v.date, dueDate: dueDt.toISOString().slice(0, 10), daysLeft, amountPaise: pendingPaise, status });
      }
    }
    alerts.sort((a, b) => a.daysLeft - b.daysLeft);
    const res = { alerts, exposedPaise, criticalPaise };
    _msmeMemo = { key: k, value: res };
    return res;
  }

  function renderDashboardCharts(tb, settledByRef) {
    const cfBox = document.getElementById("dashCashflowChart");
    const pulseBox = document.getElementById("dashPulseChart");
    if (!cfBox || !pulseBox) return;

    const monthNames = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const buckets = {};
    for (const v of state.vouchers || []) {
      if (v.status === "CANCELLED" || v.isPdc) continue;
      const ym = String(v.date || isoToday()).slice(0, 7);
      if (!/^\d{4}-\d{2}$/.test(ym)) continue;
      if (!buckets[ym]) buckets[ym] = { inc: 0, exp: 0 };
      const tot = (v.entries || []).filter((e) => e.drCr === "DR").reduce((a, e) => a + Number(e.amountPaise || 0), 0) / 100;
      if (v.voucherType === "SALES" || v.voucherType === "DEBIT_NOTE") buckets[ym].inc += tot;
      else if (v.voucherType === "PURCHASE" || v.voucherType === "PAYMENT") buckets[ym].exp += tot;
    }
    const keys = Object.keys(buckets).sort().slice(-6);
    if (!keys.length) {
      cfBox.innerHTML = '<div class="notice" style="margin:8px 0;">Post your first invoice or click Status ▾ → Load Sample Data to view live turnover trends.</div>';
    } else {
      const maxVal = Math.max(1000, ...keys.flatMap((k) => [buckets[k].inc, buckets[k].exp]));
      const W = 540; const H = 185; const padL = 56; const padR = 14; const padT = 14; const padB = 30;
      const plotW = W - padL - padR; const plotH = H - padT - padB;
      const groupW = plotW / keys.length;
      const barW = Math.min(24, Math.max(10, groupW * 0.28));
      const fmtShort = (n) => (n >= 100000 ? `₹${(n / 100000).toFixed(1)}L` : n >= 1000 ? `₹${Math.round(n / 1000)}k` : `₹${Math.round(n)}`);
      const gridLines = [0, 0.25, 0.5, 0.75, 1].map((p) => {
        const y = (padT + plotH * (1 - p)).toFixed(1);
        return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="var(--border)" stroke-dasharray="${p === 0 ? "none" : "3 3"}" /><text x="${padL - 8}" y="${Number(y) + 3}" text-anchor="end" font-size="10" fill="var(--text-muted)">${fmtShort(maxVal * p)}</text>`;
      }).join("");
      const bars = keys.map((ym, i) => {
        const d = buckets[ym];
        const cx = padL + i * groupW + groupW / 2;
        const incH = Math.max(2, (d.inc / maxVal) * plotH);
        const expH = Math.max(2, (d.exp / maxVal) * plotH);
        const incY = padT + plotH - incH;
        const expY = padT + plotH - expH;
        const mIdx = Math.max(0, Math.min(11, Number(ym.slice(5, 7)) - 1));
        const label = `${monthNames[mIdx]} '${ym.slice(2, 4)}`;
        return `<g>
          <rect x="${(cx - barW - 2).toFixed(1)}" y="${incY.toFixed(1)}" width="${barW.toFixed(1)}" height="${incH.toFixed(1)}" rx="3" fill="var(--brand)"><title>${label} Revenue: ₹${d.inc.toLocaleString("en-IN")}</title></rect>
          <rect x="${(cx + 2).toFixed(1)}" y="${expY.toFixed(1)}" width="${barW.toFixed(1)}" height="${expH.toFixed(1)}" rx="3" fill="var(--warning)"><title>${label} Expense: ₹${d.exp.toLocaleString("en-IN")}</title></rect>
          <text x="${cx.toFixed(1)}" y="${H - 10}" text-anchor="middle" font-size="10.5" fill="var(--text-secondary)" font-weight="600">${label}</text>
        </g>`;
      }).join("");
      cfBox.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Monthly revenue versus expenses chart">${gridLines}${bars}</svg>`;
    }

    let outGst = 0; let itcGst = 0;
    for (const r of tb.rows) {
      const ln = r.ledgerName.toLowerCase();
      if (/(cgst|sgst|igst).*output|output.*(cgst|sgst|igst)/.test(ln)) outGst += (r.closeCr - r.closeDr) / 100;
      else if (/(cgst|sgst|igst).*input|input.*(cgst|sgst|igst)/.test(ln)) itcGst += (r.closeDr - r.closeCr) / 100;
    }
    outGst = Math.max(0, outGst); itcGst = Math.max(0, itcGst);
    const netGst = Math.max(0, outGst - itcGst);
    const itcCoverPct = outGst > 0 ? Math.min(100, Math.round((itcGst / outGst) * 100)) : 0;

    const today = new Date(isoToday());
    const bkts = { b0: 0, b31: 0, b61: 0, b90: 0 };
    for (const v of state.vouchers || []) {
      if (v.status === "CANCELLED" || v.voucherType !== "SALES") continue;
      const { pendingPaise } = getVoucherBillPendingPaise(v, settledByRef);
      if (pendingPaise <= 0) continue;
      const ageDays = Math.max(0, Math.round((today - new Date(v.date)) / 86400000));
      const amt = pendingPaise / 100;
      if (ageDays <= 30) bkts.b0 += amt;
      else if (ageDays <= 60) bkts.b31 += amt;
      else if (ageDays <= 90) bkts.b61 += amt;
      else bkts.b90 += amt;
    }
    const totAr = bkts.b0 + bkts.b31 + bkts.b61 + bkts.b90;
    const pct = (v) => (totAr > 0 ? ((v / totAr) * 100).toFixed(1) : "0");
    pulseBox.innerHTML = `
      <div style="display:flex;flex-direction:column;gap:14px;">
        <div>
          <div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:5px;">
            <span style="font-weight:600;">GST Position (Output vs ITC)</span>
            <span class="num" style="font-weight:700;color:var(--brand);">Net Cash: ₹${netGst.toLocaleString("en-IN", { minimumFractionDigits: 2 })}</span>
          </div>
          <div class="ageing-bar-track" style="height:12px;">
            <div class="ageing-seg" style="width:${itcCoverPct}%;background:var(--success);" title="ITC Utilised"></div>
            <div class="ageing-seg" style="width:${outGst > 0 ? Math.max(0, 100 - itcCoverPct) : 0}%;background:var(--brand);" title="Cash GST Due"></div>
          </div>
          <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--text-muted);margin-top:4px;" class="num">
            <span>Output: ₹${outGst.toLocaleString("en-IN", { maximumFractionDigits: 0 })}</span>
            <span>ITC: ₹${itcGst.toLocaleString("en-IN", { maximumFractionDigits: 0 })} (${itcCoverPct}%)</span>
          </div>
        </div>
        <div>
          <div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:5px;">
            <span style="font-weight:600;">Receivables Bill Ageing</span>
            <span class="num" style="font-weight:700;">Pending: ₹${totAr.toLocaleString("en-IN", { maximumFractionDigits: 0 })}</span>
          </div>
          <div class="ageing-bar-track">
            <div class="ageing-seg" style="width:${pct(bkts.b0)}%;background:var(--success);" title="0-30d: ₹${Math.round(bkts.b0)}"></div>
            <div class="ageing-seg" style="width:${pct(bkts.b31)}%;background:var(--brand);" title="31-60d: ₹${Math.round(bkts.b31)}"></div>
            <div class="ageing-seg" style="width:${pct(bkts.b61)}%;background:var(--warning);" title="61-90d: ₹${Math.round(bkts.b61)}"></div>
            <div class="ageing-seg" style="width:${pct(bkts.b90)}%;background:var(--danger);" title=">90d: ₹${Math.round(bkts.b90)}"></div>
          </div>
          <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-top:8px;font-size:10.5px;" class="num">
            <div><span class="legend-swatch" style="background:var(--success);"></span>0–30d<br/><strong>₹${Math.round(bkts.b0).toLocaleString("en-IN")}</strong></div>
            <div><span class="legend-swatch" style="background:var(--brand);"></span>31–60d<br/><strong>₹${Math.round(bkts.b31).toLocaleString("en-IN")}</strong></div>
            <div><span class="legend-swatch" style="background:var(--warning);"></span>61–90d<br/><strong>₹${Math.round(bkts.b61).toLocaleString("en-IN")}</strong></div>
            <div><span class="legend-swatch" style="background:var(--danger);"></span>&gt;90d<br/><strong>₹${Math.round(bkts.b90).toLocaleString("en-IN")}</strong></div>
          </div>
        </div>
      </div>
    `;
  }

  window.renderDayBookOnly = function renderDayBookOnly(preSettlements) {
    const recentBody = document.getElementById("recentVouchersBody");
    if (!recentBody) return;
    const settlements = preSettlements || computeVoucherSettlements();
    const dbQ = (document.getElementById("daybookSearch")?.value || "").toLowerCase().trim();
    const dbType = document.getElementById("daybookTypeFilter")?.value || "ALL";
    const pWin = window.__tallyPeriod || {};
    const vList = (state.vouchers || []).filter((v) => {
      if (dbType !== "ALL" && v.voucherType !== dbType) return false;
      if (pWin.from && v.date < pWin.from) return false;
      if (pWin.to && v.date > pWin.to) return false;
      if (dbQ) {
        const hay = `${v.voucherNo} ${v.narration} ${v.voucherType} ${(v.entries || []).map((e) => e.ledgerName).join(" ")}`.toLowerCase();
        if (!hay.includes(dbQ)) return false;
      }
      return true;
    }).slice(0, 40);
    const today = new Date(isoToday());
    recentBody.innerHTML = vList.length
      ? vList.map((v) => {
          const { totalPaise, settledPaise, pendingPaise } = getVoucherBillPendingPaise(v, settlements);
          const party = extractVoucherParty(v);
          const isQueued = v.status === "QUEUED_OFFLINE";
          const isBillable = v.voucherType === "SALES" || v.voucherType === "PURCHASE";
          const ageDays = Math.max(0, Math.round((today - new Date(v.date)) / 86400000));
          let bCls = "badge-success"; let bText = "Posted";
          if (v.status === "CANCELLED") { bCls = "badge-danger"; bText = "Cancelled"; }
          else if (isQueued) { bCls = "badge-warning"; bText = "Queued"; }
          else if (v.isPdc) { bCls = "badge-warning"; bText = "PDC"; }
          else if (isBillable && totalPaise > 0) {
            if (pendingPaise <= 0) { bCls = "badge-success"; bText = "PAID"; }
            else if (settledPaise > 0) { bCls = "badge-warning"; bText = "PARTIAL"; }
            else if (ageDays > 30) { bCls = "badge-danger"; bText = `OVERDUE ${ageDays}d`; }
            else { bCls = "badge-info"; bText = "UNPAID"; }
          }
          const safeId = escapeHtml(v.id);
          const canSettle = isBillable && pendingPaise > 0 && v.status !== "CANCELLED";
          return `<tr class="clickable-row" onclick="openVoucherDrawer('${safeId}')">
            <td class="num">${escapeHtml(v.date)}</td>
            <td><span class="badge badge-info">${escapeHtml(v.voucherType)}</span></td>
            <td class="num" style="font-weight:600;">${escapeHtml(v.voucherNo)}</td>
            <td class="party-cell">${escapeHtml(party)}</td>
            <td class="num text-right" style="font-weight:600;">${formatINR(totalPaise)}${pendingPaise > 0 && settledPaise > 0 ? `<div style="font-size:10px;color:var(--warning);">Due ${formatINR(pendingPaise)}</div>` : ""}</td>
            <td class="text-center"><span class="badge ${bCls}">${bText}</span></td>
            <td class="text-right action-col" onclick="event.stopPropagation()">
              <div style="display:inline-flex;gap:4px;align-items:center;">
                ${canSettle ? `<button type="button" onclick="openBillSettleModal('${safeId}')" class="btn btn-xs btn-success" title="Record Payment / Receipt (Agst Ref)">${v.voucherType === "SALES" ? "Collect" : "Pay"}</button>` : ""}
                <button type="button" onclick="openTaxInvoiceById('${safeId}')" class="btn btn-xs">PDF</button>
                <button type="button" onclick="openVoucherDrawer('${safeId}')" class="btn btn-xs" title="Inspect Breakdown, 80mm POS, WhatsApp, Alter (11g) or Cancel">More</button>
              </div>
            </td>
          </tr>`;
        }).join("")
      : '<tr><td colspan="7" class="text-center" style="padding:24px;color:var(--text-muted);">No matching transactions. Click "+ New Invoice" or Sample Mode ▾ → Load Sample Data.</td></tr>';
  };

  window.debouncedDaybookSearch = debounce(() => window.renderDayBookOnly(), 75);
  window.debouncedStockSearch = debounce(() => window.renderStockItemsTable(), 75);
  window.debouncedPartyDir = debounce(() => window.renderPartyDirectory?.(), 75);
  window.debouncedWaPreview = debounce(() => window.previewWhatsAppReminder(), 110);

  window.renderPartyDirectory = function () {
    const tbody = document.getElementById("partyDirectoryBody");
    if (!tbody) return;
    const q = (document.getElementById("partyDirSearch")?.value || "").trim().toLowerCase();
    const grpFilter = document.getElementById("partyDirGroup")?.value || "";
    const tbRows = computeTrialBalance().rows;
    const tbMap = new Map(tbRows.map((r) => [r.ledgerName, r]));
    const rows = (state.ledgers || []).filter((l) => {
      if (grpFilter && l.parentGroup !== grpFilter) return false;
      if (q) {
        const hay = `${l.name} ${l.parentGroup} ${l.gstin || ""} ${l.phone || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    tbody.innerHTML = rows.length
      ? rows.map((l) => {
          const tbRow = tbMap.get(l.name);
          const netP = tbRow ? tbRow.closeDr - tbRow.closeCr : (l.openingDrCr === "DR" ? l.openingPaise : -l.openingPaise);
          const balTxt = `${formatINR(Math.abs(netP))} ${netP >= 0 ? "Dr" : "Cr"}`;
          const safeName = escapeHtml(l.name);
          return `<tr class="clickable-row" onclick="openLedgerDrawer('${safeName}')">
            <td style="font-weight:600;">${safeName}${l.msmeCategory && l.msmeCategory !== "NONE" ? ` <span class="badge badge-info" style="font-size:10px;">${escapeHtml(l.msmeCategory)}</span>` : ""}</td>
            <td>${escapeHtml(l.parentGroup)}</td>
            <td class="num" style="font-size:11.5px;">${escapeHtml(l.gstin || "Unregistered")}${l.phone ? `<div style="color:var(--text-muted);">${escapeHtml(l.phone)}</div>` : ""}</td>
            <td class="num text-right">${formatINR(l.openingPaise)} ${escapeHtml(l.openingDrCr)}</td>
            <td class="num text-right" style="font-weight:700;color:${netP >= 0 ? "var(--brand)" : "var(--success)"};">${balTxt}</td>
            <td class="text-right action-col" onclick="event.stopPropagation()">
              <div style="display:inline-flex;gap:4px;">
                <button type="button" onclick="openMasterModal('${safeName}')" class="btn btn-xs">Edit</button>
                <button type="button" onclick="switchView('parties'); BooksTallyPro && BooksTallyPro.switchSub('ptab','data-ptab','khata'); const s=document.getElementById('stmtPartySelect'); if(s){s.value='${safeName}'; loadPartyStatementUI();}" class="btn btn-xs btn-primary">Khata</button>
              </div>
            </td>
          </tr>`;
        }).join("")
      : '<tr><td colspan="6" class="text-center" style="padding:18px;color:var(--text-muted);">No matching ledger accounts found.</td></tr>';
  };

  function flushViewRender(view) {
    const tb = computeTrialBalance();
    const settlements = computeVoucherSettlements();
    const msme = computeMsme43bh(settlements);
    if (view === "dashboard") {
      renderDashboardCharts(tb, settlements);
      window.renderDayBookOnly(settlements);
    } else if (view === "stock") {
      window.renderStockItemsTable();
    } else if (view === "parties") {
      window.renderPartyDirectory();
    } else if (view === "compliance") {
      renderMsme43bhTable(msme);
      renderEinvoicesTable();
      if (!document.getElementById("gstr2bBody")?.children.length) {
        if (session?.mode === "tenant") window.BooksTallyPro?.runLiveGstr2bMatch?.();
        else window.runDemoGstr2bReconciliation();
      }
    } else if (view === "settings-billing") {
      populateSettingsForm();
      renderBillingView();
    } else if (view === "whatsapp") {
      window.previewWhatsAppReminder();
    } else if (view === "voucher") {
      updateVoucherBalanceHints();
      renderLiveInvoicePreview();
    } else if (view === "reports") {
      window.renderReports(window.__activeReportTab || "tb");
    }
    _dirtyViews.delete(view);
  }

  function renderAll() {
    document.getElementById("activeCompanyLabel").textContent = state.company.name || "Select Workspace";
    document.getElementById("activeCompanyGstin").textContent = `${state.company.gstin || "Unregistered"} · F3`;
    const lic = state.license || {};
    const planBtn = document.getElementById("activePlanBadge");
    let planLabel = lic.license_status === "PAID_ACTIVE" ? `${lic.plan_tier} Active` : `${lic.plan_tier || "TRIAL"} · Upgrade`;
    if (lic.license_status !== "PAID_ACTIVE" && lic.valid_until) {
      const daysLeft = Math.max(0, Math.ceil((new Date(lic.valid_until) - new Date()) / 86400000));
      planLabel = `${lic.plan_tier || "TRIAL"} · ${daysLeft}d left`;
    }
    planBtn.textContent = planLabel;
    planBtn.className = lic.license_status === "PAID_ACTIVE" ? "badge badge-success" : "badge badge-warning";

    const tb = computeTrialBalance();
    const settlements = computeVoucherSettlements();
    const msme = computeMsme43bh(settlements);
    let liquidity = 0; let income = 0; let expense = 0; let debtors = 0; let creditors = 0; let salesTotalP = 0; let purchTotalP = 0;
    for (const r of tb.rows) {
      if (["Cash-in-Hand", "Bank Accounts"].includes(r.parentGroup)) liquidity += r.closeDr - r.closeCr;
      if (r.parentGroup === "Sundry Debtors") debtors += r.closeDr - r.closeCr;
      if (r.parentGroup === "Sundry Creditors") creditors += r.closeCr - r.closeDr;
      if (r.parentGroup === "Sales Accounts") salesTotalP += r.closeCr - r.closeDr;
      if (r.parentGroup === "Purchase Accounts") purchTotalP += r.closeDr - r.closeCr;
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

    const lowStockCnt = (state.stockItems || []).filter((s) => Number(s.closing_qty ?? s.opening_qty ?? 0) <= 5).length;
    if (document.getElementById("ownerSalesVal")) document.getElementById("ownerSalesVal").textContent = formatINR(salesTotalP);
    if (document.getElementById("ownerPurchVal")) document.getElementById("ownerPurchVal").textContent = formatINR(purchTotalP);
    if (document.getElementById("ownerPayablesVal")) document.getElementById("ownerPayablesVal").textContent = formatINR(Math.max(0, creditors));
    if (document.getElementById("ownerLowStockVal")) {
      const lsEl = document.getElementById("ownerLowStockVal");
      lsEl.textContent = `${lowStockCnt} SKU${lowStockCnt === 1 ? "" : "s"}`;
      lsEl.style.color = lowStockCnt > 0 ? "var(--danger)" : "var(--success)";
    }
    const chkCard = document.getElementById("firstRunChecklistCard");
    if (chkCard) {
      if (_hideChecklistCached === null) {
        try { _hideChecklistCached = localStorage.getItem("booksos_hide_checklist_v1") === "1"; } catch (_e) { _hideChecklistCached = false; }
      }
      const bankMeta = lic.bank_details || {};
      const hasBrand = Boolean(bankMeta.address || bankMeta.logo_data_url || bankMeta.phone);
      const needsGuide = !_hideChecklistCached && (!hasBrand || !(state.stockItems || []).length || (state.vouchers || []).length < 1);
      chkCard.classList.toggle("hidden", !needsGuide);
    }

    if ((state._ledgerEpoch || 0) !== _lastSelectLedgerEpoch) {
      populateLedgerSelects();
      _lastSelectLedgerEpoch = state._ledgerEpoch || 0;
    }

    for (const vName of ["dashboard", "stock", "parties", "compliance", "settings-billing", "whatsapp", "voucher", "reports"]) {
      _dirtyViews.add(vName);
    }
    flushViewRender(currentView);
    if (document.getElementById("einvSeller") && state.company.gstin) {
      document.getElementById("einvSeller").value = state.company.gstin;
    }
    renderNotificationsBell(tb, msme, settlements);
    renderRightFKeyRail();
    if (window.BooksTallyPro && window.BooksTallyPro.onRenderAll) window.BooksTallyPro.onRenderAll();
  }

  // TallyPrime Helpers: Weekday Hints, Inline Current Balance, Pending Bill Picker, Bell Alerts & Right F-Key Rail
  function formatWeekdayHint(isoStr) {
    if (!isoStr || !/^\d{4}-\d{2}-\d{2}$/.test(isoStr)) return "";
    const d = new Date(`${isoStr}T00:00:00`);
    return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString("en-IN", { weekday: "short", day: "2-digit", month: "short" });
  }

  function getLedgerBalanceLabel(ledgerName, tbRows) {
    const rows = tbRows || computeTrialBalance().rows;
    const r = rows.find((x) => x.ledgerName === ledgerName);
    if (!r) return { text: "Cur Bal: ₹0.00", cls: "" };
    if (r.closeDr >= r.closeCr) return { text: `Cur Bal: ${formatINR(r.closeDr - r.closeCr)} Dr`, cls: "is-dr" };
    return { text: `Cur Bal: ${formatINR(r.closeCr - r.closeDr)} Cr`, cls: "is-cr" };
  }

  window.updateVoucherBalanceHints = function () {
    const tbRows = computeTrialBalance().rows;
    const ivP = document.getElementById("ivPartyLedger")?.value;
    const ivHint = document.getElementById("ivPartyBalHint");
    if (ivHint && ivP) {
      const b = getLedgerBalanceLabel(ivP, tbRows);
      ivHint.className = `cur-bal-hint num ${b.cls}`;
      ivHint.textContent = b.text;
    }
    const vchP = document.getElementById("vchPartyLedger")?.value;
    const vchHint = document.getElementById("vchPartyBalHint");
    if (vchHint && vchP) {
      const b = getLedgerBalanceLabel(vchP, tbRows);
      vchHint.className = `cur-bal-hint num ${b.cls}`;
      vchHint.textContent = b.text;
    }
    const ivD = document.getElementById("ivDate")?.value;
    const ivDH = document.getElementById("ivDateDayHint");
    if (ivDH) ivDH.textContent = ivD ? `· ${formatWeekdayHint(ivD)}` : "";
    const vchD = document.getElementById("vchDate")?.value;
    const vchDH = document.getElementById("vchDateDayHint");
    if (vchDH) vchDH.textContent = vchD ? `· ${formatWeekdayHint(vchD)}` : "";
    renderVoucherPendingBillsBar();
  };

  function renderVoucherPendingBillsBar() {
    const bar = document.getElementById("vchPendingBillsBar");
    if (!bar) return;
    if (!["RECEIPT", "PAYMENT"].includes(currentVoucherType)) {
      bar.classList.add("hidden");
      return;
    }
    const targetVType = currentVoucherType === "RECEIPT" ? "SALES" : "PURCHASE";
    const party = document.getElementById("vchPartyLedger")?.value || "";
    const settlements = computeVoucherSettlements();
    const candidates = (state.vouchers || [])
      .filter((v) => v.status !== "CANCELLED" && v.voucherType === targetVType)
      .map((v) => ({ v, partyName: extractVoucherParty(v), ...getVoucherBillPendingPaise(v, settlements) }))
      .filter((x) => x.pendingPaise > 0)
      .sort((a, b) => (a.partyName === party ? -1 : 1) - (b.partyName === party ? -1 : 1));
    if (!candidates.length) {
      bar.classList.add("hidden");
      return;
    }
    bar.classList.remove("hidden");
    const label = currentVoucherType === "RECEIPT" ? "Settle Customer Bill (Agst Ref):" : "Pay Supplier Bill (Agst Ref):";
    bar.innerHTML = `<strong style="color:var(--brand-text);">${label}</strong>` +
      candidates.slice(0, 6).map((c) => `<button type="button" onclick="pickPendingBillForVoucher('${escapeHtml(c.v.voucherNo)}','${escapeHtml(c.partyName)}',${(c.pendingPaise / 100).toFixed(2)})" class="btn btn-xs" style="${c.partyName === party ? "border-color:var(--brand);font-weight:700;" : ""}">${escapeHtml(c.v.voucherNo)} (${escapeHtml(c.partyName.trim().slice(0, 14).trim())}) · ${formatINR(c.pendingPaise)}</button>`).join("");
  }

  window.pickPendingBillForVoucher = function (billNo, partyName, pendingRupees) {
    const amtP = toPaise(pendingRupees);
    const partyEl = document.getElementById("vchPartyLedger");
    if (partyEl && [...partyEl.options].some((o) => o.value === partyName)) partyEl.value = partyName;
    const bankLedger = (state.ledgers.find((l) => l.parentGroup === "Bank Accounts") || state.ledgers.find((l) => l.parentGroup === "Cash-in-Hand") || state.ledgers[0] || { name: "Cash" }).name;
    voucherLineDrafts = currentVoucherType === "RECEIPT"
      ? [{ drCr: "DR", ledgerName: bankLedger, billRef: "", amountPaise: amtP }, { drCr: "CR", ledgerName: partyName, billRef: billNo, amountPaise: amtP }]
      : [{ drCr: "DR", ledgerName: partyName, billRef: billNo, amountPaise: amtP }, { drCr: "CR", ledgerName: bankLedger, billRef: "", amountPaise: amtP }];
    renderVoucherLines();
    updateVoucherBalanceHints();
    const narEl = document.getElementById("vchNarration");
    if (narEl) narEl.value = `${currentVoucherType === "RECEIPT" ? "Receipt" : "Payment"} against bill ${billNo}`;
    window.BooksToast?.success(`Linked Agst Ref ${billNo} (${formatINR(amtP)})`);
  };

  function renderNotificationsBell(tb, msme, settlements) {
    const box = document.getElementById("notificationsListBox");
    const badge = document.getElementById("notifCountBadge");
    if (!box || !badge) return;
    const alerts = [];
    if (msme && msme.alerts) {
      const risky = msme.alerts.filter((a) => a.status === "DISALLOWED" || a.status === "CRITICAL");
      if (risky.length) {
        alerts.push({ tone: "danger", title: `${risky.length} MSME 43B(h) Bill(s) Overdue / Critical`, meta: `Exposure: ${formatINR(msme.exposedPaise + msme.criticalPaise)}`, onClick: "BooksUI.closeNotifPopover(); switchView('compliance'); switchComplianceTab('msme')" });
      }
    }
    const today = new Date(isoToday());
    const overdueSales = (state.vouchers || []).filter((v) => v.status !== "CANCELLED" && v.voucherType === "SALES" && Math.round((today - new Date(v.date)) / 86400000) > 30 && getVoucherBillPendingPaise(v, settlements).pendingPaise > 0);
    if (overdueSales.length) {
      alerts.push({ tone: "warning", title: `${overdueSales.length} Customer Invoice(s) Overdue > 30 Days`, meta: `Click to inspect AR Ageing & send WhatsApp reminder`, onClick: "BooksUI.closeNotifPopover(); switchView('reports'); renderReports('ageing')" });
    }
    if (tb && !tb.isBalanced) {
      alerts.push({ tone: "danger", title: `Trial Balance Variance (${formatINR(tb.variance)})`, meta: `Click to inspect grouped Trial Balance`, onClick: "BooksUI.closeNotifPopover(); switchView('reports'); renderReports('tb')" });
    }
    const queued = (state.vouchers || []).filter((v) => v.status === "QUEUED_OFFLINE").length;
    if (queued > 0) {
      alerts.push({ tone: "info", title: `${queued} Offline Voucher(s) Pending Cloud Sync`, meta: `Auto-syncs on reconnect`, onClick: "BooksUI.closeNotifPopover(); syncWithBackend()" });
    }
    const drv = document.getElementById("storageDriveBadge")?.textContent || "";
    if (drv.includes("OS Drive")) {
      alerts.push({ tone: "warning", title: `Database on C: OS Drive`, meta: `Enable Cloud Mirror or move vault off C: via Backup tab`, onClick: "BooksUI.closeNotifPopover(); switchView('backup-import'); switchBackupTab('vault')" });
    }
    badge.textContent = String(alerts.length);
    badge.classList.toggle("hidden", alerts.length === 0);
    box.innerHTML = alerts.length
      ? alerts.map((a) => `<button type="button" onclick="${a.onClick}" class="utility-row" style="width:100%;border:1px solid var(--border);border-radius:8px;padding:8px 10px;background:var(--bg-subtle);text-align:left;cursor:pointer;display:flex;flex-direction:column;align-items:flex-start;gap:2px;">
          <span style="font-weight:700;font-size:12px;color:var(--${a.tone === "danger" ? "danger" : a.tone === "warning" ? "warning" : "brand"});">${escapeHtml(a.title)}</span>
          <span style="font-size:11px;color:var(--text-muted);">${escapeHtml(a.meta)}</span>
        </button>`).join("")
      : '<div class="notice notice-success" style="font-size:11.5px;">All clear! Zero overdue MSME bills, balanced books &amp; clean compliance pulse.</div>';
  }

  window.setDashboardMode = function (mode) {
    const isGw = mode === "gateway";
    document.getElementById("gatewayOfTallyPanel")?.classList.toggle("hidden", !isGw);
    document.getElementById("dashboardTilesPane")?.classList.toggle("hidden", isGw);
    const tBtn = document.getElementById("dashModeTilesBtn");
    const gBtn = document.getElementById("dashModeGatewayBtn");
    if (tBtn) { tBtn.className = !isGw ? "btn btn-xs btn-primary" : "btn btn-xs btn-ghost"; tBtn.setAttribute("aria-selected", String(!isGw)); }
    if (gBtn) { gBtn.className = isGw ? "btn btn-xs btn-primary" : "btn btn-xs btn-ghost"; gBtn.setAttribute("aria-selected", String(isGw)); }
  };

  window.toggleStripeView = function () {
    const on = document.body.classList.toggle("stripe-view");
    const btn = document.getElementById("stripeToggleBtn");
    if (btn) btn.textContent = `Stripe View: ${on ? "On" : "Off"}`;
    window.BooksToast?.show(`Stripe View ${on ? "enabled" : "disabled"}`, "info", { durationMs: 2500 });
  };

  function renderRightFKeyRail() {
    const rail = document.getElementById("rightFKeyRail");
    if (!rail) return;
    const items = [];
    items.push({ k: "Alt+F2", lbl: "Period", act: "BooksTallyPro && BooksTallyPro.openPeriodDialog()" });
    items.push({ k: "F3", lbl: "Company", act: "openBranchModal()" });
    items.push({ sep: true });
    if (currentView === "reports") {
      items.push({ k: "Alt+F1", lbl: window.__tallyReportDetailed !== false ? "Condensed" : "Detailed", act: "BooksTallyPro && BooksTallyPro.toggleReportDetail()", primary: window.__tallyReportDetailed !== false });
      items.push({ k: "TB", lbl: "Trial Bal", act: "renderReports('tb')" });
      items.push({ k: "P&L", lbl: "Profit & Loss", act: "renderReports('pnl')" });
      items.push({ k: "BS", lbl: "Balance Sheet", act: "renderReports('bs')" });
      items.push({ k: "Alt+E", lbl: "Export CSV", act: "BooksTallyPro && BooksTallyPro.exportActiveReportCsv()" });
      items.push({ k: "Alt+P", lbl: "Print A4", act: "BooksTallyPro && BooksTallyPro.printActiveReport()" });
    } else if (currentView === "voucher") {
      items.push({ k: "Ctrl+H", lbl: billingEntryMode === "item" ? "Dr/Cr Mode" : "Item Invoice", act: `setBillingEntryMode('${billingEntryMode === "item" ? "ledger" : "item"}')`, primary: true });
      items.push({ k: "Alt+A", lbl: "GST Analysis", act: "const d=document.getElementById('ivTaxAnalysisDetails'); if(d){d.open=!d.open; d.scrollIntoView({block:'nearest'});}" });
      items.push({ k: "F4", lbl: "Contra", act: "setVoucherType('CONTRA')" });
      items.push({ k: "F5", lbl: "Payment", act: "setVoucherType('PAYMENT')" });
      items.push({ k: "F6", lbl: "Receipt", act: "setVoucherType('RECEIPT')" });
      items.push({ k: "F7", lbl: "Journal", act: "setVoucherType('JOURNAL')" });
      items.push({ k: "F8", lbl: "Sales Inv", act: "setVoucherType('SALES')" });
      items.push({ k: "F9", lbl: "Purchase", act: "setVoucherType('PURCHASE')" });
      items.push({ sep: true });
      items.push({ k: "Alt+C", lbl: "New Ledger", act: "openMasterModal()" });
      items.push({ k: "Ctrl+S", lbl: "Accept/Save", act: `document.getElementById('${billingEntryMode === "item" ? "itemVoucherForm" : "voucherForm"}')?.requestSubmit()`, primary: true });
    } else if (currentView === "stock") {
      items.push({ k: "+", lbl: "New Item", act: "const d=document.getElementById('stockFormDisclosure'); if(d){d.open=true; document.getElementById('stName')?.focus();}", primary: true });
      items.push({ k: "Alt+F7", lbl: "Godowns", act: "BooksTallyPro && (BooksTallyPro.switchSub('ktab','data-ktab','godowns'), BooksTallyPro.loadStockModules())" });
      items.push({ k: "Labels", lbl: "Barcode Print", act: "openBarcodePrintModal()" });
      items.push({ k: "Val", lbl: "Valuation", act: "BooksTallyPro && (BooksTallyPro.switchSub('ktab','data-ktab','analytics'), BooksTallyPro.loadInventoryAnalytics('summary'))" });
      items.push({ k: "Alt+G", lbl: "Go To", act: "openGoToPalette()" });
    } else if (currentView === "parties") {
      items.push({ k: "+", lbl: "New Party", act: "openMasterModal()", primary: true });
      items.push({ k: "Khata", lbl: "Statement", act: "BooksTallyPro && BooksTallyPro.switchSub('ptab','data-ptab','khata')" });
      items.push({ k: "List", lbl: "All Parties", act: "BooksTallyPro && BooksTallyPro.switchSub('ptab','data-ptab','directory'); renderPartyDirectory()" });
      items.push({ k: "Bills", lbl: "Overdue Int", act: "BooksTallyPro && (BooksTallyPro.switchSub('ptab','data-ptab','bills'), BooksTallyPro.loadBillsAndInterest())" });
      items.push({ k: "Budg", lbl: "Budgets", act: "BooksTallyPro && (BooksTallyPro.switchSub('ptab','data-ptab','budgets'), BooksTallyPro.loadBudgets())" });
    } else if (currentView === "banking") {
      items.push({ k: "BRS", lbl: "Reconcile", act: "BooksTallyPro && (BooksTallyPro.switchSub('nbtab','data-nbtab','brs'), BooksTallyPro.loadBrs())", primary: true });
      items.push({ k: "Chq", lbl: "Cheques", act: "BooksTallyPro && (BooksTallyPro.switchSub('nbtab','data-nbtab','cheques'), BooksTallyPro.loadCheques())" });
      items.push({ k: "PDC", lbl: "PDC Register", act: "BooksTallyPro && (BooksTallyPro.switchSub('nbtab','data-nbtab','pdc'), BooksTallyPro.loadPdcRegister())" });
      items.push({ k: "F5", lbl: "Payment", act: "switchView('voucher'); setVoucherType('PAYMENT')" });
      items.push({ k: "F6", lbl: "Receipt", act: "switchView('voucher'); setVoucherType('RECEIPT')" });
    } else if (currentView === "compliance") {
      items.push({ k: "2B", lbl: "Match 2B", act: "switchComplianceTab('gstr2b'); BooksTallyPro && BooksTallyPro.runLiveGstr2bMatch()", primary: true });
      items.push({ k: "IRN", lbl: "e-Invoice", act: "switchComplianceTab('einvoice')" });
      items.push({ k: "TDS", lbl: "26Q / TCS", act: "switchComplianceTab('tdstcs'); BooksTallyPro && BooksTallyPro.loadTdsTcs()" });
      items.push({ k: "11(g)", lbl: "Audit Diffs", act: "switchComplianceTab('audit'); BooksTallyPro && BooksTallyPro.loadAuditDiffs()" });
      items.push({ k: "JSON", lbl: "GSTR Export", act: "downloadGstrExportJson()" });
    } else {
      items.push({ k: "F4", lbl: "Contra", act: "switchView('voucher'); setVoucherType('CONTRA')" });
      items.push({ k: "F5", lbl: "Payment", act: "switchView('voucher'); setVoucherType('PAYMENT')" });
      items.push({ k: "F6", lbl: "Receipt", act: "switchView('voucher'); setVoucherType('RECEIPT')" });
      items.push({ k: "F7", lbl: "Journal", act: "switchView('voucher'); setVoucherType('JOURNAL')" });
      items.push({ k: "F8", lbl: "Sales Inv", act: "switchView('voucher'); setVoucherType('SALES')", primary: true });
      items.push({ k: "F9", lbl: "Purchase", act: "switchView('voucher'); setVoucherType('PURCHASE')" });
      items.push({ sep: true });
      items.push({ k: "Alt+G", lbl: "Go To", act: "openGoToPalette()" });
      items.push({ k: "Alt+C", lbl: "New Ledger", act: "openMasterModal()" });
      items.push({ k: "F11", lbl: "Features", act: "switchView('settings-billing'); switchSettingsTab('controls')" });
    }
    items.push({ sep: true });
    items.push({ k: "Alt+S", lbl: "Stripe View", act: "toggleStripeView()" });
    items.push({ k: "Ctrl+Sh+T", lbl: "Theme", act: "cycleTheme()" });
    rail.innerHTML = items.map((it) => it.sep
      ? '<div class="fkey-sep"></div>'
      : `<button type="button" onclick="${it.act}" class="fkey-btn ${it.primary ? "fkey-primary" : ""}"><span class="fkey-code">${escapeHtml(it.k)}</span><span class="fkey-label">${escapeHtml(it.lbl)}</span></button>`
    ).join("");
  }

  function populateLedgerSelects() {
    const opts = state.ledgers.map((l) => `<option value="${escapeHtml(l.name)}">${escapeHtml(l.name)} (${escapeHtml(l.parentGroup)})</option>`).join("");
    for (const id of ["vchPartyLedger", "ivPartyLedger", "stmtPartySelect"]) {
      const sel = document.getElementById(id); if (!sel) continue;
      const prev = sel.value; sel.innerHTML = opts;
      if (prev && state.ledgers.some((l) => l.name === prev)) sel.value = prev;
    }
    const payAccts = state.ledgers.filter((l) => ["Cash-in-Hand", "Bank Accounts", "Bank OD A/c"].includes(l.parentGroup));
    const colSel = document.getElementById("ivCollectAccount");
    if (colSel) {
      const prevCol = colSel.value;
      colSel.innerHTML = (payAccts.length ? payAccts : state.ledgers).map((l) => `<option value="${escapeHtml(l.name)}">${escapeHtml(l.name)}</option>`).join("");
      if (prevCol && [...colSel.options].some((o) => o.value === prevCol)) colSel.value = prevCol;
    }
    const debtors = state.ledgers.filter((l) => l.parentGroup === "Sundry Debtors");
    document.getElementById("waPartySelect").innerHTML = (debtors.length ? debtors : state.ledgers).map((l) => `<option value="${escapeHtml(l.name)}">${escapeHtml(l.name)}</option>`).join("");
  }

  // Stock & Itemized Billing
  window.resetStockForm = function () {
    document.getElementById("stockForm")?.reset();
    const title = document.getElementById("stockFormDisclosureTitle");
    if (title) title.textContent = "+ Add New Stock Item / SKU / Barcode";
  };

  window.submitStockItem = async function (event) {
    event.preventDefault();
    const payload = {
      name: document.getElementById("stName").value.trim(),
      barcode: (document.getElementById("stBarcode")?.value || "").trim(),
      hsn_code: document.getElementById("stHsn").value.trim(),
      base_unit: document.getElementById("stUnit").value.trim() || "Nos",
      gst_rate: Number(document.getElementById("stGst").value || 5),
      selling_rate: Number(document.getElementById("stSellRate").value || 0),
      purchase_rate: Number(document.getElementById("stBuyRate").value || 0),
      opening_qty: Number(document.getElementById("stOpenQty").value || 0),
      opening_value: Number(document.getElementById("stOpenQty").value || 0) * Number(document.getElementById("stBuyRate").value || 0),
    };
    try {
      const res = await apiFetch(`/accounting/companies/${state.company.id}/stock-items`, { method: "POST", body: JSON.stringify(payload) });
      window.resetStockForm();
      showElMsg("stockFormFeedback", res && res.queued_offline ? `Queued OFFLINE "${payload.name}" in IndexedDB — will auto-sync when online.` : `Saved "${payload.name}" (HSN ${payload.hsn_code || "N/A"}${payload.barcode ? `, Barcode ${payload.barcode}` : ""}).`, false);
      if (!res || !res.queued_offline) {
        await window.syncWithBackend();
      } else if (window.BooksOffline && session && session.activeCompanyId) {
        await window.BooksOffline.saveSnapshot(session.activeCompanyId, { boot: { company: state.company, license: state.license, groups: state.groups, ledgers: state.ledgers, stock_items: state.stockItems, vouchers: state.vouchers.filter((v) => v.status !== "QUEUED_OFFLINE"), einvoices: state.einvoices }, auditBlocks: state.auditBlocks });
      }
    } catch (err) { showElMsg("stockFormFeedback", String(err.message || err), true); }
  };

  function renderStockSummaryStrip() {
    const strip = document.getElementById("stockSummaryStrip");
    if (!strip) return;
    const items = state.stockItems || [];
    if (!items.length) {
      strip.innerHTML = '<div class="notice">Add stock items below or click Sample Mode ▾ → Load Sample Data to inspect stock valuation &amp; top-SKU bars.</div>';
      return;
    }
    let totVal = 0; let totQty = 0; let lowCount = 0;
    const ranked = items.map((it) => {
      const q = Number(it.closing_qty ?? it.opening_qty ?? 0);
      const r = Number(it.purchase_rate || it.selling_rate || 0);
      const val = Math.max(0, q * r);
      totVal += val; totQty += q;
      if (q <= 5) lowCount++;
      return { name: it.name, q, unit: it.base_unit || "Nos", val };
    }).sort((a, b) => b.val - a.val);
    const maxV = Math.max(1, ranked[0]?.val || 1);
    const topBars = ranked.slice(0, 5).map((r) => {
      const w = Math.max(4, Math.round((r.val / maxV) * 100));
      return `<div style="display:grid;grid-template-columns:minmax(110px,180px) 1fr auto;gap:8px;align-items:center;font-size:11.5px;">
        <span style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-weight:600;">${escapeHtml(r.name)}</span>
        <div class="ageing-bar-track" style="height:8px;"><div class="ageing-seg" style="width:${w}%;background:var(--brand);"></div></div>
        <span class="num" style="font-weight:700;">₹${Math.round(r.val).toLocaleString("en-IN")} (${r.q} ${escapeHtml(r.unit)})</span>
      </div>`;
    }).join("");
    strip.innerHTML = `
      <div class="kpi-grid" style="margin-bottom:10px;">
        <div class="kpi-card kpi-brand"><div class="kpi-label">Closing Stock Value</div><div class="kpi-value num">₹${totVal.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</div></div>
        <div class="kpi-card kpi-success"><div class="kpi-label">Total Inventory Qty</div><div class="kpi-value num">${totQty.toLocaleString("en-IN")} <span style="font-size:12px;font-weight:500;">across ${items.length} SKUs</span></div></div>
        <div class="kpi-card ${lowCount ? "kpi-warning" : ""}"><div class="kpi-label">Low / Zero Stock SKUs</div><div class="kpi-value num">${lowCount}</div></div>
      </div>
      <div class="card" style="background:var(--bg-subtle);padding:10px 14px;display:flex;flex-direction:column;gap:6px;">
        <div style="font-size:11px;font-weight:700;color:var(--text-muted);text-transform:uppercase;">Top Stock Value Distribution</div>
        ${topBars}
      </div>
    `;
  }

  window.dismissSetupChecklist = function () {
    _hideChecklistCached = true;
    try { localStorage.setItem("booksos_hide_checklist_v1", "1"); } catch (_e) {}
    document.getElementById("firstRunChecklistCard")?.classList.add("hidden");
  };

  window.renderStockItemsTable = function renderStockItemsTable() {
    renderStockSummaryStrip();
    const tbody = document.getElementById("stockItemsBody"); if (!tbody) return;
    const q = (document.getElementById("stockSearchInput")?.value || "").trim().toLowerCase();
    const lowOnly = Boolean(document.getElementById("stockLowOnlyChk")?.checked);
    const filtered = (state.stockItems || []).filter((it) => {
      const closing = Number(it.closing_qty ?? it.opening_qty ?? 0);
      if (lowOnly && closing > 5) return false;
      if (q) {
        const hay = `${it.name || ""} ${it.hsn_code || ""} ${it.barcode || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    tbody.innerHTML = filtered.length
      ? filtered.map((it, idx) => {
          const code = window.BooksBarcode ? window.BooksBarcode.deriveItemBarcodeCode(it, idx + 1) : (it.barcode || "");
          const skuLine = it.barcode ? `SKU: ${escapeHtml(it.barcode)}` : (code ? `Auto SKU: ${escapeHtml(code)}` : "");
          const closing = Number(it.closing_qty ?? it.opening_qty ?? 0);
          return `<tr class="clickable-row" onclick="openStockDrawer('${escapeHtml(it.name)}')">
            <td><div style="font-weight:600;">${escapeHtml(it.name)}</div>${skuLine ? `<div class="num" style="font-size:10.5px;color:var(--text-muted);">${skuLine}</div>` : ""}</td>
            <td class="num">${escapeHtml(it.hsn_code || "—")}</td>
            <td class="num">${escapeHtml(it.gst_rate)}%</td>
            <td class="num text-right">₹${Number(it.selling_rate || 0).toFixed(2)}</td>
            <td class="num text-right">${escapeHtml(it.opening_qty)} ${escapeHtml(it.base_unit)}</td>
            <td class="num text-right" style="font-weight:700;color:${closing <= 5 ? "var(--danger)" : "var(--success)"};">${escapeHtml(it.closing_qty ?? it.opening_qty)} ${escapeHtml(it.base_unit)}</td>
            <td class="text-right action-col" onclick="event.stopPropagation()"><button type="button" onclick="event.stopPropagation(); openBarcodePrintModal('${escapeHtml(it.name)}')" class="btn btn-xs">Barcode</button></td>
          </tr>`;
        }).join("")
      : `<tr><td colspan="7" class="text-center" style="padding:20px;color:var(--text-muted);">${(state.stockItems || []).length ? "No stock items match your filter." : "No stock items added yet."}</td></tr>`;
  };

  window.autoGenerateItemBarcode = function () {
    const inp = document.getElementById("stBarcode");
    if (!inp || !window.BooksBarcode) return;
    const name = (document.getElementById("stName")?.value || "").trim() || `ITEM-${(state.stockItems || []).length + 1}`;
    const hsn = (document.getElementById("stHsn")?.value || "").trim();
    const code = window.BooksBarcode.generateAutoBarcode(name, hsn);
    inp.value = code;
    inp.focus();
    window.BooksToast?.show(`Generated EAN-13 SKU: ${code}`, "info", { durationMs: 2600 });
  };

  window.openBarcodePrintModal = function (focusItemName = null, customCopiesMap = null) {
    if (!window.BooksBarcode) return;
    const items = state.stockItems || [];
    if (!items.length && !customCopiesMap) {
      window.BooksToast?.warn("Add at least one stock item (or load Sample Data) before printing barcodes.");
      switchView("stock");
      const disc = document.getElementById("stockFormDisclosure");
      if (disc) disc.open = true;
      return;
    }
    const companyName = state.company?.name || "Algorise BooksOS";
    window.BooksBarcode.openBarcodePrintModal(companyName, items, focusItemName, customCopiesMap);
  };

  window.openInvoiceBarcodeModal = function () {
    if (!window.BooksBarcode) return;
    const rows = (itemInvoiceDrafts || []).filter((r) => String(r.item_name || "").trim());
    if (!rows.length) {
      window.BooksToast?.warn("Add at least one item row before printing invoice barcode labels.");
      return;
    }
    const stockByName = Object.fromEntries((state.stockItems || []).map((s) => [s.name, s]));
    const items = [];
    const copiesMap = {};
    rows.forEach((r) => {
      const name = String(r.item_name).trim();
      const qty = Math.max(1, Math.min(200, Math.round(Number(r.qty || 1))));
      copiesMap[name] = (copiesMap[name] || 0) + qty;
      if (!items.some((x) => x.name === name)) {
        const existing = stockByName[name];
        items.push(existing || {
          name,
          barcode: "",
          hsn_code: r.hsn_code || "5407",
          base_unit: r.unit || "Pcs",
          gst_rate: Number(r.gst_rate || 5),
          selling_rate: Number(r.rate || 0),
          opening_qty: qty,
          closing_qty: qty,
        });
      }
    });
    (state.stockItems || []).forEach((s) => {
      if (!items.some((x) => x.name === s.name)) items.push(s);
    });
    const companyName = state.company?.name || "Algorise BooksOS";
    window.BooksBarcode.openBarcodePrintModal(companyName, items, null, copiesMap);
  };

  const ITEMIZED_TYPES = ["SALES", "PURCHASE", "CREDIT_NOTE", "DEBIT_NOTE"];
  let lastOrdersCache = [];

  window.setBillingEntryMode = function (mode) {
    document.getElementById("ordersChallansPanel")?.classList.add("hidden");
    const orderBtn = document.getElementById("modeOrderBtn");
    if (orderBtn) orderBtn.className = "btn btn-sm";
    billingEntryMode = mode === "item" && ITEMIZED_TYPES.includes(currentVoucherType) ? "item" : "ledger";
    const isItem = billingEntryMode === "item";
    document.getElementById("itemInvoicePanel").classList.toggle("hidden", !isItem);
    document.getElementById("voucherForm").classList.toggle("hidden", isItem);
    document.getElementById("modeItemBtn").className = isItem ? "btn btn-sm btn-primary" : "btn btn-sm";
    document.getElementById("modeLedgerBtn").className = !isItem ? "btn btn-sm btn-primary" : "btn btn-sm";
    renderRightFKeyRail();
  };

  function resetItemInvoiceRows() {
    const first = state.stockItems[0];
    itemInvoiceDrafts = [{
      item_name: first ? first.name : "Goods Supply",
      hsn_code: first ? (first.hsn_code || "5407") : "5407",
      qty: 10, unit: first ? (first.base_unit || "Mtr") : "Nos",
      rate: first ? Number(first.selling_rate || 450) : 1000,
      discount_pct: 0,
      gst_rate: first ? Number(first.gst_rate || 5) : 5,
    }];
    if (document.getElementById("ivExtraCharges")) document.getElementById("ivExtraCharges").value = "0.00";
    renderItemInvoiceRows();
  }

  window.onItemPartyChanged = function () {
    const led = state.ledgers.find((l) => l.name === document.getElementById("ivPartyLedger").value);
    if (led) document.getElementById("ivPartyGstin").value = led.gstin || "";
    updateVoucherBalanceHints();
    updateItemInvoiceTotals();
  };
  window.addItemInvoiceRow = function () {
    itemInvoiceDrafts.push({ item_name: "", hsn_code: "5407", qty: 1, unit: "Nos", rate: 0, discount_pct: 0, gst_rate: 5 });
    renderItemInvoiceRows();
  };
  window.scanPosBarcode = function () {
    const inp = document.getElementById("posBarcodeScan");
    const q = (inp && inp.value ? inp.value : "").trim().toLowerCase();
    if (!q) return;
    const items = state.stockItems || [];
    const match =
      items.find((s) => String(s.barcode || "").trim().toLowerCase() === q) ||
      items.find((s) => String(s.name || "").trim().toLowerCase() === q) ||
      items.find((s) => String(s.name || "").trim().toLowerCase().includes(q));
    if (!match) {
      showElMsg("ivFeedback", `No stock item matched barcode/SKU "${inp.value.trim()}". Add it under Stock Masters first.`, true);
      return;
    }
    const existing = itemInvoiceDrafts.find((r) => String(r.item_name || "").toLowerCase() === match.name.toLowerCase());
    if (existing) {
      existing.qty = Number(existing.qty || 0) + 1;
    } else {
      const rate = ["PURCHASE", "DEBIT_NOTE"].includes(currentVoucherType) ? Number(match.purchase_rate || 0) : Number(match.selling_rate || 0);
      const nextRow = { item_name: match.name, hsn_code: match.hsn_code || "5407", qty: 1, unit: match.base_unit || "Nos", rate, discount_pct: 0, gst_rate: Number(match.gst_rate || 5) };
      if (itemInvoiceDrafts.length === 1 && !itemInvoiceDrafts[0].item_name) itemInvoiceDrafts[0] = nextRow;
      else itemInvoiceDrafts.push(nextRow);
    }
    if (inp) inp.value = "";
    renderItemInvoiceRows();
    showElMsg("ivFeedback", `Added "${match.name}" via POS quick scan.`, false);
  };

  function calcLineNetPaise(r) {
    const gross = Number(r.qty || 0) * Number(r.rate || 0) * 100;
    const disc = Math.min(100, Math.max(0, Number(r.discount_pct || 0)));
    const sub = Math.round(gross * (1 - disc / 100));
    const tx = Math.round((sub * Number(r.gst_rate || 0)) / 100);
    return { sub, tx, total: sub + tx };
  }

  function renderItemInvoiceRows() {
    const tbody = document.getElementById("ivLinesBody");
    const stockMap = Object.fromEntries((state.stockItems || []).map((s) => [s.name, s]));
    const stockNames = (state.stockItems || []).map((s) => `<option value="${escapeHtml(s.name)}">${escapeHtml(s.name)}</option>`).join("");
    tbody.innerHTML = itemInvoiceDrafts.map((row, idx) => {
      const matched = stockMap[row.item_name];
      const avail = matched ? Number(matched.closing_qty ?? matched.opening_qty ?? 0) : null;
      const warnLow = avail !== null && currentVoucherType === "SALES" && Number(row.qty || 0) > avail;
      const hintHtml = matched ? `<div id="ivStockHint_${idx}" class="num" style="font-size:10px;color:${warnLow ? "var(--danger)" : "var(--text-muted)"};margin-top:2px;">Avail: ${avail} ${escapeHtml(matched.base_unit || row.unit)} · Cost ₹${Number(matched.purchase_rate || 0).toFixed(0)}</div>` : `<div id="ivStockHint_${idx}"></div>`;
      return `<tr data-iv-row="${idx}">
        <td><input list="stockItemsDatalist" type="text" data-iv-field="item_name" value="${escapeHtml(row.item_name)}" oninput="window.__books.pickStockItem(${idx}, this.value)" placeholder="Item / Service Name" />${hintHtml}</td>
        <td><input type="text" data-iv-field="hsn_code" value="${escapeHtml(row.hsn_code)}" oninput="window.__books.upItem(${idx}, 'hsn_code', this.value)" class="num" /></td>
        <td><input type="number" step="0.01" min="0.01" data-iv-field="qty" value="${row.qty}" oninput="window.__books.upItem(${idx}, 'qty', Number(this.value))" class="num text-right" /></td>
        <td><input type="text" data-iv-field="unit" value="${escapeHtml(row.unit)}" oninput="window.__books.upItem(${idx}, 'unit', this.value)" /></td>
        <td><input type="number" step="0.01" min="0" data-iv-field="rate" value="${row.rate}" oninput="window.__books.upItem(${idx}, 'rate', Number(this.value))" class="num text-right" /></td>
        <td><input type="number" step="0.1" min="0" max="100" data-iv-field="discount_pct" value="${Number(row.discount_pct || 0)}" oninput="window.__books.upItem(${idx}, 'discount_pct', Number(this.value))" class="num text-right" /></td>
        <td><input type="number" step="0.01" min="0" max="28" data-iv-field="gst_rate" value="${row.gst_rate}" oninput="window.__books.upItem(${idx}, 'gst_rate', Number(this.value))" class="num text-right" /></td>
        <td class="num text-right" style="font-weight:700;" id="ivRowTot_${idx}">₹0.00</td>
        <td class="text-center"><button type="button" onclick="window.__books.rmItem(${idx})" class="btn btn-ghost btn-sm" style="color:var(--danger);">✕</button></td>
      </tr>`;
    }).join("");
    let dl = document.getElementById("stockItemsDatalist");
    if (!dl) { dl = document.createElement("datalist"); dl.id = "stockItemsDatalist"; document.body.appendChild(dl); }
    dl.innerHTML = stockNames;
    updateItemInvoiceTotals();
  }

  window.toggleIvCollectNow = function () {
    const checked = Boolean(document.getElementById("ivCollectNow")?.checked);
    document.getElementById("ivCollectNowFields")?.classList.toggle("hidden", !checked);
    const lbl = document.getElementById("ivCollectNowLabel");
    if (lbl) {
      lbl.textContent = ["PURCHASE", "DEBIT_NOTE"].includes(currentVoucherType)
        ? "Mark as Paid Now (Auto-post Payment voucher against supplier bill)"
        : "Mark as Paid Immediately (Auto-post Receipt / Payment against this bill)";
    }
  };

  window.validatePartyGstinUI = async function () {
    const raw = (document.getElementById("ivPartyGstin")?.value || "").trim().toUpperCase();
    const badge = document.getElementById("ivPartyGstinBadge");
    if (!raw) {
      if (badge) badge.innerHTML = '<span style="color:var(--text-muted);">(Unregistered B2C)</span>';
      return;
    }
    const gstRe = /^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$/;
    if (!gstRe.test(raw)) {
      if (badge) badge.innerHTML = '<span style="color:var(--danger);">Invalid Format</span>';
      window.BooksToast?.warn("Enter a valid 15-character GSTIN (e.g. 24AABCA1234F1Z5).");
      return;
    }
    try {
      const res = await apiFetch(`/accounting/compliance/validate-gstin?gstin=${encodeURIComponent(raw)}`);
      const isOk = Boolean(res && res.format_valid && res.checksum_valid);
      if (badge) {
        badge.innerHTML = isOk
          ? `<span style="color:var(--success);">✓ State ${escapeHtml(res.state_code)} · ${escapeHtml(res.state_name || "Verified")}</span>`
          : `<span style="color:var(--danger);">Checksum Error (Expected ${escapeHtml(res.expected_check_digit || "?")})</span>`;
      }
      if (isOk) window.BooksToast?.success(`Verified GSTIN for ${res.state_name || `State ${res.state_code}`}`);
      else window.BooksToast?.warn(`GSTIN check digit mismatch (Expected ${res.expected_check_digit || "?"})`);
    } catch (_e) {
      if (badge) badge.innerHTML = `<span style="color:var(--success);">✓ Format OK (State ${escapeHtml(raw.slice(0, 2))})</span>`;
    }
    renderLiveInvoicePreview();
  };

  window.renderLiveInvoicePreview = function () {
    const card = document.getElementById("ivLivePreviewCard");
    if (!card) return;
    const sellerGstin = state.company.gstin || "";
    const buyerName = document.getElementById("ivPartyLedger")?.value || "Walk-in / Customer";
    const buyerGstin = (document.getElementById("ivPartyGstin")?.value || "").trim().toUpperCase();
    const invNo = document.getElementById("ivNo")?.value || "INV/DRAFT";
    const invDate = document.getElementById("ivDate")?.value || isoToday();
    const notes = document.getElementById("ivNarration")?.value || "";
    const sellerState = (sellerGstin && sellerGstin.slice(0, 2)) || state.company.stateCode || "24";
    const buyerState = (buyerGstin && buyerGstin.slice(0, 2)) || sellerState;
    const isInter = sellerState !== buyerState;

    const docMap = { SALES: "TAX INVOICE", PURCHASE: "PURCHASE BILL", CREDIT_NOTE: "CREDIT NOTE", DEBIT_NOTE: "DEBIT NOTE" };
    document.getElementById("prevSellerName").textContent = state.company.name || "Your Business";
    document.getElementById("prevSellerGstin").textContent = sellerGstin ? `GSTIN: ${sellerGstin} (State ${sellerState})` : `Unregistered · State ${sellerState}`;
    document.getElementById("prevDocTitle").textContent = docMap[currentVoucherType] || "TAX INVOICE";
    document.getElementById("prevInvNo").textContent = invNo;
    document.getElementById("prevInvDate").textContent = invDate;
    document.getElementById("prevBuyerName").textContent = buyerName;
    document.getElementById("prevBuyerGstin").textContent = `${buyerGstin ? `GSTIN: ${buyerGstin} · ` : ""}${isInter ? `Inter-State IGST (${buyerState})` : `Intra-State CGST+SGST (${buyerState})`}`;

    let taxableP = 0; let taxP = 0;
    const rowsHtml = itemInvoiceDrafts.map((r) => {
      const { sub, tx, total } = calcLineNetPaise(r);
      taxableP += sub; taxP += tx;
      return `<tr><td>${escapeHtml(r.item_name || "Item")}${Number(r.discount_pct || 0) > 0 ? ` <span style="color:#64748B;">(-${Number(r.discount_pct)}%)</span>` : ""}</td><td class="num">${escapeHtml(r.hsn_code || "—")}</td><td class="num text-right">${escapeHtml(r.qty)}</td><td class="num text-right">${formatINR(total)}</td></tr>`;
    }).join("");
    document.getElementById("prevItemsBody").innerHTML = rowsHtml || '<tr><td colspan="4" style="color:#64748B;">Add an item row</td></tr>';

    const extraP = Math.max(0, Math.round(Number(document.getElementById("ivExtraCharges")?.value || 0) * 100));
    const extraLbl = (document.getElementById("ivExtraLabel")?.value || "Shipping & Packing Charges").trim() || "Shipping & Packing Charges";
    const autoRound = Boolean(document.getElementById("ivAutoRoundOff")?.checked);
    const halfTaxP = Math.round(taxP / 2);
    const remTaxP = taxP - halfTaxP;
    const rawGrandP = taxableP + taxP + extraP;
    const grandP = autoRound ? Math.round(rawGrandP / 100) * 100 : rawGrandP;
    const roundOffP = grandP - rawGrandP;
    const collectAmtEl = document.getElementById("ivCollectAmount");
    if (collectAmtEl && !document.getElementById("ivCollectNow")?.checked) {
      collectAmtEl.value = (grandP / 100).toFixed(2);
    }
    const taxRows = isInter
      ? `<div style="display:flex;justify-content:space-between;"><span>IGST</span><span>${formatINR(taxP)}</span></div>`
      : `<div style="display:flex;justify-content:space-between;"><span>CGST</span><span>${formatINR(halfTaxP)}</span></div><div style="display:flex;justify-content:space-between;"><span>SGST</span><span>${formatINR(remTaxP)}</span></div>`;
    document.getElementById("prevTotalsBox").innerHTML = `
      <div style="display:flex;justify-content:space-between;"><span>Taxable Value</span><span>${formatINR(taxableP)}</span></div>
      ${taxRows}
      ${extraP > 0 ? `<div style="display:flex;justify-content:space-between;"><span>${escapeHtml(extraLbl)}</span><span>${formatINR(extraP)}</span></div>` : ""}
      ${roundOffP !== 0 ? `<div style="display:flex;justify-content:space-between;"><span>Round Off</span><span>${roundOffP > 0 ? "+" : ""}${formatINR(roundOffP)}</span></div>` : ""}
      <div style="display:flex;justify-content:space-between;font-weight:800;font-size:13px;border-top:1.5px solid #0F172A;padding-top:4px;margin-top:3px;"><span>Grand Total</span><span>${formatINR(grandP)}</span></div>
    `;
    const upi = (state.license && state.license.upi_vpa) || state.company.upiVpa || "";
    document.getElementById("prevNotesLine").textContent = `${notes ? `${notes} · ` : ""}${upi ? `UPI QR Ready: ${upi}` : "Set Business UPI VPA in Settings to embed instant QR"}`;
    renderLiveGstTaxAnalysis(isInter);
  };

  function renderLiveGstTaxAnalysis(isInter) {
    const box = document.getElementById("ivTaxAnalysisBody");
    const badge = document.getElementById("ivTaxModeBadge");
    if (badge) badge.textContent = isInter ? "Inter-State (IGST)" : "Intra-State (CGST + SGST)";
    if (!box) return;
    const hsnMap = {};
    for (const r of itemInvoiceDrafts) {
      const hsn = r.hsn_code || "UNSPEC";
      const rate = Number(r.gst_rate || 0);
      const key = `${hsn}|${rate}`;
      if (!hsnMap[key]) hsnMap[key] = { hsn, rate, taxableP: 0, taxP: 0 };
      const { sub, tx } = calcLineNetPaise(r);
      hsnMap[key].taxableP += sub;
      hsnMap[key].taxP += tx;
    }
    const rows = Object.values(hsnMap);
    box.innerHTML = rows.length
      ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>HSN/SAC</th><th class="text-right">Taxable</th><th class="text-right">Rate</th><th class="text-right">${isInter ? "IGST" : "CGST"}</th><th class="text-right">${isInter ? "—" : "SGST"}</th><th class="text-right">Total Tax</th></tr></thead><tbody>${rows.map((x) => {
          const half = Math.round(x.taxP / 2);
          const rem = x.taxP - half;
          return `<tr><td class="num">${escapeHtml(x.hsn)}</td><td class="num text-right">${formatINR(x.taxableP)}</td><td class="num text-right">${x.rate}%</td><td class="num text-right">${formatINR(isInter ? x.taxP : half)}</td><td class="num text-right">${isInter ? "—" : formatINR(rem)}</td><td class="num text-right" style="font-weight:700;">${formatINR(x.taxP)}</td></tr>`;
        }).join("")}</tbody></table></div>`
      : '<div style="font-size:11.5px;color:var(--text-muted);">Add items above to preview statutory HSN GST breakdown.</div>';
  }

  function updateItemInvoiceTotals() {
    let taxableP = 0; let taxP = 0;
    itemInvoiceDrafts.forEach((r, idx) => {
      const { sub, tx, total } = calcLineNetPaise(r);
      taxableP += sub; taxP += tx;
      const cell = document.getElementById(`ivRowTot_${idx}`);
      if (cell) cell.textContent = formatINR(total);
    });
    const extraP = Math.max(0, Math.round(Number(document.getElementById("ivExtraCharges")?.value || 0) * 100));
    const autoRound = Boolean(document.getElementById("ivAutoRoundOff")?.checked);
    const rawGrandP = taxableP + taxP + extraP;
    const grandP = autoRound ? Math.round(rawGrandP / 100) * 100 : rawGrandP;
    document.getElementById("ivTaxSummary").textContent = `Taxable: ${formatINR(taxableP)} · GST: ${formatINR(taxP)}${extraP > 0 ? ` · Extra: ${formatINR(extraP)}` : ""} · Total: ${formatINR(grandP)}`;
    renderLiveInvoicePreview();
  }
  window.updateItemInvoiceTotals = updateItemInvoiceTotals;

  function generateNextVoucherNumber(vtype) {
    const prefix = vtype === "SALES" ? ((state.license && state.license.invoice_prefix) || "INV/26-27/") : `${vtype.slice(0, 3)}/`;
    let maxNum = 100;
    for (const v of state.vouchers || []) {
      const m = String(v.voucherNo || "").match(/(\d+)$/);
      if (m) {
        const n = Number(m[1]);
        if (Number.isFinite(n) && n > maxNum && n < 9999999) maxNum = n;
      }
    }
    return `${prefix}${Math.max(maxNum + 1, state.vouchers.length + 101)}`;
  }

  function buildLocalPrintablePayload(v) {
    if (!v) return null;
    const ledMap = Object.fromEntries((state.ledgers || []).map((l) => [l.name, l]));
    const partyEntry = (v.entries || []).find((e) => ledMap[e.ledgerName] && ["Sundry Debtors", "Sundry Creditors"].includes(ledMap[e.ledgerName].parentGroup)) || (v.entries || [])[0] || {};
    const partyName = v.partyName || partyEntry.ledgerName || "Customer";
    const partyGstin = v.partyGstin || (ledMap[partyName] && ledMap[partyName].gstin) || "";
    const totalPaise = (v.entries || []).filter((e) => e.drCr === "DR").reduce((a, e) => a + Number(e.amountPaise || 0), 0);
    let items = Array.isArray(v.itemLines) && v.itemLines.length ? v.itemLines : null;
    let totals = v.totals || null;
    if (!items) {
      let taxableP = 0; let cgstP = 0; let sgstP = 0; let igstP = 0;
      for (const e of v.entries || []) {
        const ln = String(e.ledgerName || "").toLowerCase();
        const amt = Number(e.amountPaise || 0);
        if (ln.includes("cgst")) cgstP += amt;
        else if (ln.includes("sgst")) sgstP += amt;
        else if (ln.includes("igst")) igstP += amt;
        else if (ln.includes("sales") || ln.includes("purchase")) taxableP += amt;
      }
      if (taxableP === 0) taxableP = totalPaise;
      const taxPct = taxableP > 0 ? (((cgstP + sgstP + igstP) * 100) / taxableP).toFixed(2) : "0.00";
      items = [{
        item_name: v.narration || `${v.voucherType} Supply`,
        hsn_code: "5407",
        qty: "1.00",
        unit: "Lot",
        rate: (taxableP / 100).toFixed(2),
        taxable_value: (taxableP / 100).toFixed(2),
        gst_rate: taxPct,
        cgst: (cgstP / 100).toFixed(2),
        sgst: (sgstP / 100).toFixed(2),
        igst: (igstP / 100).toFixed(2),
        line_total: (totalPaise / 100).toFixed(2),
      }];
      totals = {
        taxable_value: (taxableP / 100).toFixed(2),
        cgst: (cgstP / 100).toFixed(2),
        sgst: (sgstP / 100).toFixed(2),
        igst: (igstP / 100).toFixed(2),
        grand_total: (totalPaise / 100).toFixed(2),
        amount_in_words: `INR ${Math.round(totalPaise / 100).toLocaleString("en-IN")} Only (Offline Print)`,
      };
    } else if (!totals.amount_in_words) {
      totals = { ...totals, amount_in_words: `INR ${Math.round(Number(totals.grand_total || 0)).toLocaleString("en-IN")} Only (Offline Print)` };
    }
    const partyPhone = (ledMap[partyName] && ledMap[partyName].phone) || "";
    const upiVpa = state.company.upiVpa || (state.license && state.license.upi_vpa) || "";
    const bankDetails = state.company.bankDetails || (state.license && state.license.bank_details) || {};
    const upiUri = upiVpa ? `upi://pay?pa=${encodeURIComponent(upiVpa)}&pn=${encodeURIComponent((state.company.name || "Merchant").slice(0, 35))}&am=${Number(totals.grand_total || 0).toFixed(2)}&cu=INR&tn=${encodeURIComponent(`Inv ${v.voucherNo}`)}` : "";
    const docTitles = { SALES: "TAX INVOICE", PURCHASE: "PURCHASE BILL", CREDIT_NOTE: "CREDIT NOTE (GST RETURN)", DEBIT_NOTE: "DEBIT NOTE" };
    return {
      document_title: docTitles[v.voucherType] || `${v.voucherType} VOUCHER`,
      voucher_id: v.id,
      voucher_no: v.voucherNo,
      voucher_date: v.date,
      seller: {
        name: state.company.name,
        gstin: state.company.gstin,
        state_code: state.company.stateCode,
        upi_vpa: upiVpa,
        bank_details: bankDetails,
        address: bankDetails.address || "",
        phone: bankDetails.phone || "",
        email: bankDetails.email || "",
        terms: bankDetails.terms || "",
        invoice_theme: bankDetails.invoice_theme || "classic",
        logo_data_url: bankDetails.logo_data_url || "",
        signature_data_url: bankDetails.signature_data_url || "",
      },
      buyer: { name: partyName, gstin: partyGstin, phone: partyPhone },
      einvoice: null,
      items,
      totals,
      upi_uri: upiUri,
    };
  }

  window.submitItemInvoiceForm = async function (event) {
    event.preventDefault();
    const partyName = document.getElementById("ivPartyLedger").value;
    const invDate = document.getElementById("ivDate").value || isoToday();
    const invType = ITEMIZED_TYPES.includes(currentVoucherType) ? currentVoucherType : "SALES";
    const collectNow = Boolean(document.getElementById("ivCollectNow")?.checked);
    const collectAcct = document.getElementById("ivCollectAccount")?.value || "Cash";
    try {
      const res = await apiFetch(`/accounting/companies/${state.company.id}/invoices/itemized`, {
        method: "POST",
        body: JSON.stringify({
          voucher_type: invType,
          party_name: partyName,
          voucher_no: document.getElementById("ivNo").value.trim(),
          voucher_date: invDate,
          party_gstin: document.getElementById("ivPartyGstin").value.trim().toUpperCase(),
          narration: document.getElementById("ivNarration").value.trim(),
          extra_charges: Math.max(0, Number(document.getElementById("ivExtraCharges")?.value || 0)),
          extra_charges_label: (document.getElementById("ivExtraLabel")?.value || "Shipping & Packing Charges").trim(),
          auto_round_off: Boolean(document.getElementById("ivAutoRoundOff")?.checked),
          items: itemInvoiceDrafts,
        }),
      });
      const collectAmt = Number(document.getElementById("ivCollectAmount")?.value || res.total_amount || 0);
      if (collectNow && collectAmt > 0 && ["SALES", "PURCHASE"].includes(invType)) {
        const settleType = invType === "SALES" ? "RECEIPT" : "PAYMENT";
        const settleEntries = invType === "SALES"
          ? [{ ledger_name: collectAcct, dr_cr: "DR", amount: collectAmt, bill_ref: "" }, { ledger_name: partyName, dr_cr: "CR", amount: collectAmt, bill_ref: res.voucher_no }]
          : [{ ledger_name: partyName, dr_cr: "DR", amount: collectAmt, bill_ref: res.voucher_no }, { ledger_name: collectAcct, dr_cr: "CR", amount: collectAmt, bill_ref: "" }];
        try {
          await apiFetch(`/accounting/companies/${state.company.id}/vouchers`, {
            method: "POST",
            body: JSON.stringify({
              voucher_type: settleType,
              voucher_no: generateNextVoucherNumber(settleType),
              voucher_date: invDate,
              narration: `Immediate ${settleType.toLowerCase()} against ${res.voucher_no}`,
              entries: settleEntries,
            }),
          });
        } catch (_sErr) {}
      }
      if (!res.queued_offline) {
        await window.syncWithBackend();
      } else {
        document.getElementById("ivNo").value = generateNextVoucherNumber(res.voucher_type || currentVoucherType);
        resetItemInvoiceRows();
      }
      if (document.getElementById("ivCollectNow")) {
        document.getElementById("ivCollectNow").checked = false;
        window.toggleIvCollectNow();
      }
      const fb = document.getElementById("ivFeedback");
      fb.className = "notice notice-success";
      fb.classList.remove("hidden");
      const billTotalDisplay = res.grand_total || res.total_amount;
      const statusLead = res.queued_offline
        ? `Saved OFFLINE ${escapeHtml(res.voucher_type)} <strong>${escapeHtml(res.voucher_no)}</strong> (₹${escapeHtml(billTotalDisplay)}) — Queued for Cloud Sync`
        : `Saved ${escapeHtml(res.voucher_type)} <strong>${escapeHtml(res.voucher_no)}</strong> (₹${escapeHtml(billTotalDisplay)})${collectNow ? ` + ${invType === "SALES" ? "Receipt" : "Payment"} posted` : ""}`;
      fb.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;"><span>${statusLead}</span><div style="display:flex;gap:6px;"><button type="button" onclick="openTaxInvoiceById('${escapeHtml(res.voucher_id)}')" class="btn btn-primary btn-sm">A4 Tax Invoice PDF</button><button type="button" onclick="openThermalReceiptById('${escapeHtml(res.voucher_id)}')" class="btn btn-sm">80mm Thermal POS</button></div></div>`;
      window.BooksToast?.success(`Invoice ${res.voucher_no} saved (${formatINR(toPaise(billTotalDisplay))})`);
      if (res.queued_offline && res.localVoucher) {
        const localDto = buildLocalPrintablePayload(res.localVoucher);
        if (localDto) window.BooksPrint.openTaxInvoiceModal(localDto);
      } else {
        await window.openTaxInvoiceById(res.voucher_id);
      }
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
    const vNoDefault = generateNextVoucherNumber(vtype);
    document.getElementById("vchNo").value = vNoDefault;
    document.getElementById("ivNo").value = vNoDefault;
    document.getElementById("ivDate").value = isoToday();
    const isItemCapable = ITEMIZED_TYPES.includes(vtype);
    document.getElementById("quickGstBox").style.display = isItemCapable ? "grid" : "none";
    document.getElementById("modeItemBtn").style.display = isItemCapable ? "inline-flex" : "none";

    const firstLedger = (state.ledgers[0] && state.ledgers[0].name) || "Cash";
    const bankLedger = (state.ledgers.find((l) => l.parentGroup === "Bank Accounts") || state.ledgers[0] || { name: "HDFC Bank Current A/c" }).name;
    const debtor = (state.ledgers.find((l) => l.parentGroup === "Sundry Debtors") || { name: firstLedger }).name;
    const creditor = (state.ledgers.find((l) => l.parentGroup === "Sundry Creditors") || { name: firstLedger }).name;

    if (vtype === "SALES") {
      voucherLineDrafts = [{ drCr: "DR", ledgerName: debtor, billRef: vNoDefault, amountPaise: 1050000 }, { drCr: "CR", ledgerName: "Sales GST", billRef: "", amountPaise: 1000000 }, { drCr: "CR", ledgerName: "CGST Output", billRef: "", amountPaise: 25000 }, { drCr: "CR", ledgerName: "SGST Output", billRef: "", amountPaise: 25000 }];
    } else if (vtype === "CREDIT_NOTE") {
      voucherLineDrafts = [{ drCr: "DR", ledgerName: "Sales GST", billRef: "", amountPaise: 1000000 }, { drCr: "DR", ledgerName: "CGST Output", billRef: "", amountPaise: 25000 }, { drCr: "DR", ledgerName: "SGST Output", billRef: "", amountPaise: 25000 }, { drCr: "CR", ledgerName: debtor, billRef: vNoDefault, amountPaise: 1050000 }];
    } else if (vtype === "PURCHASE") {
      voucherLineDrafts = [{ drCr: "DR", ledgerName: "Purchase GST", billRef: "", amountPaise: 1000000 }, { drCr: "DR", ledgerName: "CGST Input", billRef: "", amountPaise: 25000 }, { drCr: "DR", ledgerName: "SGST Input", billRef: "", amountPaise: 25000 }, { drCr: "CR", ledgerName: creditor, billRef: vNoDefault, amountPaise: 1050000 }];
    } else if (vtype === "DEBIT_NOTE") {
      voucherLineDrafts = [{ drCr: "DR", ledgerName: creditor, billRef: vNoDefault, amountPaise: 1050000 }, { drCr: "CR", ledgerName: "Purchase GST", billRef: "", amountPaise: 1000000 }, { drCr: "CR", ledgerName: "CGST Input", billRef: "", amountPaise: 25000 }, { drCr: "CR", ledgerName: "SGST Input", billRef: "", amountPaise: 25000 }];
    } else if (vtype === "RECEIPT") {
      voucherLineDrafts = [{ drCr: "DR", ledgerName: bankLedger, billRef: "", amountPaise: 2500000 }, { drCr: "CR", ledgerName: debtor, billRef: "", amountPaise: 2500000 }];
    } else if (vtype === "PAYMENT") {
      voucherLineDrafts = [{ drCr: "DR", ledgerName: creditor, billRef: "", amountPaise: 2500000 }, { drCr: "CR", ledgerName: bankLedger, billRef: "", amountPaise: 2500000 }];
    } else {
      voucherLineDrafts = [{ drCr: "DR", ledgerName: bankLedger, billRef: "", amountPaise: 1000000 }, { drCr: "CR", ledgerName: firstLedger, billRef: "", amountPaise: 1000000 }];
    }
    window.setBillingEntryMode(isItemCapable ? billingEntryMode : "ledger");
    renderVoucherLines();
    resetItemInvoiceRows();
    updateVoucherBalanceHints();
    renderRightFKeyRail();
  }

  window.onVoucherPartyChanged = function () {
    const led = state.ledgers.find((l) => l.name === document.getElementById("vchPartyLedger").value);
    if (led && led.gstin && led.gstin.length >= 2) { document.getElementById("quickPartyState").value = led.gstin.slice(0, 2); window.recalcQuickGst(); }
    updateVoucherBalanceHints();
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
      const ccVal = (document.getElementById("vchCostCentre")?.value || "").trim();
      const totalV = Number((dr / 100).toFixed(2));
      const res = await apiFetch(`/accounting/companies/${state.company.id}/vouchers/pro`, {
        method: "POST",
        body: JSON.stringify({
          voucher_type: currentVoucherType,
          voucher_no: document.getElementById("vchNo").value.trim() || "VCH-01",
          voucher_date: document.getElementById("vchDate").value || isoToday(),
          narration: document.getElementById("vchNarration").value.trim() || `${currentVoucherType} entry`,
          is_pdc: document.getElementById("vchIsPdc").checked,
          pdc_date: document.getElementById("vchPdcDate")?.value || "",
          is_optional: Boolean(document.getElementById("vchOptOptional")?.checked),
          is_memorandum: Boolean(document.getElementById("vchOptMemo")?.checked),
          is_reversing: Boolean(document.getElementById("vchOptReversing")?.checked),
          is_rcm: Boolean(document.getElementById("vchOptRcm")?.checked),
          currency_code: (document.getElementById("vchCurrencyCode")?.value || "INR").trim().toUpperCase(),
          exchange_rate: Number(document.getElementById("vchExchangeRate")?.value || 1),
          cost_allocations: ccVal ? [{ ledger_name: voucherLineDrafts[0].ledgerName, category_name: "Departments", centre_name: ccVal, dr_cr: voucherLineDrafts[0].drCr, amount: totalV }] : null,
          entries: voucherLineDrafts.map((l) => ({ ledger_name: l.ledgerName, dr_cr: l.drCr, amount: Number((l.amountPaise / 100).toFixed(2)), bill_ref: l.billRef || "" })),
        }),
      });
      if (!res.queued_offline) await window.syncWithBackend();
      const fb = document.getElementById("voucherFormFeedback");
      fb.className = "notice notice-success";
      fb.classList.remove("hidden");
      if (res.queued_offline) {
        fb.textContent = `Queued OFFLINE ${res.voucher_no} (${formatINR(dr)}) — saved locally and will auto-sync when online.`;
      } else {
        fb.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;"><span>Posted ${escapeHtml(res.voucher_no)} (${formatINR(dr)}).</span><button type="button" onclick="openTaxInvoiceById('${escapeHtml(res.voucher_id)}')" class="btn btn-primary btn-sm">Print PDF</button></div>`;
      }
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
          const added = { name: e.ledgerName, parentGroup: grp, nature: GROUP_NATURE[grp], gstin: "", msmeCategory: "NONE", openingPaise: 0, openingDrCr: "DR" };
          state.ledgers.push(added);
          state._ledgerMap?.set?.(added.name, added);
          state._ledgerEpoch = (state._ledgerEpoch || 0) + 1;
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
  async function loadPrintableDtoWithOfflineFallback(voucherId) {
    const cached = (state.vouchers || []).find((v) => v.id === voucherId);
    if (cached && cached.status === "QUEUED_OFFLINE") {
      return buildLocalPrintablePayload(cached);
    }
    try {
      return await apiFetch(`/accounting/companies/${state.company.id}/vouchers/${encodeURIComponent(voucherId)}/print`);
    } catch (err) {
      if (cached) return buildLocalPrintablePayload(cached);
      throw err;
    }
  }
  window.openTaxInvoiceById = async function (voucherId) {
    try {
      const dto = await loadPrintableDtoWithOfflineFallback(voucherId);
      if (dto) window.BooksPrint.openTaxInvoiceModal(dto);
    } catch (err) { window.BooksToast?.error(String(err.message || err)); }
  };
  window.openThermalReceiptById = async function (voucherId) {
    try {
      const dto = await loadPrintableDtoWithOfflineFallback(voucherId);
      if (dto) window.BooksPrint.openThermalReceiptModal(dto, 80);
    } catch (err) { window.BooksToast?.error(String(err.message || err)); }
  };

  // Slide-Over Detail Drawers & 1-Click Bill Settlement (Agst Ref)
  window.openBillSettleModal = function (voucherId) {
    const v = (state.vouchers || []).find((x) => x.id === voucherId);
    if (!v) return;
    const settlements = computeVoucherSettlements();
    const { pendingPaise } = getVoucherBillPendingPaise(v, settlements);
    const party = extractVoucherParty(v);
    const isReceivable = v.voucherType === "SALES";
    const payAccts = state.ledgers.filter((l) => ["Cash-in-Hand", "Bank Accounts", "Bank OD A/c"].includes(l.parentGroup));
    const acctOpts = (payAccts.length ? payAccts : state.ledgers).map((l) => l.name);
    window.BooksUI.openActionModal({
      title: isReceivable ? `Collect Payment (${v.voucherNo})` : `Pay Supplier (${v.voucherNo})`,
      subtitle: `${party} · Outstanding Agst Ref: ${formatINR(pendingPaise)}`,
      submitLabel: isReceivable ? "Post Receipt (F6)" : "Post Payment (F5)",
      fields: [
        { name: "account", label: isReceivable ? "Deposit Into Bank / Cash" : "Pay From Bank / Cash", type: "select", options: acctOpts, value: acctOpts[0] || "Cash", required: true },
        { name: "amount", label: "Amount (₹)", type: "number", step: "0.01", value: (pendingPaise / 100).toFixed(2), required: true },
        { name: "date", label: "Settlement Date", type: "date", value: isoToday(), required: true },
        { name: "note", label: "UTR / Cheque Reference", type: "text", value: `${isReceivable ? "Receipt" : "Payment"} against ${v.voucherNo}`, placeholder: "Optional ref" },
      ],
      async onSubmit(vals) {
        const amt = Number(vals.amount || 0);
        if (amt <= 0) throw new Error("Amount must be greater than 0");
        const vType = isReceivable ? "RECEIPT" : "PAYMENT";
        const vNo = generateNextVoucherNumber(vType);
        const entries = isReceivable
          ? [{ ledger_name: vals.account, dr_cr: "DR", amount: amt, bill_ref: "" }, { ledger_name: party, dr_cr: "CR", amount: amt, bill_ref: v.voucherNo }]
          : [{ ledger_name: party, dr_cr: "DR", amount: amt, bill_ref: v.voucherNo }, { ledger_name: vals.account, dr_cr: "CR", amount: amt, bill_ref: "" }];
        await apiFetch(`/accounting/companies/${state.company.id}/vouchers`, {
          method: "POST",
          body: JSON.stringify({ voucher_type: vType, voucher_no: vNo, voucher_date: vals.date || isoToday(), narration: vals.note || "", entries }),
        });
        document.getElementById("detailDrawerDialog")?.close();
        await window.syncWithBackend();
        window.BooksToast?.success(`Settled ₹${amt.toLocaleString("en-IN")} against ${v.voucherNo}`);
      },
    });
  };

  const drawerStack = [];
  let activeDrawerView = null;

  function syncDrawerBackBtn() {
    document.getElementById("drawerBackBtn")?.classList.toggle("hidden", drawerStack.length === 0);
  }

  window.popDrawerBack = function () {
    const prev = drawerStack.pop();
    syncDrawerBackBtn();
    if (!prev) return;
    if (prev.kind === "voucher") window.openVoucherDrawer(prev.id, false);
    else if (prev.kind === "ledger") window.openLedgerDrawer(prev.name, prev.month || "", false);
    else if (prev.kind === "stock") window.openStockDrawer(prev.name, false);
  };

  window.openVoucherDrawer = function (voucherId, recordHistory = true) {
    const v = (state.vouchers || []).find((x) => x.id === voucherId);
    const dlg = document.getElementById("detailDrawerDialog");
    if (!v || !dlg) return;
    if (!dlg.open) { drawerStack.length = 0; activeDrawerView = null; }
    else if (recordHistory && activeDrawerView) drawerStack.push(activeDrawerView);
    activeDrawerView = { kind: "voucher", id: voucherId };
    syncDrawerBackBtn();
    const settlements = computeVoucherSettlements();
    const { totalPaise, settledPaise, pendingPaise } = getVoucherBillPendingPaise(v, settlements);
    const party = extractVoucherParty(v);
    const einv = (state.einvoices || []).find((e) => e.doc_no === v.voucherNo);
    const canEdit = v.status !== "CANCELLED" && v.status !== "QUEUED_OFFLINE";
    const canSettle = ["SALES", "PURCHASE"].includes(v.voucherType) && pendingPaise > 0 && v.status !== "CANCELLED";

    document.getElementById("drawerHeading").textContent = `${v.voucherType} · ${v.voucherNo}`;
    document.getElementById("drawerSubheading").textContent = `${v.date} · ${party} · Status: ${v.status}`;
    document.getElementById("drawerBody").innerHTML = `
      <div style="display:flex;flex-direction:column;gap:14px;">
        <div class="kpi-grid">
          <div class="kpi-card kpi-brand"><div class="kpi-label">Voucher Total</div><div class="kpi-value num">${formatINR(totalPaise)}</div></div>
          <div class="kpi-card ${pendingPaise > 0 && ["SALES", "PURCHASE"].includes(v.voucherType) ? "kpi-warning" : "kpi-success"}"><div class="kpi-label">Settlement Status</div><div class="kpi-value num">${["SALES", "PURCHASE"].includes(v.voucherType) ? (pendingPaise <= 0 ? "PAID" : formatINR(pendingPaise) + " Due") : escapeHtml(v.status)}</div><div class="kpi-meta">${settledPaise > 0 ? `Settled: ${formatINR(settledPaise)}` : escapeHtml(party)}</div></div>
        </div>
        ${einv ? `<div class="notice notice-info num"><strong>IRN:</strong> ${escapeHtml(einv.irn)} ${einv.ewb_no ? `· <strong>EWB:</strong> ${escapeHtml(einv.ewb_no)}` : ""}</div>` : ""}
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Dr/Cr</th><th>Ledger Account</th><th>Bill Ref</th><th class="text-right">Amount</th></tr></thead>
            <tbody>${(v.entries || []).map((e) => `<tr class="clickable-row" onclick="openLedgerDrawer('${escapeHtml(e.ledgerName)}')"><td><span class="badge ${e.drCr === "DR" ? "badge-info" : "badge-neutral"}">${escapeHtml(e.drCr)}</span></td><td style="font-weight:600;">${escapeHtml(e.ledgerName)}</td><td class="num">${escapeHtml(e.billRef || "—")}</td><td class="num text-right">${formatINR(e.amountPaise)}</td></tr>`).join("")}</tbody>
          </table>
        </div>
        <div class="notice" style="font-size:12px;"><strong>Narration:</strong> ${escapeHtml(v.narration || "None recorded")}</div>
      </div>
    `;
    const safeId = escapeHtml(v.id);
    document.getElementById("drawerFooter").innerHTML = `
      ${canSettle ? `<button type="button" onclick="openBillSettleModal('${safeId}')" class="btn btn-success btn-sm">${v.voucherType === "SALES" ? "Collect Payment (Agst Ref)" : "Pay Supplier (Agst Ref)"}</button>` : ""}
      <button type="button" onclick="openTaxInvoiceById('${safeId}')" class="btn btn-primary btn-sm">A4 Invoice PDF</button>
      ${["SALES", "CREDIT_NOTE", "PURCHASE", "DEBIT_NOTE"].includes(v.voucherType) ? `<button type="button" onclick="openThermalReceiptById('${safeId}')" class="btn btn-sm">80mm POS</button>` : ""}
      ${v.status !== "QUEUED_OFFLINE" ? `<button type="button" onclick="BooksTallyPro && BooksTallyPro.shareWhatsApp('INVOICE','${safeId}')" class="btn btn-sm">WhatsApp</button>` : ""}
      ${canEdit ? `<button type="button" onclick="document.getElementById('detailDrawerDialog').close(); BooksTallyPro && BooksTallyPro.openAlterModal('${safeId}')" class="btn btn-sm">Alter (11g)</button>` : ""}
      ${canEdit ? `<button type="button" onclick="document.getElementById('detailDrawerDialog').close(); BooksTallyPro && BooksTallyPro.cancelVoucher('${safeId}')" class="btn btn-sm" style="color:var(--danger);border-color:var(--danger);">Cancel (11g)</button>` : ""}
    `;
    if (!dlg.open) dlg.showModal();
  };

  window.openLedgerDrawer = function (ledgerName, filterMonthYm = "", recordHistory = true) {
    const dlg = document.getElementById("detailDrawerDialog");
    if (!dlg) return;
    if (!dlg.open) { drawerStack.length = 0; activeDrawerView = null; }
    else if (recordHistory && activeDrawerView && activeDrawerView.name !== ledgerName) drawerStack.push(activeDrawerView);
    activeDrawerView = { kind: "ledger", name: ledgerName, month: filterMonthYm };
    syncDrawerBackBtn();
    const led = (state.ledgers || []).find((l) => l.name === ledgerName) || { name: ledgerName, parentGroup: "Ledger", gstin: "", msmeCategory: "NONE", openingPaise: 0, openingDrCr: "DR" };
    const tbRow = computeTrialBalance().rows.find((r) => r.ledgerName === ledgerName) || { closeDr: 0, closeCr: 0 };
    const allTxns = (state.vouchers || []).filter((v) => v.status !== "CANCELLED" && (v.entries || []).some((e) => e.ledgerName === ledgerName));
    const txns = filterMonthYm ? allTxns.filter((v) => String(v.date || "").slice(0, 7) === filterMonthYm) : allTxns.slice(0, 20);

    // Compute Monthly Summary (Tally 4-level Drilldown: Ledger -> Monthly Summary -> Vouchers)
    const months = {};
    for (const v of allTxns) {
      const ym = String(v.date || isoToday()).slice(0, 7);
      if (!/^\d{4}-\d{2}$/.test(ym)) continue;
      if (!months[ym]) months[ym] = { dr: 0, cr: 0, cnt: 0 };
      for (const e of v.entries || []) {
        if (e.ledgerName !== ledgerName) continue;
        if (e.drCr === "DR") months[ym].dr += Number(e.amountPaise || 0);
        else months[ym].cr += Number(e.amountPaise || 0);
      }
      months[ym].cnt++;
    }
    const mKeys = Object.keys(months).sort();
    const maxM = Math.max(100, ...mKeys.map((k) => Math.max(months[k].dr, months[k].cr)));
    const monthBarsSvg = mKeys.length
      ? `<svg viewBox="0 0 460 76" style="width:100%;height:auto;background:var(--bg-subtle);border:1px solid var(--border);border-radius:8px;padding:6px;">
          ${mKeys.slice(-8).map((ym, i) => {
            const x = 14 + i * 54;
            const dH = Math.max(2, (months[ym].dr / maxM) * 44);
            const cH = Math.max(2, (months[ym].cr / maxM) * 44);
            return `<g style="cursor:pointer;" onclick="openLedgerDrawer('${escapeHtml(ledgerName)}','${ym}')">
              <rect x="${x}" y="${52 - dH}" width="16" height="${dH}" rx="2" fill="var(--brand)"><title>${ym} Debit: ${formatINR(months[ym].dr)}</title></rect>
              <rect x="${x + 19}" y="${52 - cH}" width="16" height="${cH}" rx="2" fill="var(--success)"><title>${ym} Credit: ${formatINR(months[ym].cr)}</title></rect>
              <text x="${x + 17}" y="68" text-anchor="middle" font-size="9.5" font-weight="${filterMonthYm === ym ? "700" : "500"}" fill="${filterMonthYm === ym ? "var(--brand)" : "var(--text-muted)"}">${ym.slice(2)}</text>
            </g>`;
          }).join("")}
        </svg>`
      : "";
    const monthRowsHtml = mKeys.map((ym) => `<tr class="clickable-row" onclick="openLedgerDrawer('${escapeHtml(ledgerName)}','${filterMonthYm === ym ? "" : ym}')"><td class="num" style="font-weight:${filterMonthYm === ym ? "700" : "500"};">${escapeHtml(ym)} (${months[ym].cnt})</td><td class="num text-right">${formatINR(months[ym].dr)}</td><td class="num text-right">${formatINR(months[ym].cr)}</td></tr>`).join("");

    document.getElementById("drawerHeading").textContent = led.name;
    document.getElementById("drawerSubheading").textContent = `${led.parentGroup}${led.gstin ? ` · GSTIN ${led.gstin}` : ""}${led.phone ? ` · Ph ${led.phone}` : ""}${led.msmeCategory && led.msmeCategory !== "NONE" ? ` · MSME ${led.msmeCategory}` : ""}${filterMonthYm ? ` · Filtered: ${filterMonthYm}` : ""}`;
    document.getElementById("drawerBody").innerHTML = `
      <div style="display:flex;flex-direction:column;gap:12px;">
        <div class="kpi-grid">
          <div class="kpi-card"><div class="kpi-label">Opening Balance</div><div class="kpi-value num">${formatINR(led.openingPaise)} ${escapeHtml(led.openingDrCr)}</div></div>
          <div class="kpi-card kpi-brand"><div class="kpi-label">Closing Balance</div><div class="kpi-value num">${tbRow.closeDr > 0 ? `${formatINR(tbRow.closeDr)} Dr` : `${formatINR(tbRow.closeCr)} Cr`}</div></div>
        </div>
        ${mKeys.length ? `<div><div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;"><strong style="font-size:11.5px;">Monthly Summary (Click bar/month to filter)</strong>${filterMonthYm ? `<button type="button" onclick="openLedgerDrawer('${escapeHtml(ledgerName)}','')" class="btn btn-xs">All Months</button>` : ""}</div>${monthBarsSvg}<div class="table-wrap" style="margin-top:8px;max-height:145px;"><table class="data-table"><thead><tr><th>Month (Txns)</th><th class="text-right">Debit</th><th class="text-right">Credit</th></tr></thead><tbody>${monthRowsHtml}</tbody></table></div></div>` : ""}
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Date</th><th>Type</th><th>Voucher No</th><th class="text-right">Dr / Cr</th></tr></thead>
            <tbody>${txns.length ? txns.map((v) => {
              const leg = (v.entries || []).find((e) => e.ledgerName === ledgerName) || {};
              return `<tr class="clickable-row" onclick="openVoucherDrawer('${escapeHtml(v.id)}')"><td class="num">${escapeHtml(v.date)}</td><td>${escapeHtml(v.voucherType)}</td><td class="num" style="font-weight:600;">${escapeHtml(v.voucherNo)}</td><td class="num text-right">${formatINR(leg.amountPaise || 0)} ${escapeHtml(leg.drCr || "")}</td></tr>`;
            }).join("") : '<tr><td colspan="4" class="text-center" style="padding:16px;color:var(--text-muted);">No posted transactions in this period.</td></tr>'}</tbody>
          </table>
        </div>
      </div>
    `;
    document.getElementById("drawerFooter").innerHTML = `
      <button type="button" onclick="document.getElementById('detailDrawerDialog').close(); openMasterModal('${escapeHtml(led.name)}')" class="btn btn-sm">Edit Party Details</button>
      <button type="button" onclick="document.getElementById('detailDrawerDialog').close(); switchView('parties'); const s=document.getElementById('stmtPartySelect'); if(s){s.value='${escapeHtml(led.name)}'; loadPartyStatementUI();}" class="btn btn-primary btn-sm">Open Full Khata</button>
      <button type="button" onclick="BooksTallyPro && BooksTallyPro.shareWhatsApp('KHATA','${escapeHtml(led.name)}')" class="btn btn-success btn-sm">WhatsApp Khata</button>
    `;
    if (!dlg.open) dlg.showModal();
  };

  window.openStockDrawer = function (itemName, recordHistory = true) {
    const stockList = state.stockItems || [];
    const idx = stockList.findIndex((s) => s.name === itemName);
    const it = idx >= 0 ? stockList[idx] : null;
    const dlg = document.getElementById("detailDrawerDialog");
    if (!it || !dlg) return;
    if (!dlg.open) { drawerStack.length = 0; activeDrawerView = null; }
    else if (recordHistory && activeDrawerView) drawerStack.push(activeDrawerView);
    activeDrawerView = { kind: "stock", name: itemName };
    syncDrawerBackBtn();
    const sell = Number(it.selling_rate || 0);
    const buy = Number(it.purchase_rate || 0);
    const margin = sell > 0 ? (((sell - buy) / sell) * 100).toFixed(1) : "0.0";
    const bcCode = window.BooksBarcode ? window.BooksBarcode.deriveItemBarcodeCode(it, idx + 1) : (it.barcode || it.name);
    const bcSvg = window.BooksBarcode ? window.BooksBarcode.renderBarcodeSvg(bcCode, { heightPx: 46 }) : "";
    document.getElementById("drawerHeading").textContent = it.name;
    document.getElementById("drawerSubheading").textContent = `HSN ${it.hsn_code || "—"} · GST ${it.gst_rate}% · ${it.barcode ? `SKU ${it.barcode}` : `Auto Code ${bcCode}`}`;
    document.getElementById("drawerBody").innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card kpi-success"><div class="kpi-label">Closing Stock</div><div class="kpi-value num">${escapeHtml(it.closing_qty ?? it.opening_qty)} ${escapeHtml(it.base_unit)}</div><div class="kpi-meta">Opening: ${escapeHtml(it.opening_qty)}</div></div>
        <div class="kpi-card kpi-brand"><div class="kpi-label">Sale / Cost Rate</div><div class="kpi-value num">₹${sell.toFixed(2)}</div><div class="kpi-meta">Purchase: ₹${buy.toFixed(2)} · Margin ${margin}%</div></div>
      </div>
      ${bcSvg ? `
        <div class="barcode-preview-card">
          <div class="barcode-preview-meta">
            <strong>Code 128B Retail Barcode Label Preview</strong>
            <span class="num">${escapeHtml(it.barcode ? "Saved SKU" : "Auto SKU")}</span>
          </div>
          <div>${bcSvg}</div>
          <div class="barcode-preview-meta num" style="font-weight:700;">
            <span>${escapeHtml(bcCode)}</span>
            <span>MRP ₹${sell.toFixed(2)} / ${escapeHtml(it.base_unit || "Pcs")}</span>
          </div>
        </div>
      ` : ""}
    `;
    document.getElementById("drawerFooter").innerHTML = `
      <button type="button" onclick="editStockItemFromDrawer('${escapeHtml(it.name)}')" class="btn btn-sm">Edit Rate / Barcode</button>
      <button type="button" onclick="document.getElementById('detailDrawerDialog').close(); openBarcodePrintModal('${escapeHtml(it.name)}')" class="btn btn-sm">Print Barcode Labels</button>
      <button type="button" onclick="document.getElementById('detailDrawerDialog').close(); switchView('voucher'); setVoucherType('SALES'); setBillingEntryMode('item'); window.__books.pickStockItem(0,'${escapeHtml(it.name)}');" class="btn btn-primary btn-sm">+ Bill This Item Now</button>
    `;
    if (!dlg.open) dlg.showModal();
  };

  window.editStockItemFromDrawer = function (itemName) {
    const it = (state.stockItems || []).find((s) => s.name === itemName);
    document.getElementById("detailDrawerDialog")?.close();
    if (!it) return;
    switchView("stock");
    const disc = document.getElementById("stockFormDisclosure");
    if (disc) disc.open = true;
    const title = document.getElementById("stockFormDisclosureTitle");
    if (title) title.textContent = `Editing Stock Item: ${it.name}`;
    document.getElementById("stName").value = it.name || "";
    if (document.getElementById("stBarcode")) document.getElementById("stBarcode").value = it.barcode || "";
    document.getElementById("stHsn").value = it.hsn_code || "";
    document.getElementById("stUnit").value = it.base_unit || "Nos";
    document.getElementById("stGst").value = String(Math.round(Number(it.gst_rate ?? 5)));
    document.getElementById("stSellRate").value = Number(it.selling_rate || 0).toFixed(2);
    document.getElementById("stBuyRate").value = Number(it.purchase_rate || 0).toFixed(2);
    document.getElementById("stOpenQty").value = Number(it.opening_qty ?? 0);
    document.getElementById("stSellRate")?.focus();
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
  let brandLogoDataUrl = "";
  let brandSignDataUrl = "";

  function refreshBrandImagePreviews() {
    const lp = document.getElementById("cfgLogoPreview");
    if (lp) {
      lp.src = brandLogoDataUrl || "";
      lp.style.display = brandLogoDataUrl ? "block" : "none";
    }
    const sp = document.getElementById("cfgSignPreview");
    if (sp) {
      sp.src = brandSignDataUrl || "";
      sp.style.display = brandSignDataUrl ? "block" : "none";
    }
  }

  window.handleBrandImageUpload = function (event, kind) {
    const file = event?.target?.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      const img = new Image();
      img.onload = () => {
        const maxW = kind === "logo" ? 200 : 220;
        const maxH = kind === "logo" ? 100 : 84;
        const scale = Math.min(1, maxW / (img.width || maxW), maxH / (img.height || maxH));
        const w = Math.max(20, Math.round((img.width || maxW) * scale));
        const h = Math.max(16, Math.round((img.height || maxH) * scale));
        const cvs = document.createElement("canvas");
        cvs.width = w; cvs.height = h;
        const ctx = cvs.getContext("2d");
        if (ctx) {
          ctx.drawImage(img, 0, 0, w, h);
          const dataUrl = cvs.toDataURL("image/png");
          if (kind === "logo") brandLogoDataUrl = dataUrl;
          else brandSignDataUrl = dataUrl;
          refreshBrandImagePreviews();
          window.BooksToast?.show(`${kind === "logo" ? "Logo" : "Signature"} loaded — click Save Company Branding to apply on invoices.`, "info", { durationMs: 2600 });
        }
      };
      img.src = String(reader.result || "");
    };
    reader.readAsDataURL(file);
  };

  window.clearBrandImage = function (kind) {
    if (kind === "logo") brandLogoDataUrl = "";
    else brandSignDataUrl = "";
    refreshBrandImagePreviews();
  };

  function populateSettingsForm() {
    const lic = state.license || {}; const bank = lic.bank_details || {};
    document.getElementById("cfgBizName").value = state.company.name || "";
    document.getElementById("cfgGstin").value = state.company.gstin || "";
    document.getElementById("cfgInvPrefix").value = lic.invoice_prefix || "INV/26-27/";
    document.getElementById("cfgUpiVpa").value = lic.upi_vpa || "";
    if (document.getElementById("cfgPhone")) document.getElementById("cfgPhone").value = bank.phone || "";
    if (document.getElementById("cfgEmail")) document.getElementById("cfgEmail").value = bank.email || "";
    document.getElementById("cfgBankName").value = bank.bank_name || "";
    document.getElementById("cfgBankAc").value = bank.account_no || "";
    document.getElementById("cfgBankIfsc").value = bank.ifsc || "";
    if (document.getElementById("cfgInvTheme")) document.getElementById("cfgInvTheme").value = bank.invoice_theme || "classic";
    if (document.getElementById("cfgAddress")) document.getElementById("cfgAddress").value = bank.address || "";
    if (document.getElementById("cfgTerms")) document.getElementById("cfgTerms").value = bank.terms || "1. Goods once sold will not be taken back.\n2. Subject to local jurisdiction.";
    brandLogoDataUrl = bank.logo_data_url || "";
    brandSignDataUrl = bank.signature_data_url || "";
    refreshBrandImagePreviews();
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
          bank_details: {
            bank_name: document.getElementById("cfgBankName").value.trim(),
            account_no: document.getElementById("cfgBankAc").value.trim(),
            ifsc: document.getElementById("cfgBankIfsc").value.trim().toUpperCase(),
            phone: (document.getElementById("cfgPhone")?.value || "").trim(),
            email: (document.getElementById("cfgEmail")?.value || "").trim(),
            address: (document.getElementById("cfgAddress")?.value || "").trim(),
            terms: (document.getElementById("cfgTerms")?.value || "").trim(),
            invoice_theme: document.getElementById("cfgInvTheme")?.value || "classic",
            logo_data_url: brandLogoDataUrl || "",
            signature_data_url: brandSignDataUrl || "",
          },
        }),
      });
      await window.syncWithBackend();
      showElMsg("settingsFeedback", "Business branding, address, UPI & invoice settings saved.", false);
    } catch (err) { showElMsg("settingsFeedback", String(err.message || err), true); }
  };

  window.changeWorkspacePinUI = async function (event) {
    event.preventDefault();
    if (!session || session.mode !== "tenant") {
      showElMsg("pinChangeFeedback", "Sign in with your business account first to rotate your PIN.", true);
      return;
    }
    try {
      await apiFetch(`/accounting/companies/${state.company.id}/change-pin`, {
        method: "POST",
        body: JSON.stringify({
          current_pin: document.getElementById("oldPinInput").value.trim(),
          new_pin: document.getElementById("newPinInput").value.trim(),
        }),
      });
      document.getElementById("oldPinInput").value = "";
      document.getElementById("newPinInput").value = "";
      showElMsg("pinChangeFeedback", "Security PIN updated across all company workspaces.", false);
    } catch (err) { showElMsg("pinChangeFeedback", String(err.message || err), true); }
  };

  window.openOrderReceipt = function (idx) {
    const ord = lastOrdersCache[idx];
    if (ord && window.BooksPrint && window.BooksPrint.openSubscriptionReceiptModal) {
      window.BooksPrint.openSubscriptionReceiptModal(ord, state.company);
    }
  };

  function renderBillingView() {
    const lic = state.license || {};
    const validLabel = String(lic.valid_until || "").slice(0, 4) >= "2100" ? "Lifetime Perpetual" : (lic.valid_until ? `Valid until ${escapeHtml(String(lic.valid_until).slice(0, 10))}` : "");
    document.getElementById("billingActiveCard").innerHTML = `Workspace: <strong>${escapeHtml(state.company.name)}</strong> · Plan: <strong>${escapeHtml(lic.plan_tier || "TRIAL")} (${escapeHtml(lic.license_status || "ACTIVE")})</strong> ${validLabel ? `· ${validLabel}` : ""}`;
    const cycleSuffixMap = { month: " / month", year: " / year", lifetime: " / lifetime" };
    document.getElementById("billingPlansGrid").innerHTML = ["MONTHLY", "STARTER", "GROWTH", "ENTERPRISE"].map((k) => {
      const p = plansCatalog[k] || DEFAULT_PLANS[k];
      const def = DEFAULT_PLANS[k] || {};
      const cycle = p.billing_cycle || def.billing_cycle || "year";
      const suffix = cycleSuffixMap[cycle] || " / year";
      const feats = (p.features || []).map((f) => `<li style="margin-bottom:5px;font-size:11.5px;color:var(--text-secondary);">✓ ${escapeHtml(f)}</li>`).join("");
      return `<div class="plan-card ${k === "GROWTH" ? "recommended" : ""}">
        <div>
          <span class="badge ${k === "GROWTH" ? "badge-info" : (k === "ENTERPRISE" ? "badge-success" : "badge-neutral")}" style="margin-bottom:8px;">${escapeHtml(p.badge || k)}</span>
          <div style="font-size:14.5px;font-weight:700;">${escapeHtml(p.name)}</div>
          <div class="num" style="font-size:23px;font-weight:700;margin:6px 0 12px;">₹${Number(p.annual_fee_inr).toLocaleString("en-IN")}<span style="font-size:11px;font-weight:400;color:var(--text-muted);">${suffix}</span></div>
          <ul style="list-style:none;padding:0;margin:0;">${feats}</ul>
        </div>
        <button type="button" onclick="createPlanOrderUI('${k}')" class="btn ${k === "GROWTH" || k === "ENTERPRISE" ? "btn-primary" : ""}" style="width:100%;">Upgrade &amp; Pay via UPI</button>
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
      const qrWrap = document.getElementById("orderQrWrapper");
      const safeUpiUri = String(ord.upi_uri || "").startsWith("upi://pay?") ? ord.upi_uri : "";
      const hasQr = Boolean(safeUpiUri && window.BooksQR);
      if (qrWrap) qrWrap.classList.toggle("hidden", !hasQr);
      const upiNote = rails.upi_configured
        ? `<div><strong>Pay ₹${escapeHtml(ord.amount_inr)} to UPI:</strong> <span class="num">${escapeHtml(rails.upi_vpa)}</span> (${escapeHtml(rails.upi_name || "Founder Desk")})</div>
           <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:6px;">
             ${safeUpiUri ? `<a href="${escapeHtml(safeUpiUri)}" class="btn btn-primary btn-sm">Pay ₹${escapeHtml(ord.amount_inr)} via UPI App →</a>` : ""}
             <button type="button" id="copyFounderUpiBtn" class="btn btn-sm">Copy UPI ID</button>
           </div>`
        : `<div style="color:var(--text-secondary);">Direct UPI QR activates when <code>FOUNDER_UPI_VPA</code> is set on the server. Enter your transfer UTR below for Founder Admin activation.</div>`;
      const bankNote = rails.bank_configured ? `<div style="margin-top:4px;"><strong>NEFT/IMPS:</strong> ${escapeHtml(rails.bank_name)} · A/C ${escapeHtml(rails.bank_account)} · IFSC ${escapeHtml(rails.bank_ifsc)}</div>` : "";
      document.getElementById("orderDetailsText").innerHTML = `<div style="font-weight:700;font-size:13px;">Order ${escapeHtml(ord.order_id)} — ${escapeHtml(ord.plan_tier)} (₹${escapeHtml(ord.amount_inr)})</div>${upiNote}${bankNote}`;
      const copyBtn = document.getElementById("copyFounderUpiBtn");
      if (copyBtn && rails.upi_vpa) {
        copyBtn.addEventListener("click", () => {
          if (navigator.clipboard) navigator.clipboard.writeText(String(rails.upi_vpa));
          showElMsg("billingFeedback", "Copied UPI ID to clipboard.", false);
        });
      }
      if (hasQr) {
        try { window.BooksQR.drawToCanvas(document.getElementById("orderQrCanvas"), safeUpiUri, 148); } catch (_qrErr) {}
      }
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
      lastOrdersCache = res.orders || [];
      document.getElementById("billingOrdersBody").innerHTML = lastOrdersCache.length
        ? lastOrdersCache.map((o, idx) => `<tr><td class="num">${escapeHtml(o.order_id)}</td><td>${escapeHtml(o.plan_tier)}</td><td class="num">₹${escapeHtml(o.amount_inr)}</td><td class="num">${escapeHtml(o.utr_reference || "—")}</td><td class="text-right"><div style="display:inline-flex;gap:6px;align-items:center;"><span class="badge ${o.status === "ACTIVATED" ? "badge-success" : "badge-warning"}">${escapeHtml(o.status)}</span>${o.status === "ACTIVATED" ? `<button type="button" onclick="openOrderReceipt(${idx})" class="btn btn-sm">Receipt PDF</button>` : ""}</div></td></tr>`).join("")
        : '<tr><td colspan="5" class="text-center" style="padding:14px;color:var(--text-muted);">No orders created yet.</td></tr>';
    } catch (_e) {}
  }

  window.refreshBillingStatusUI = async function () {
    await window.syncWithBackend(); await loadCompanyOrdersTable();
    showElMsg("billingFeedback", `License Status: ${state.license.plan_tier} (${state.license.license_status})`, false);
  };

  function getViralInviteUrl() {
    const raw = (document.getElementById("billingCaCode")?.value || state.license?.ca_partner_id || "").trim();
    const valid = /^[A-Za-z0-9_-]{3,48}$/.test(raw) && !/^(demo_|bk_)/i.test(raw);
    const code = valid ? raw : "founder_launch";
    const base = window.location.origin.startsWith("http") ? window.location.origin : "https://algorise-ai.com";
    return `${base}/algorise-accounting/?ref=${encodeURIComponent(code)}`;
  }
  window.copyReferralInviteLink = function () {
    const link = getViralInviteUrl();
    if (navigator.clipboard) navigator.clipboard.writeText(link);
    showElMsg("billingFeedback", `Copied invite link: ${link} (earns 25% CA/Partner lifetime rev-share on upgrades!)`, false);
  };
  window.shareReferralWhatsApp = function () {
    const link = getViralInviteUrl();
    const msg = `Switch from Tally TSS/RDP fees to Algorise BooksOS — Keep F2-F9/Alt+C shortcuts, A4 GST Invoice PDF + UPI QR, Offline App & 1-Click Tally XML Migration from ₹500/mo, ₹5,000/yr, or ₹15,000 Lifetime (₹30,000 Multi-GST). Start 7-Day Free Trial: ${link}`;
    window.open(`https://wa.me/?text=${encodeURIComponent(msg)}`, "_blank", "noopener,noreferrer");
  };

  // Migrator, Vault & Compliance Helpers
  window.loadSampleTallyXML = async function () {
    uploadedXlsxBase64 = null; uploadedFileName = "tally_sample_migration.xml";
    try {
      const [mRes, dRes] = await Promise.all([
        fetch("/algorise-accounting/samples/tally_sample_masters.xml"),
        fetch("/algorise-accounting/samples/tally_sample_daybook.xml"),
      ]);
      if (mRes.ok && dRes.ok) {
        const mTxt = await mRes.text();
        const dTxt = await dRes.text();
        const extractMsgs = (xml) => (xml.match(/<TALLYMESSAGE>[\s\S]*?<\/TALLYMESSAGE>/gi) || []).join("\n");
        const combined = `<ENVELOPE><HEADER><TALLYREQUEST>Export Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA><REQUESTDATA>\n${extractMsgs(mTxt)}\n${extractMsgs(dTxt)}\n</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>`;
        document.getElementById("tallyXmlInput").value = combined;
        showElMsg("tallyImportResult", "Loaded full 16-ledger + 3-stock-item + 7-voucher TallyPrime practice XML. Click '1. Preview Format' or '2. Import & Verify Parity'.", false);
        return;
      }
    } catch (_e) {}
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
      showElMsg("tallyImportResult", `Imported ${data.imported_ledgers} ledgers, ${data.imported_stock_items || 0} stock items & ${data.imported_vouchers} vouchers · Trial Balance Parity: ${data.trial_balance_parity.is_balanced ? "0.00 Balanced" : data.trial_balance_parity.variance}`, false);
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
  async function persistDecryptedVaultToBackend(dec) {
    if (!dec || !session || session.mode !== "tenant") {
      if (dec && dec.state) state = dec.state;
      else if (dec && dec.schema === "algorise_booksos_snapshot_v1") {
        state = normalizeBootstrap({
          company: dec.company,
          ledgers: dec.ledgers || [],
          stock_items: dec.stock_items || [],
          vouchers: dec.vouchers || [],
          einvoices: dec.einvoices || [],
        });
      }
      renderAll();
      return null;
    }
    const res = await apiFetch(`/accounting/companies/${state.company.id}/vault/restore-snapshot`, {
      method: "POST",
      body: JSON.stringify({ snapshot: dec, actor: "vault_browser_restore" }),
    });
    await window.syncWithBackend();
    return res;
  }
  window.restoreFromAlgobookFile = function (event) {
    const input = event.target;
    const file = input && input.files && input.files[0]; if (!file) return;
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        const dec = await unsealAlgobkBrowser(new Uint8Array(reader.result), document.getElementById("vaultPassphrase").value);
        const persisted = await persistDecryptedVaultToBackend(dec);
        const info = persisted
          ? `Restored & saved to SQLite: ${persisted.restored_ledgers} ledgers, ${persisted.restored_vouchers} new vouchers (TB Balanced: ${persisted.trial_balance_balanced}).`
          : `Decrypted locally: ${state.vouchers.length} transactions loaded.`;
        showElMsg("vaultStatusBanner", info, false);
      } catch (err) {
        showElMsg("vaultStatusBanner", `Restore failed: ${err.message}`, true);
      } finally {
        if (input) input.value = "";
      }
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
      const persisted = await persistDecryptedVaultToBackend(dec);
      showElMsg("vaultStatusBanner", `Pulled & persisted vault v${data.version_seq} (${persisted ? persisted.restored_vouchers : state.vouchers.length} vouchers verified).`, false);
    } catch (err) { showElMsg("vaultStatusBanner", String(err.message || err), true); }
  };
  window.dispatchGmailSmtpBackup = async function () {
    try {
      const env = await sealAlgobkBrowser({ schema: "algorise_booksos_v2", exported_at: new Date().toISOString(), state }, document.getElementById("vaultPassphrase").value);
      const data = await apiFetch(`/accounting/companies/${state.company.id}/vault/gmail-smtp-backup`, { method: "POST", body: JSON.stringify({ envelope_b64: uint8ToBase64(env), recipient_email: document.getElementById("vaultGmailEmail").value.trim(), gmail_app_password: document.getElementById("vaultGmailAppPass").value.trim() }) });
      showElMsg("vaultStatusBanner", `Zero-knowledge ${data.file_name} sealed in browser & emailed to ${data.recipient}.`, false);
    } catch (err) { showElMsg("vaultStatusBanner", String(err.message || err), true); }
  };
  window.generateGoogleOAuthLink = async function () {
    try {
      const data = await apiFetch("/accounting/vault/google-oauth-url", { method: "POST", body: JSON.stringify({ client_id: document.getElementById("googleClientId").value.trim(), redirect_uri: window.location.href.split("#")[0], include_sheets_opt_in: document.getElementById("optInSheetsMirror").checked }) });
      window.open(data.authorize_url, "_blank", "noopener,noreferrer");
      showElMsg("vaultStatusBanner", "Google authorization tab opened.", false);
    } catch (err) { showElMsg("vaultStatusBanner", String(err.message || err), true); }
  };
  const CLOUD_MIRROR_KEY = "algorise_booksos_cloud_mirror_v1";
  let autoMirrorInFlight = false;

  function loadCloudMirrorCfg() {
    try { return JSON.parse(localStorage.getItem(CLOUD_MIRROR_KEY) || "null"); } catch (_e) { return null; }
  }
  function saveCloudMirrorCfg(cfg) {
    try {
      if (cfg) localStorage.setItem(CLOUD_MIRROR_KEY, JSON.stringify(cfg));
      else localStorage.removeItem(CLOUD_MIRROR_KEY);
    } catch (_e) {}
  }

  async function refreshStorageProtectionUI() {
    const pill = document.getElementById("storageDriveBadge");
    const summary = document.getElementById("storageProtectionSummary");
    const cfg = loadCloudMirrorCfg();
    const autoChk = document.getElementById("cloudMirrorAutoSync");
    const hostEl = document.getElementById("cloudMirrorHost");
    if (autoChk && cfg) autoChk.checked = Boolean(cfg.autoSync);
    if (hostEl && cfg && cfg.cloudApiBase) hostEl.value = cfg.cloudApiBase;

    try {
      const h = await apiFetch("/accounting/system/storage-health");
      if (pill) {
        if (h.mode === "cloud_managed") {
          pill.className = "badge badge-success";
          pill.textContent = "Cloud Vault Active";
          pill.title = "Cloud Postgres backed workspace + PWA offline outbox";
        } else if (h.is_protected_non_c) {
          pill.className = "badge badge-success";
          pill.textContent = `✓ ${h.storage_drive} Protected`;
          pill.title = `Desktop SQLite stored off C: drive (${h.rolling_backup_count || 0} rolling checkpoints)`;
        } else {
          pill.className = "badge badge-warning";
          pill.textContent = `⚠ ${h.storage_drive || "C:"} OS Drive`;
          pill.title = "Data is on OS C: drive. Run Install_BooksOS_Other_Drive.bat or link Cloud Mirror.";
        }
      }
      if (summary) {
        const bakTxt = `${h.rolling_backup_count || 0} rolling SQLite checkpoint(s)` + (h.latest_backup_at ? ` · Last: ${h.latest_backup_at.slice(0, 19).replace("T", " ")} UTC` : "");
        const mirrorTxt = cfg && cfg.companyId ? ` · Linked Cloud: ${cfg.businessName || cfg.companyId}${cfg.lastMirroredAt ? ` (Synced ${cfg.lastMirroredAt.slice(11, 19)} UTC)` : ""}` : " · Cloud Mirror not linked yet";
        summary.textContent = h.mode === "cloud_managed"
          ? `Managed Cloud Postgres active${mirrorTxt}`
          : `${h.is_protected_non_c ? `Protected Non-C: Drive (${h.storage_drive})` : `Warning: OS Drive (${h.storage_drive}) — move via Install_BooksOS_Other_Drive.bat`} · ${bakTxt}${mirrorTxt}`;
      }
    } catch (_e) {
      if (pill) { pill.className = "badge badge-warning"; pill.textContent = "Offline Local"; }
    }
  }

  window.createLocalCheckpointUI = async function () {
    try {
      const d = await apiFetch(`/accounting/companies/${state.company.id}/vault/local-checkpoint`, { method: "POST" });
      showElMsg("cloudMirrorStatusBanner", `Saved hot SQLite checkpoint "${d.file_name}" on ${d.storage_drive} (${d.rolling_backup_count} backups kept).`, false);
      refreshStorageProtectionUI();
    } catch (err) {
      showElMsg("cloudMirrorStatusBanner", String(err.message || err), true);
    }
  };

  window.linkCloudMirrorAccount = async function (event) {
    event.preventDefault();
    const cloudApiBase = (document.getElementById("cloudMirrorHost")?.value || "").trim();
    const email = (document.getElementById("cloudMirrorEmail")?.value || "").trim();
    const pin = document.getElementById("cloudMirrorPin")?.value || "";
    const autoSync = Boolean(document.getElementById("cloudMirrorAutoSync")?.checked);
    try {
      const data = await apiFetch("/accounting/vault/relay-cloud-login", {
        method: "POST",
        body: JSON.stringify({ cloud_api_base: cloudApiBase || null, email, pin }),
      });
      const active = data.active_company || (data.companies && data.companies[0]) || {};
      const cfg = {
        cloudApiBase: data.cloud_api_base || cloudApiBase,
        companyId: active.company_id || "",
        businessName: active.business_name || email,
        apiKey: data.api_key,
        autoSync,
        lastMirroredAt: "",
      };
      saveCloudMirrorCfg(cfg);
      if (document.getElementById("cloudMirrorPin")) document.getElementById("cloudMirrorPin").value = "";
      showElMsg("cloudMirrorStatusBanner", `Linked Cloud Mirror workspace: ${cfg.businessName} (${cfg.companyId}). Ready to sync 0-loss backups.`, false);
      refreshStorageProtectionUI();
      if (autoSync) await window.pushDesktopToCloudMirror(true);
    } catch (err) {
      showElMsg("cloudMirrorStatusBanner", `Cloud link failed: ${err.message || err}`, true);
    }
  };

  window.toggleCloudMirrorAutoSync = function () {
    const cfg = loadCloudMirrorCfg();
    const checked = Boolean(document.getElementById("cloudMirrorAutoSync")?.checked);
    if (cfg) {
      cfg.autoSync = checked;
      saveCloudMirrorCfg(cfg);
      refreshStorageProtectionUI();
    }
  };

  window.pushDesktopToCloudMirror = async function (silent = false) {
    const cfg = loadCloudMirrorCfg();
    if (!cfg || !cfg.apiKey || !cfg.companyId) {
      if (!silent) showElMsg("cloudMirrorStatusBanner", "Link your Cloud Workspace Email & PIN first above.", true);
      return;
    }
    if (autoMirrorInFlight || navigator.onLine === false) return;
    autoMirrorInFlight = true;
    try {
      const res = await apiFetch(`/accounting/companies/${state.company.id}/vault/relay-cloud-mirror`, {
        method: "POST",
        body: JSON.stringify({
          cloud_api_base: cfg.cloudApiBase || null,
          cloud_company_id: cfg.companyId,
          cloud_api_key: cfg.apiKey,
          actor: silent ? "desktop_auto_mirror" : "desktop_manual_mirror",
        }),
      });
      cfg.lastMirroredAt = res.mirrored_at || new Date().toISOString();
      saveCloudMirrorCfg(cfg);
      if (!silent) {
        showElMsg("cloudMirrorStatusBanner", `Cloud Mirror synced cleanly (${res.restored_ledgers} ledgers, ${res.restored_vouchers} new vouchers, TB Balanced: ${res.trial_balance_balanced}).`, false);
      }
      refreshStorageProtectionUI();
    } catch (err) {
      showElMsg("cloudMirrorStatusBanner", `Cloud Mirror sync: ${err.message || err}`, true);
    } finally {
      autoMirrorInFlight = false;
    }
  };

  window.pullCloudMirrorToDesktop = async function () {
    const cfg = loadCloudMirrorCfg();
    if (!cfg || !cfg.apiKey || !cfg.companyId) {
      showElMsg("cloudMirrorStatusBanner", "Link your Cloud Workspace Email & PIN first above.", true);
      return;
    }
    try {
      const res = await apiFetch(`/accounting/companies/${state.company.id}/vault/relay-cloud-pull`, {
        method: "POST",
        body: JSON.stringify({
          cloud_api_base: cfg.cloudApiBase || null,
          cloud_company_id: cfg.companyId,
          cloud_api_key: cfg.apiKey,
          actor: "desktop_pull",
        }),
      });
      await window.syncWithBackend();
      showElMsg("cloudMirrorStatusBanner", `Pulled from Cloud into local SQLite (${res.restored_ledgers} ledgers, ${res.restored_vouchers} new vouchers).`, false);
    } catch (err) {
      showElMsg("cloudMirrorStatusBanner", `Cloud Pull failed: ${err.message || err}`, true);
    }
  };

  window.autoPushCloudMirrorIfEnabled = function () {
    const cfg = loadCloudMirrorCfg();
    if (!cfg || !cfg.autoSync || !cfg.apiKey || !cfg.companyId) return;
    if (window.location.hostname === "127.0.0.1" || window.location.hostname === "localhost") {
      window.pushDesktopToCloudMirror(true);
    }
  };

  window.uploadToGoogleDriveVault = async function () {
    try {
      const env = await sealAlgobkBrowser({ schema: "algorise_booksos_v2", exported_at: new Date().toISOString(), state }, document.getElementById("vaultPassphrase").value);
      await apiFetch(`/accounting/companies/${state.company.id}/vault/google-cloud-backup`, { method: "POST", body: JSON.stringify({ access_token: document.getElementById("googleAccessToken").value.trim(), envelope_b64: uint8ToBase64(env), user_email: document.getElementById("vaultGmailEmail").value.trim() || null, upload_to_drive: true, insert_into_gmail: Boolean(document.getElementById("vaultGmailEmail").value.trim()), sync_optin_sheets: document.getElementById("optInSheetsMirror").checked }) });
      showElMsg("vaultStatusBanner", "Zero-knowledge backup sealed in browser & saved to Google Drive / Gmail.", false);
    } catch (err) { showElMsg("vaultStatusBanner", String(err.message || err), true); }
  };

  window.downloadGstrExportJson = async function () {
    try {
      const gstr = await apiFetch(`/accounting/companies/${state.company.id}/gstr-export`);
      const blob = new Blob([JSON.stringify(gstr, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `gstr1-gstr3b-${state.company.id}-${gstr.fp || isoToday()}.json`;
      a.click();
      URL.revokeObjectURL(url);
      showElMsg("complianceExportBanner", `Exported GSTR-1 & GSTR-3B JSON (${gstr.gstr1.b2b.length} B2B parties, ${gstr.gstr1.hsn.data.length} HSN rows).`, false);
    } catch (err) { showElMsg("complianceExportBanner", String(err.message || err), true); }
  };

  window.generateEInvoiceUI = async function (event) {
    event.preventDefault();
    try {
      const rec = await apiFetch(`/accounting/companies/${state.company.id}/einvoice/generate`, {
        method: "POST",
        body: JSON.stringify({
          seller_gstin: document.getElementById("einvSeller").value.trim().toUpperCase(),
          buyer_gstin: document.getElementById("einvBuyer").value.trim().toUpperCase(),
          doc_no: document.getElementById("einvDocNo").value.trim(),
          doc_date: isoToday(),
          vehicle_no: (document.getElementById("einvVehicleNo")?.value || "").trim().toUpperCase(),
          distance_km: Number(document.getElementById("einvDistance")?.value || 45),
          items: [{ item_name: "Supply", hsn_code: document.getElementById("einvHsn").value.trim(), taxable_value: Number(document.getElementById("einvTaxable").value), gst_rate_pct: Number(document.getElementById("einvRate").value) }],
        }),
      });
      showElMsg("einvoiceResultBox", `Sandbox Preview IRN: ${rec.irn} · Ack: ${rec.ack_no}${rec.ewb_no ? ` · EWB Preview: ${rec.ewb_no}` : ""} (Submit JSON to NIC IRP for >₹5 Cr live filing)`, false);
      await window.syncWithBackend();
    } catch (err) { showElMsg("einvoiceResultBox", String(err.message || err), true); }
  };
  window.cancelEinvoiceUI = async function (irn) {
    try { await apiFetch(`/accounting/companies/${state.company.id}/einvoice/${encodeURIComponent(irn)}/cancel`, { method: "POST", body: JSON.stringify({ reason: "Cancelled by user" }) }); await window.syncWithBackend(); } catch (_e) {}
  };
  function renderEinvoicesTable() {
    document.getElementById("einvoicesListBody").innerHTML = (state.einvoices || []).length
      ? state.einvoices.map((e) => `<tr><td class="num">${escapeHtml(e.doc_no)}</td><td class="num">${escapeHtml(e.buyer_gstin)}</td><td class="num" style="font-size:11px;">${escapeHtml(String(e.irn || "").slice(0, 14))}...</td><td class="num">${escapeHtml(e.ewb_no || "—")}${e.vehicle_no ? ` · ${escapeHtml(e.vehicle_no)}` : ""}</td><td class="num text-right">₹${escapeHtml(e.total_invoice_value)}</td><td class="text-right action-col"><div style="display:inline-flex;gap:4px;">${e.ewb_no ? `<button type="button" onclick="BooksTallyPro && BooksTallyPro.downloadEwbJson('${escapeHtml(e.irn)}')" class="btn btn-xs">EWB JSON</button>` : ""}${e.status === "ACTIVE" ? `<button type="button" onclick="cancelEinvoiceUI('${escapeHtml(e.irn)}')" class="btn btn-xs">Cancel</button>` : escapeHtml(e.status)}</div></td></tr>`).join("")
      : '<tr><td colspan="6" class="text-center" style="padding:16px;color:var(--text-muted);">No e-Invoices generated yet.</td></tr>';
  }
  window.probeLocalAlgoBridge = async function () {
    const out = document.getElementById("bridgeProbeResult");
    try { const r = await fetch("http://127.0.0.1:9095/status"); const d = await r.json(); out.innerHTML = `<span class="badge badge-success">Connected</span> Tally Port ${escapeHtml(d.tally_port)}`; }
    catch (_e) { out.innerHTML = `<span class="badge badge-warning">Offline</span> Start AlgoBridge Connector on your Tally PC to sync.`; }
  };
  window.runDemoGstr2bReconciliation = function () {
    const grid = document.getElementById("gstr2bSummaryGrid");
    const body = document.getElementById("gstr2bBody");
    if (!grid || !body) return;
    if (session && session.mode === "tenant" && !(state.vouchers || []).some((v) => v.voucherType === "PURCHASE")) {
      grid.innerHTML = `<div class="kpi-card"><div class="kpi-label">Matched Invoices</div><div class="kpi-value num">0</div></div><div class="kpi-card"><div class="kpi-label">Pending Purchases</div><div class="kpi-value num">0</div></div>`;
      body.innerHTML = `<tr><td colspan="6" class="text-center" style="padding:18px;color:var(--text-muted);">No purchase bills recorded yet. Post a Purchase voucher or paste GSTR-2B JSON above and click Run Live Match.</td></tr>`;
      return;
    }
    grid.innerHTML = `<div class="kpi-card kpi-success"><div class="kpi-label">Auto-Matched Invoices</div><div class="kpi-value num">1</div></div><div class="kpi-card kpi-warning"><div class="kpi-label">Value Discrepancies</div><div class="kpi-value num">1</div></div>`;
    body.innerHTML = `<tr><td><span class="badge badge-success">Matched</span></td><td class="num">24AABCN4411K1Z3</td><td class="num">INV/26-27/0045</td><td class="num">45</td><td><span class="badge badge-info">ACCEPT</span></td><td>Prefix normalized cleanly</td></tr><tr><td><span class="badge badge-warning">Mismatch</span></td><td class="num">24AABCS9123P1Z8</td><td class="num">SYP/019</td><td class="num">SYP/019</td><td><span class="badge badge-neutral">PENDING</span></td><td>Review supplier GST difference</td></tr>`;
  };
  function renderMsme43bhTable(msme) {
    document.getElementById("msmeSummaryGrid").innerHTML = `<div class="kpi-card"><div class="kpi-label">Overdue 43B(h) Risk</div><div class="kpi-value num">${formatINR(msme.exposedPaise)}</div></div><div class="kpi-card kpi-warning"><div class="kpi-label">Due Within 5 Days</div><div class="kpi-value num">${formatINR(msme.criticalPaise)}</div></div><div class="kpi-card"><div class="kpi-label">Tracked Supplier Bills</div><div class="kpi-value num">${msme.alerts.length}</div></div>`;
    document.getElementById("msme43bhBody").innerHTML = msme.alerts.length
      ? msme.alerts.map((a) => `<tr><td>${escapeHtml(a.supplierName)}</td><td class="num">${escapeHtml(a.billRef)}</td><td class="num">${escapeHtml(a.billDate)}</td><td class="num">${escapeHtml(a.dueDate)}</td><td class="num text-right">${a.daysLeft}d</td><td class="num text-right">${formatINR(a.amountPaise)}</td><td class="text-center"><span class="badge ${a.status === "DISALLOWED" ? "badge-danger" : "badge-warning"}">${escapeHtml(a.status)}</span></td></tr>`).join("")
      : '<tr><td colspan="7" class="text-center" style="padding:16px;color:var(--text-muted);">No unpaid MSME supplier exposures found.</td></tr>';
  }
  window.loadVaultBackupHistory = async function () {
    const tbody = document.getElementById("vaultHistoryBody");
    if (!tbody || !session || !session.activeCompanyId) return;
    try {
      const res = await apiFetch(`/accounting/companies/${session.activeCompanyId}/vault/history`);
      const rows = res.history || [];
      tbody.innerHTML = rows.length
        ? rows.map((h) => `<tr><td class="num">${escapeHtml(String(h.created_at || "").slice(0, 19).replace("T", " "))}</td><td><span class="badge badge-info">${escapeHtml(h.target)}</span> <span style="font-size:11px;color:var(--text-muted);">${escapeHtml(h.recipient_or_path || "")}</span></td><td class="num text-right">${h.size_bytes ? `${(Number(h.size_bytes) / 1024).toFixed(1)} KB` : "—"}</td><td class="num"><span class="badge badge-success">${escapeHtml(h.status || "SAVED")}</span> ${escapeHtml(String(h.envelope_sha256 || "").slice(0, 10))}</td></tr>`).join("")
        : '<tr><td colspan="4" class="text-center" style="padding:14px;color:var(--text-muted);">No encrypted vault or checkpoint backups recorded yet.</td></tr>';
    } catch (_e) {
      tbody.innerHTML = '<tr><td colspan="4" class="text-center" style="padding:14px;color:var(--text-muted);">Backup log available when signed into workspace.</td></tr>';
    }
  };
  window.verifyMerkleChainUI = async function () {
    try {
      const res = await apiFetch(`/accounting/companies/${state.company.id}/audit-trail/verify`);
      showElMsg("merkleVerifyBanner", res.valid ? `Audit Chain Intact: ${res.blocks_verified} verified records (MCA Rule 11g Compliant).` : `Tamper alert at record #${res.broken_at_block}`, !res.valid);
    } catch (_e) {}
  };

  window.renderReports = function (tab) {
    window.__activeReportTab = tab || "tb";
    document.querySelectorAll("#reportTabButtons [data-rtab]").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-rtab") === window.__activeReportTab);
    });
    const c = document.getElementById("reportContainer"); const tb = computeTrialBalance();
    if (["pnl", "bs", "cashflow", "ratios", "ageing"].includes(window.__activeReportTab) && window.BooksTallyPro && window.BooksTallyPro.renderFinancialReport) {
      window.BooksTallyPro.renderFinancialReport(window.__activeReportTab, c);
      return;
    }
    if (window.__activeReportTab === "pdc") {
      const pdcs = state.vouchers.filter((v) => v.isPdc && v.status === "POSTED");
      const html = pdcs.length ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Date</th><th>Voucher No</th><th>Particulars</th><th class="text-right">Amount</th><th class="text-right action-col">Action</th></tr></thead><tbody>${pdcs.map((p) => `<tr><td class="num">${escapeHtml(p.pdcDate || p.date)}</td><td class="num">${escapeHtml(p.voucherNo)}</td><td>${escapeHtml(p.narration)}</td><td class="num text-right">${formatINR(p.entries.filter((e) => e.drCr === "DR").reduce((a, e) => a + e.amountPaise, 0))}</td><td class="text-right action-col"><button type="button" onclick="BooksTallyPro && BooksTallyPro.maturePdc('${escapeHtml(p.id)}')" class="btn btn-xs btn-success">Mature PDC</button></td></tr>`).join("")}</tbody></table></div>` : '<div class="notice">No pending Post-Dated Cheques.</div>';
      c.innerHTML = html;
      window.BooksTallyPro?.setLastPrintHtml?.("Post-Dated Cheques (PDC) Register", `Pending Cheques: ${pdcs.length}`, html);
      return;
    }
    const grouped = {};
    for (const r of tb.rows) {
      const g = r.parentGroup || "Other";
      if (!grouped[g]) grouped[g] = { rows: [], dr: 0, cr: 0 };
      grouped[g].rows.push(r);
      grouped[g].dr += r.closeDr;
      grouped[g].cr += r.closeCr;
    }
    const tbHtml = Object.entries(grouped).sort((a, b) => a[0].localeCompare(b[0])).map(([grp, info]) => {
      const grpHead = `<tr class="group-parent-row"><td>${escapeHtml(grp)} (${info.rows.length})</td><td class="num text-right">${info.dr ? formatINR(info.dr) : "—"}</td><td class="num text-right">${info.cr ? formatINR(info.cr) : "—"}</td></tr>`;
      const ledRows = info.rows.map((r) => `<tr class="clickable-row" onclick="openLedgerDrawer('${escapeHtml(r.ledgerName)}')"><td style="padding-left:22px;font-weight:500;">${escapeHtml(r.ledgerName)}</td><td class="num text-right">${r.closeDr ? formatINR(r.closeDr) : "—"}</td><td class="num text-right">${r.closeCr ? formatINR(r.closeCr) : "—"}</td></tr>`).join("");
      return grpHead + ledRows;
    }).join("");
    const footRow = tb.rows.length ? `<tfoot><tr class="group-parent-row"><td>Grand Total (${tb.isBalanced ? "Balanced" : `Variance ${formatINR(tb.variance)}`})</td><td class="num text-right">${formatINR(tb.totalDr)}</td><td class="num text-right">${formatINR(tb.totalCr)}</td></tr></tfoot>` : "";
    const outHtml = `<div class="table-wrap"><table class="data-table"><thead><tr><th>Tally Group / Ledger Account (Click ledger to drill)</th><th class="text-right">Debit</th><th class="text-right">Credit</th></tr></thead><tbody>${tbHtml || '<tr><td colspan="3" class="text-center" style="padding:18px;color:var(--text-muted);">No balances recorded yet.</td></tr>'}</tbody>${footRow}</table></div>`;
    c.innerHTML = outHtml;
    window.BooksTallyPro?.setLastPrintHtml?.("Trial Balance (Grouped)", `${tb.rows.length} active ledgers · ${tb.isBalanced ? "Balanced" : `Variance ${formatINR(tb.variance)}`}`, outHtml);
  };

  window.previewWhatsAppReminder = function () {
    const party = document.getElementById("waPartySelect").value || "Customer";
    const lang = document.getElementById("waLangSelect").value || "en";
    const upi = document.getElementById("waUpiInput").value.trim() || (state.license && state.license.upi_vpa) || "";
    const row = computeTrialBalance().rows.find((r) => r.ledgerName === party);
    const led = getLedgerMap().get(party);
    const due = row ? formatINR(Math.max(0, row.closeDr - row.closeCr)) : "₹0.00";
    const upiLine = upi ? `\nUPI ID: ${upi}` : "";
    const text = lang === "gu"
      ? `નમસ્તે ${party} જી,\n${state.company.name} તરફથી ખાતાની બાકી રકમ ${due} કન્ફર્મ કરી પેમેન્ટ કરવા વિનંતી છે.${upiLine}`
      : lang === "hi"
      ? `Namaste ${party} ji,\n${state.company.name} ke hisab se aapka pending balance ${due} hai. Kripya payment kar ke CONFIRM reply karein.${upiLine}`
      : `Hello ${party},\nBalance confirmation from ${state.company.name}: ${due} pending.${upiLine}`;
    document.getElementById("waMessagePreview").textContent = text;
    const directBtn = document.getElementById("waDirectSendLink");
    const addPhoneBtn = document.getElementById("waAddPhoneBtn");
    let digits = String((led && led.phone) || "").replace(/\D/g, "");
    if (digits.length === 10) digits = "91" + digits;
    if (directBtn) {
      if (digits.length >= 10) {
        directBtn.href = `https://wa.me/${digits}?text=${encodeURIComponent(text)}`;
        directBtn.classList.remove("hidden");
      } else {
        directBtn.classList.add("hidden");
      }
    }
    if (addPhoneBtn) {
      addPhoneBtn.classList.toggle("hidden", digits.length >= 10 || !led);
    }
  };
  window.copyWhatsAppMessage = function () {
    const txt = document.getElementById("waMessagePreview")?.textContent || "";
    if (navigator.clipboard && txt) navigator.clipboard.writeText(txt);
    window.BooksToast?.success("WhatsApp reminder copied to clipboard.");
  };

  window.toggleMobileSidebar = function (forceClose) {
    const sb = document.getElementById("appSidebar");
    const bd = document.getElementById("sidebarBackdrop");
    if (!sb) return;
    const nextOpen = forceClose === true ? false : !sb.classList.contains("mobile-open");
    sb.classList.toggle("mobile-open", nextOpen);
    if (bd) bd.classList.toggle("mobile-open", nextOpen);
  };

  window.openMasterModal = function (editLedgerName = null) {
    const led = editLedgerName ? (state.ledgers || []).find((l) => l.name === editLedgerName) : null;
    document.getElementById("mName").value = led ? led.name : "";
    if (led && document.getElementById("mGroup")) document.getElementById("mGroup").value = led.parentGroup || "Sundry Debtors";
    document.getElementById("mGstin").value = led ? (led.gstin || "") : "";
    if (document.getElementById("mPhone")) document.getElementById("mPhone").value = led ? (led.phone || "") : "";
    if (document.getElementById("mUdyam")) document.getElementById("mUdyam").value = led ? (led.udyamNo || "") : "";
    if (document.getElementById("mMsme")) document.getElementById("mMsme").value = led ? (led.msmeCategory || "NONE") : "NONE";
    if (document.getElementById("mOpening")) document.getElementById("mOpening").value = led ? (Number(led.openingPaise || 0) / 100).toFixed(2) : "0.00";
    if (document.getElementById("mDrCr")) document.getElementById("mDrCr").value = led ? (led.openingDrCr || "DR") : "DR";
    const dlg = document.getElementById("masterDialog"); if (!dlg.open) dlg.showModal();
  };
  window.submitMasterDialog = async function (event) {
    event.preventDefault();
    try {
      await apiFetch(`/accounting/companies/${state.company.id}/ledgers`, {
        method: "POST",
        body: JSON.stringify({
          name: document.getElementById("mName").value.trim(),
          parent_group: document.getElementById("mGroup").value,
          gstin: document.getElementById("mGstin").value.trim().toUpperCase(),
          phone: (document.getElementById("mPhone")?.value || "").trim(),
          udyam_no: (document.getElementById("mUdyam")?.value || "").trim().toUpperCase(),
          msme_category: document.getElementById("mMsme").value,
          opening_balance: Number(document.getElementById("mOpening").value || 0),
          opening_dr_cr: document.getElementById("mDrCr").value,
        }),
      });
      document.getElementById("masterDialog").close();
      await window.syncWithBackend();
      window.BooksToast?.success("Ledger account saved.");
    } catch (err) { window.BooksToast?.error(String(err.message || err)); }
  };

  // Consolidated Navigation & Sub-tabs (+ Esc Navigation History Stack)
  const viewHistory = [];
  window.switchView = function (view, fromEsc = false) {
    if (!fromEsc && currentView && currentView !== view) {
      viewHistory.push(currentView);
      if (viewHistory.length > 15) viewHistory.shift();
    }
    currentView = view;
    document.querySelectorAll(".view-section").forEach((el) => el.classList.add("hidden"));
    const target = document.getElementById(`view-${view}`);
    if (target) target.classList.remove("hidden");
    document.querySelectorAll(".nav-link").forEach((btn) => btn.classList.toggle("active", btn.getAttribute("data-view") === view));
    document.getElementById("pageHeaderTitle").textContent = VIEW_TITLES[view] || "Dashboard";
    window.toggleMobileSidebar(true);
    renderRightFKeyRail();
    if (_dirtyViews.has(view) || view === "reports" || view === "voucher") flushViewRender(view);
    if (view === "parties") window.loadPartyStatementUI();
    if (view === "banking" && window.BooksTallyPro) window.BooksTallyPro.loadBrs();
    if (view === "payroll" && window.BooksTallyPro) window.BooksTallyPro.loadPayroll();
    if (view === "voucher") window.BooksTallyPro?.loadPriceLevelsOptions?.();
    if (view === "settings-billing") { loadCompanyOrdersTable(); }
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
    { label: "N — Banking, BRS & Cheque Register", action: () => window.switchView("banking") },
    { label: "K — Items, Godowns, Batches & BOM Manufacturing", action: () => window.switchView("stock") },
    { label: "P — Parties, Khata, Bill-by-Bill & Cost Centres", action: () => window.switchView("parties") },
    { label: "G — GSTR-2B / e-Invoice / E-Way / TDS 26Q / 43B(h)", action: () => { window.switchView("compliance"); window.switchComplianceTab("gstr2b"); } },
    { label: "TDS — Deduct TDS (194C/194J/194Q) & Form 26Q", action: () => { window.switchView("compliance"); window.switchComplianceTab("tdstcs"); window.BooksTallyPro?.loadTdsTcs(); } },
    { label: "GST — Tax Set-off Matrix (Rule 88A), RCM & CMP-08", action: () => { window.switchView("compliance"); window.switchComplianceTab("gsttally"); window.BooksTallyPro?.loadGstTallyReturns(); } },
    { label: "Y — Payroll, EPF, ESI, PT & Payslips", action: () => window.switchView("payroll") },
    { label: "R — Trial Balance", action: () => { window.switchView("reports"); window.renderReports("tb"); } },
    { label: "R — Trading & Profit & Loss A/c", action: () => { window.switchView("reports"); window.renderReports("pnl"); } },
    { label: "R — Balance Sheet (Vertical & Horizontal)", action: () => { window.switchView("reports"); window.renderReports("bs"); } },
    { label: "R — Cash Flow, Funds Flow & Financial Ratios", action: () => { window.switchView("reports"); window.renderReports("ratios"); } },
    { label: "R — AR / AP Bills Ageing (0-30 / 31-60 / >90d)", action: () => { window.switchView("reports"); window.renderReports("ageing"); } },
    { label: "Alt+F2 — Global Period Filter (From/To Date)", action: () => window.BooksTallyPro?.openPeriodDialog() },
    { label: "Alt+F7 — Inter-Godown Stock Transfer Journal", action: () => { window.switchView("stock"); window.BooksTallyPro?.switchSub("ktab", "data-ktab", "godowns"); } },
    { label: "B — Encrypted Gmail & Google Drive Backups", action: () => { window.switchView("backup-import"); window.switchBackupTab("vault"); } },
    { label: "I — Import Tally, Vyapar, Zoho, Excel", action: () => { window.switchView("backup-import"); window.switchBackupTab("import"); } },
    { label: "U — Plans, UPI Payment & Annual License", action: () => window.openPlansTab() },
    { label: "U — F11 Period Lock, Forex & Split Financial Year", action: () => { window.switchView("settings-billing"); window.switchSettingsTab("controls"); window.BooksTallyPro?.loadControlsAndForex(); } },
    { label: "U — Multi-User Security Roles (RBAC)", action: () => { window.switchView("settings-billing"); window.switchSettingsTab("rbac"); window.BooksTallyPro?.loadUsersRbac(); } },
    { label: "S — Company Profile & Merchant UPI QR", action: () => { window.switchView("settings-billing"); window.switchSettingsTab("company"); } },
    { label: "F3 — Switch or Add GSTIN Branch", action: () => window.openBranchModal() },
    { label: "W — WhatsApp Payment Reminders", action: () => window.switchView("whatsapp") },
    { label: "Alt+C — New Ledger Account (28 Groups)", action: () => window.openMasterModal() },
    { label: "CA Super-Console", action: () => { window.location.href = "/algorise-accounting/ca-console.html"; } },
  ];

  let goToSelIdx = 0;
  let goToMatchesCache = [];
  window.openGoToPalette = function () {
    const dlg = document.getElementById("goToDialog"); if (!dlg.open) dlg.showModal();
    const inp = document.getElementById("goToSearchInput"); inp.value = ""; goToSelIdx = 0; window.filterGoToCommands();
  };
  window.filterGoToCommands = function () {
    const q = (document.getElementById("goToSearchInput").value || "").toLowerCase();
    const dynamicMasters = [
      ...(state.ledgers || []).slice(0, 40).map((l) => ({
        label: `Ledger Khata: ${l.name} (${l.parentGroup})`,
        action: () => {
          window.switchView("parties");
          const sel = document.getElementById("stmtPartySelect");
          if (sel) sel.value = l.name;
          window.loadPartyStatementUI();
        },
      })),
      ...(state.stockItems || []).slice(0, 30).map((s) => ({
        label: `Stock Item: ${s.name} (HSN ${s.hsn_code || "—"})`,
        action: () => window.switchView("stock"),
      })),
    ];
    goToMatchesCache = [...GO_TO_COMMANDS, ...dynamicMasters].filter((c) => c.label.toLowerCase().includes(q)).slice(0, 25);
    if (goToSelIdx >= goToMatchesCache.length) goToSelIdx = 0;
    const list = document.getElementById("goToResultsList");
    list.innerHTML = goToMatchesCache.map((c, idx) => `<button type="button" data-idx="${idx}" class="goto-item btn btn-ghost ${idx === goToSelIdx ? "selected" : ""}" style="width:100%;justify-content:space-between;"><span>${escapeHtml(c.label)}</span><span style="color:var(--text-muted);">↵</span></button>`).join("");
    list.querySelectorAll(".goto-item").forEach((el, i) => el.addEventListener("click", () => { document.getElementById("goToDialog").close(); goToMatchesCache[i].action(); }));
  };

  window.cycleTheme = function () {
    applyThemeByIdx(themeIdx + 1, true);
  };
  window.lockVaultPrivacyScreen = function (isStartupLock = false) {
    setAppLocked(true);
    const pinInput = document.getElementById("unlockPinInput");
    if (pinInput) pinInput.value = "";
    const fb = document.getElementById("lockFeedback");
    if (fb) fb.classList.add("hidden");
    renderLockCompanySelect();
    const heading = document.getElementById("lockHeading");
    const sub = document.getElementById("lockSubtitle");
    if (heading) {
      heading.textContent = session && session.mode === "tenant"
        ? (isStartupLock ? "TallyVault Security Login" : "Workspace Security Lock Active")
        : "Sample Workspace Locked";
    }
    if (sub) {
      sub.textContent = session && session.mode === "tenant"
        ? "Select company and verify Security PIN before accessing Gateway of Tally & books."
        : "Click Unlock to resume interactive sample preview.";
    }
    const dlg = document.getElementById("privacyLockDialog");
    if (!dlg.open) dlg.showModal();
    setTimeout(() => pinInput?.focus(), 40);
  };
  window.unlockVaultPrivacyScreen = async function (e) {
    e.preventDefault();
    const pin = document.getElementById("unlockPinInput").value.trim();
    if (session && session.mode === "tenant") {
      if (!pin) {
        showElMsg("lockFeedback", "Enter your workspace Security PIN to unlock.", true);
        return;
      }
      const targetCid = document.getElementById("lockCompanySelect")?.value || session.activeCompanyId || state.company?.id;
      let verified = false;
      try {
        await apiFetch(`/accounting/companies/${targetCid}/verify-pin`, {
          method: "POST",
          body: JSON.stringify({ pin }),
        });
        verified = true;
      } catch (err) {
        const msg = String(err.message || "");
        const offlineNetwork = err instanceof TypeError || /Failed to fetch|NetworkError/i.test(msg);
        if (offlineNetwork && session.localPinHashes?.[targetCid]) {
          const checkHash = await hashPinLocal(targetCid, pin);
          verified = Boolean(checkHash && checkHash === session.localPinHashes[targetCid]);
        }
        if (!verified) {
          showElMsg("lockFeedback", offlineNetwork ? "Offline PIN verification failed or PIN not cached yet." : (msg || "Incorrect security PIN"), true);
          return;
        }
      }
      session.activeCompanyId = targetCid;
      const cachedHash = await hashPinLocal(targetCid, pin);
      if (cachedHash) {
        session.localPinHashes = { ...(session.localPinHashes || {}), [targetCid]: cachedHash };
      }
      saveSession();
      const fb = document.getElementById("lockFeedback");
      if (fb) fb.classList.add("hidden");
      await finishAuthenticatedBoot("gateway");
      return;
    }
    const fb = document.getElementById("lockFeedback");
    if (fb) fb.classList.add("hidden");
    setAppLocked(false);
    document.getElementById("privacyLockDialog").close();
  };

  window.addEventListener("keydown", (e) => {
    const openDlg = document.querySelector("dialog[open]");
    if (openDlg) {
      if (openDlg.id === "goToDialog" && goToMatchesCache.length) {
        if (e.key === "ArrowDown") { e.preventDefault(); goToSelIdx = (goToSelIdx + 1) % goToMatchesCache.length; window.filterGoToCommands(); }
        else if (e.key === "ArrowUp") { e.preventDefault(); goToSelIdx = (goToSelIdx - 1 + goToMatchesCache.length) % goToMatchesCache.length; window.filterGoToCommands(); }
        else if (e.key === "Enter") { e.preventDefault(); openDlg.close(); goToMatchesCache[goToSelIdx]?.action(); }
      }
      return;
    }
    if (e.altKey && e.key === "F2") { e.preventDefault(); window.BooksTallyPro?.openPeriodDialog(); return; }
    if (e.altKey && e.key === "F1" && currentView === "reports") { e.preventDefault(); window.BooksTallyPro?.toggleReportDetail?.(); return; }
    if (e.altKey && e.key === "F4") { e.preventDefault(); window.BooksTallyPro?.handleF10Select("PURCHASE_ORDER"); return; }
    if (e.altKey && e.key === "F5") { e.preventDefault(); window.BooksTallyPro?.handleF10Select("SALES_ORDER"); return; }
    if (e.altKey && e.key === "F7") { e.preventDefault(); window.BooksTallyPro?.handleF10Select("STOCK_JOURNAL"); return; }
    if (e.altKey && e.key === "F8") { e.preventDefault(); window.BooksTallyPro?.handleF10Select("DELIVERY_NOTE"); return; }
    if (e.altKey && e.key === "F9") { e.preventDefault(); window.BooksTallyPro?.handleF10Select("RECEIPT_NOTE"); return; }
    if (e.altKey && e.key.toLowerCase() === "a" && currentView === "voucher") { e.preventDefault(); const d = document.getElementById("ivTaxAnalysisDetails"); if (d) { d.open = !d.open; d.scrollIntoView({ block: "nearest" }); } return; }
    if (e.altKey && e.key.toLowerCase() === "s") { e.preventDefault(); window.toggleStripeView(); return; }
    if (e.altKey && e.key.toLowerCase() === "e" && currentView === "reports") { e.preventDefault(); window.BooksTallyPro?.exportActiveReportCsv(); return; }
    if (e.altKey && e.key.toLowerCase() === "p" && currentView === "reports") { e.preventDefault(); window.BooksTallyPro?.printActiveReport(); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "h" && currentView === "voucher") { e.preventDefault(); window.setBillingEntryMode(billingEntryMode === "item" ? "ledger" : "item"); return; }
    if (e.key === "Escape" && viewHistory.length && !["input", "textarea", "select"].includes((document.activeElement?.tagName || "").toLowerCase())) {
      e.preventDefault(); window.switchView(viewHistory.pop(), true); return;
    }
    if (e.altKey && e.key.toLowerCase() === "c") { e.preventDefault(); window.openMasterModal(); return; }
    if (e.altKey && e.key.toLowerCase() === "g") { e.preventDefault(); window.openGoToPalette(); return; }
    if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "t") { e.preventDefault(); window.cycleTheme(); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "l") { e.preventDefault(); window.lockVaultPrivacyScreen(); return; }
    const activeTag = document.activeElement ? document.activeElement.tagName.toLowerCase() : "";
    if ((e.ctrlKey || e.metaKey) && currentView === "voucher" && (e.key.toLowerCase() === "s" || (e.key.toLowerCase() === "a" && !["input", "textarea", "select"].includes(activeTag)))) {
      e.preventDefault();
      if (billingEntryMode === "item" && ITEMIZED_TYPES.includes(currentVoucherType)) document.getElementById("itemVoucherForm").requestSubmit();
      else document.getElementById("voucherForm").requestSubmit();
      return;
    }
    if (e.key === "F2") { e.preventDefault(); document.getElementById(billingEntryMode === "item" ? "ivDate" : "vchDate")?.focus(); return; }
    if (e.key === "F3") { e.preventDefault(); window.openBranchModal(); return; }
    if (e.key === "F4") { e.preventDefault(); window.switchView("voucher"); setVoucherType("CONTRA"); return; }
    if (e.key === "F5") { e.preventDefault(); window.switchView("voucher"); setVoucherType("PAYMENT"); return; }
    if (e.key === "F6") { e.preventDefault(); window.switchView("voucher"); setVoucherType("RECEIPT"); return; }
    if (e.key === "F7") { e.preventDefault(); window.switchView("voucher"); setVoucherType("JOURNAL"); return; }
    if (e.key === "F8") { e.preventDefault(); window.switchView("voucher"); setVoucherType("SALES"); return; }
    if (e.key === "F9") { e.preventDefault(); window.switchView("voucher"); setVoucherType("PURCHASE"); return; }
    if (e.key === "F10") { e.preventDefault(); window.switchView("voucher"); document.getElementById("f10VoucherSelect")?.focus(); return; }
    if (e.key === "F12") {
      e.preventDefault();
      window.switchView("voucher");
      window.setBillingEntryMode("ledger");
      const d = document.getElementById("vchF12Options");
      if (d) d.open = !d.open;
      return;
    }

    const active = document.activeElement;
    if (e.key === "Enter" && active?.classList?.contains("enter-chain") && !active.closest(".hidden")) {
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
      else if (k === "n") { e.preventDefault(); window.switchView("banking"); }
      else if (k === "y") { e.preventDefault(); window.switchView("payroll"); }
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

  window.BooksCore = {
    getState: () => state,
    apiFetch,
    resolveApiBase,
    formatINR,
    escapeHtml,
    showElMsg,
    isoToday,
    syncWithBackend: () => window.syncWithBackend(),
    switchView: (v) => window.switchView(v),
    setVoucherType: (vt) => setVoucherType(vt),
    setBillingEntryMode: (m) => window.setBillingEntryMode(m),
    openVoucherDrawer: (id) => window.openVoucherDrawer(id),
    openLedgerDrawer: (name) => window.openLedgerDrawer(name),
    openBillSettleModal: (id) => window.openBillSettleModal(id),
    renderRightFKeyRail,
    renderAll,
  };

  window.__books = {
    updateLine(idx, field, val) { if (voucherLineDrafts[idx]) { voucherLineDrafts[idx][field] = val; updateVoucherTotals(); } },
    updateLineAmount(idx, val) { if (voucherLineDrafts[idx]) { voucherLineDrafts[idx].amountPaise = toPaise(val); updateVoucherTotals(); } },
    removeLine(idx) { if (voucherLineDrafts.length > 2) { voucherLineDrafts.splice(idx, 1); renderVoucherLines(); } },
    pickStockItem(idx, itemName) {
      const row = itemInvoiceDrafts[idx]; if (!row) return; row.item_name = itemName;
      const found = (state.stockItems || []).find((s) => s.name === itemName);
      const hint = document.getElementById(`ivStockHint_${idx}`);
      if (found) {
        row.hsn_code = found.hsn_code || "5407";
        row.unit = found.base_unit || "Nos";
        row.gst_rate = Number(found.gst_rate || 5);
        row.rate = ["PURCHASE", "DEBIT_NOTE"].includes(currentVoucherType) ? Number(found.purchase_rate || 0) : Number(found.selling_rate || 0);
        const avail = Number(found.closing_qty ?? found.opening_qty ?? 0);
        if (hint) {
          hint.style.color = currentVoucherType === "SALES" && Number(row.qty || 0) > avail ? "var(--danger)" : "var(--text-muted)";
          hint.textContent = `Avail: ${avail} ${found.base_unit || row.unit} · Cost ₹${Number(found.purchase_rate || 0).toFixed(0)}`;
        }
        const tr = document.querySelector(`tr[data-iv-row="${idx}"]`);
        if (tr) {
          for (const [f, v] of [["hsn_code", row.hsn_code], ["unit", row.unit], ["rate", row.rate], ["gst_rate", row.gst_rate]]) {
            const el = tr.querySelector(`[data-iv-field="${f}"]`);
            if (el) el.value = v;
          }
        }
      } else if (hint) {
        hint.textContent = "";
      }
      updateItemInvoiceTotals();
    },
    upItem(idx, field, val) {
      if (itemInvoiceDrafts[idx]) {
        itemInvoiceDrafts[idx][field] = val;
        if (field === "qty") {
          const found = (state.stockItems || []).find((s) => s.name === itemInvoiceDrafts[idx].item_name);
          const hint = document.getElementById(`ivStockHint_${idx}`);
          if (found && hint) {
            const avail = Number(found.closing_qty ?? found.opening_qty ?? 0);
            hint.style.color = currentVoucherType === "SALES" && Number(val || 0) > avail ? "var(--danger)" : "var(--text-muted)";
          }
        }
        updateItemInvoiceTotals();
      }
    },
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

    document.querySelectorAll("dialog.erp-dialog, dialog.erp-drawer").forEach((dlg) => {
      dlg.addEventListener("cancel", (ev) => {
        if ((dlg.id === "authDialog" || dlg.id === "privacyLockDialog") && document.body.classList.contains("app-locked")) {
          ev.preventDefault();
        }
      });
      dlg.addEventListener("close", () => {
        dlg.returnValue = "";
        if (dlg.id === "detailDrawerDialog") { drawerStack.length = 0; activeDrawerView = null; syncDrawerBackBtn(); }
        if (!document.querySelector("dialog[open]:not(#detailDrawerDialog)") && deferredToasts.length) {
          const pending = deferredToasts.splice(0, deferredToasts.length);
          for (const t of pending) pushToast(t.text, t.tone, t.opts);
        }
      });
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
    try {
      const savedTheme = localStorage.getItem(THEME_STORAGE_KEY);
      if (savedTheme) {
        const foundIdx = THEMES.findIndex((t) => t.cls === savedTheme);
        if (foundIdx >= 0) applyThemeByIdx(foundIdx, false);
      }
    } catch (_e) {}
    setupDialogs();
    document.getElementById("vchDate").value = isoToday();
    document.getElementById("ivDate").value = isoToday();
    setVoucherType("SALES");
    window.recalcQuickGst();

    const params = new URLSearchParams(window.location.search);
    const rawRef = (params.get("ref") || "").trim();
    const refValid = /^[A-Za-z0-9_-]{3,48}$/.test(rawRef) && !/^(demo_|bk_)/i.test(rawRef);
    const refParam = refValid ? rawRef : "";
    if (refParam) {
      try { localStorage.setItem("algorise_booksos_ref", refParam); } catch (_e) {}
    }
    const storedRef = (function () { try { return localStorage.getItem("algorise_booksos_ref") || ""; } catch (_e) { return ""; } })();
    const savedRef = refParam || (/^[A-Za-z0-9_-]{3,48}$/.test(storedRef) && !/^(demo_|bk_)/i.test(storedRef) ? storedRef : "");
    if (savedRef) {
      if (document.getElementById("regCaCode")) document.getElementById("regCaCode").value = savedRef;
      if (document.getElementById("billingCaCode")) document.getElementById("billingCaCode").value = savedRef;
    }

    const reqView = params.get("view");
    if (reqView && VIEW_TITLES[reqView]) window.switchView(reqView);

    // TallyPrime Security Startup Stage: NEVER auto-expose accounting workspace or balances without login/PIN
    setAppLocked(true);
    if (session && session.mode === "tenant" && session.activeCompanyId) {
      renderAll();
      refreshStorageProtectionUI();
      window.lockVaultPrivacyScreen(true);
    } else {
      session = null;
      saveSession();
      renderAll();
      refreshStorageProtectionUI();
      window.openAuthModal();
    }
  });
})();
