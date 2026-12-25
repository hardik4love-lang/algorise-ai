/**
 * Algorise BooksOS — Offline-First Snapshot Persistence, Chronological Sync Outbox & PWA Install
 */
(function () {
  "use strict";

  const DB_NAME = "algorise_booksos_offline_db";
  const DB_VERSION = 1;
  const STORE_SNAPSHOTS = "snapshots";
  const STORE_OUTBOX = "outbox";
  const SNAPSHOT_FALLBACK_PREFIX = "booksos_snap_v1_";
  const OUTBOX_FALLBACK_KEY = "booksos_outbox_v1";

  let dbPromise = null;
  let isFlushing = false;
  let deferredInstallPrompt = null;

  function openDb() {
    if (!("indexedDB" in window)) return Promise.resolve(null);
    if (dbPromise) return dbPromise;
    dbPromise = new Promise((resolve) => {
      try {
        const req = indexedDB.open(DB_NAME, DB_VERSION);
        req.onupgradeneeded = (ev) => {
          const db = ev.target.result;
          if (!db.objectStoreNames.contains(STORE_SNAPSHOTS)) {
            db.createObjectStore(STORE_SNAPSHOTS, { keyPath: "companyId" });
          }
          if (!db.objectStoreNames.contains(STORE_OUTBOX)) {
            db.createObjectStore(STORE_OUTBOX, { keyPath: "id" });
          }
        };
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => resolve(null);
      } catch (_err) {
        resolve(null);
      }
    });
    return dbPromise;
  }

  function idbTx(storeName, mode, fn) {
    return openDb().then((db) => {
      if (!db) return null;
      return new Promise((resolve, reject) => {
        try {
          const tx = db.transaction(storeName, mode);
          const store = tx.objectStore(storeName);
          const req = fn(store);
          tx.oncomplete = () => resolve(req && req.result !== undefined ? req.result : true);
          tx.onerror = () => reject(tx.error || new Error("IndexedDB transaction error"));
        } catch (err) {
          reject(err);
        }
      });
    });
  }

  let outboxCountHint = null;
  let lastSnapshotTimer = null;

  async function saveSnapshot(companyId, payload) {
    if (!companyId || !payload) return;
    const compactBoot = payload.boot ? { ...payload.boot } : undefined;
    if (compactBoot && compactBoot.plans) delete compactBoot.plans;
    const record = {
      companyId,
      boot: compactBoot,
      auditBlocks: payload.auditBlocks || [],
      savedAt: new Date().toISOString(),
    };
    const writeFn = async () => {
      try {
        const done = await idbTx(STORE_SNAPSHOTS, "readwrite", (s) => s.put(record));
        if (done) return;
      } catch (_err) {}
      try {
        localStorage.setItem(SNAPSHOT_FALLBACK_KEY_SAFE(companyId), JSON.stringify(record));
      } catch (_err) {}
    };
    if (lastSnapshotTimer) clearTimeout(lastSnapshotTimer);
    return new Promise((resolve) => {
      lastSnapshotTimer = setTimeout(() => { lastSnapshotTimer = null; writeFn().then(resolve); }, 180);
    });
  }
  function SNAPSHOT_FALLBACK_KEY_SAFE(cid) { return SNAPSHOT_FALLBACK_PREFIX + cid; }

  async function loadSnapshot(companyId) {
    if (!companyId) return null;
    try {
      const rec = await idbTx(STORE_SNAPSHOTS, "readonly", (s) => s.get(companyId));
      if (rec && rec.boot) return rec;
    } catch (_err) {}
    try {
      const raw = localStorage.getItem(SNAPSHOT_FALLBACK_PREFIX + companyId);
      return raw ? JSON.parse(raw) : null;
    } catch (_err) {
      return null;
    }
  }

  async function listOutbox() {
    try {
      const rows = await idbTx(STORE_OUTBOX, "readonly", (s) => s.getAll());
      if (Array.isArray(rows)) {
        outboxCountHint = rows.length;
        return rows.sort((a, b) => String(a.createdAt || "").localeCompare(String(b.createdAt || "")));
      }
    } catch (_err) {}
    try {
      const raw = localStorage.getItem(OUTBOX_FALLBACK_KEY);
      const rows = raw ? JSON.parse(raw) : [];
      outboxCountHint = rows.length;
      return rows.sort((a, b) => String(a.createdAt || "").localeCompare(String(b.createdAt || "")));
    } catch (_err) {
      return [];
    }
  }

  async function putOutboxItem(item) {
    let saved = false;
    try {
      const done = await idbTx(STORE_OUTBOX, "readwrite", (s) => s.put(item));
      if (done) saved = true;
    } catch (_err) {}
    if (!saved) {
      try {
        const rows = await listOutbox();
        const idx = rows.findIndex((r) => r.id === item.id);
        if (idx >= 0) rows[idx] = item;
        else rows.push(item);
        localStorage.setItem(OUTBOX_FALLBACK_KEY, JSON.stringify(rows));
        saved = true;
      } catch (_err) {}
    }
    if (!saved) {
      throw new Error("Offline browser storage is unavailable or full (exit Private/Incognito mode or connect to save safely).");
    }
    outboxCountHint = (outboxCountHint || 0) + 1;
  }

  async function deleteOutboxItem(id) {
    if (outboxCountHint && outboxCountHint > 0) outboxCountHint -= 1;
    try {
      const done = await idbTx(STORE_OUTBOX, "readwrite", (s) => s.delete(id));
      if (done) return;
    } catch (_err) {}
    try {
      const rows = (await listOutbox()).filter((r) => r.id !== id);
      localStorage.setItem(OUTBOX_FALLBACK_KEY, JSON.stringify(rows));
    } catch (_err) {}
  }

  function isOfflineQueueable(path, options) {
    const method = String((options && options.method) || "GET").toUpperCase();
    if (!["POST", "PUT"].includes(method)) return false;
    if (!options || !options.body || options.body instanceof FormData) return false;
    if (!path || !path.startsWith("/accounting/companies/")) return false;
    // Never queue security/auth/payment/audit-sensitive operations offline
    const blocked = [
      "/verify-pin",
      "/change-pin",
      "/billing/",
      "/vault/",
      "/import/",
      "/import-",
      "/staff/login",
      "/staff-login",
      "/users",
      "/cancel",
      "/regularize",
      "/convert",
      "/split-fy",
      "/einvoice",
      "/migrate/",
    ];
    if (method === "PUT" && /\/vouchers\/[^/]+$/.test(path)) return false;
    return !blocked.some((b) => path.includes(b));
  }

  function buildOptimisticResult(path, payload, queueId, coreState) {
    const today = new Date().toISOString().slice(0, 10);
    if (path.endsWith("/invoices/itemized")) {
      const items = Array.isArray(payload.items) ? payload.items : [];
      const compState = (coreState && coreState.company && coreState.company.stateCode) || "24";
      let partyGstin = String(payload.party_gstin || "").trim().toUpperCase();
      if (!partyGstin && coreState && Array.isArray(coreState.ledgers)) {
        const matchedParty = coreState.ledgers.find((l) => l.name === payload.party_name);
        if (matchedParty && matchedParty.gstin) partyGstin = matchedParty.gstin;
      }
      const partyState = String(payload.party_state_code || (partyGstin.length >= 2 ? partyGstin.slice(0, 2) : compState)).padStart(2, "0");
      const isInter = partyState !== String(compState).padStart(2, "0");
      let taxable = 0;
      let cgst = 0;
      let sgst = 0;
      let igst = 0;
      const itemLines = [];
      for (const it of items) {
        const qty = Number(it.qty || 0);
        const rate = Number(it.rate || 0);
        const disc = Math.min(100, Math.max(0, Number(it.discount_pct || 0)));
        const gstRate = Number(it.gst_rate || 0);
        const sub = Math.round(qty * rate * (1 - disc / 100) * 100) / 100;
        const tax = Math.round(((sub * gstRate) / 100) * 100) / 100;
        const c = isInter ? 0 : Math.round((tax / 2) * 100) / 100;
        const s = isInter ? 0 : Math.round((tax - c) * 100) / 100;
        const i = isInter ? tax : 0;
        taxable += sub;
        cgst += c;
        sgst += s;
        igst += i;
        itemLines.push({
          item_name: it.item_name || "Item",
          hsn_code: it.hsn_code || "5407",
          qty: qty.toFixed(2),
          unit: it.unit || "Nos",
          rate: rate.toFixed(2),
          discount_pct: disc.toFixed(2),
          taxable_value: sub.toFixed(2),
          gst_rate: gstRate.toFixed(2),
          cgst: c.toFixed(2),
          sgst: s.toFixed(2),
          igst: i.toFixed(2),
          line_total: (sub + tax).toFixed(2),
        });
      }
      const extraAmt = Math.max(0, Math.round(Number(payload.extra_charges || 0) * 100) / 100);
      const extraLabel = String(payload.extra_charges_label || "Shipping & Packing Charges").slice(0, 64);
      const rawTotal = Math.round((taxable + cgst + sgst + igst + extraAmt) * 100) / 100;
      const total = payload.auto_round_off ? Math.round(rawTotal) : rawTotal;
      const roundDiff = Math.round((total - rawTotal) * 100) / 100;
      const vType = payload.voucher_type || "SALES";
      const isCreditParty = vType === "PURCHASE" || vType === "CREDIT_NOTE";
      const baseLedger = vType === "PURCHASE" || vType === "DEBIT_NOTE" ? "Purchase GST" : "Sales GST";
      const partySide = isCreditParty ? "CR" : "DR";
      const baseSide = isCreditParty ? "DR" : "CR";
      const isInputTax = vType === "PURCHASE" || vType === "DEBIT_NOTE";
      const entries = [
        { ledgerName: payload.party_name || "Customer", drCr: partySide, amountPaise: Math.round(total * 100), billRef: payload.voucher_no || "" },
        { ledgerName: baseLedger, drCr: baseSide, amountPaise: Math.round(taxable * 100), billRef: "" },
      ];
      if (isInter && igst > 0) {
        entries.push({ ledgerName: isInputTax ? "IGST Input" : "IGST Output", drCr: baseSide, amountPaise: Math.round(igst * 100), billRef: "" });
      } else {
        if (cgst > 0) entries.push({ ledgerName: isInputTax ? "CGST Input" : "CGST Output", drCr: baseSide, amountPaise: Math.round(cgst * 100), billRef: "" });
        if (sgst > 0) entries.push({ ledgerName: isInputTax ? "SGST Input" : "SGST Output", drCr: baseSide, amountPaise: Math.round(sgst * 100), billRef: "" });
      }
      if (extraAmt > 0) {
        entries.push({ ledgerName: extraLabel, drCr: baseSide, amountPaise: Math.round(extraAmt * 100), billRef: "" });
      }
      if (roundDiff !== 0) {
        entries.push({ ledgerName: "Round Off", drCr: roundDiff > 0 ? baseSide : partySide, amountPaise: Math.round(Math.abs(roundDiff) * 100), billRef: "" });
      }
      return {
        voucher_id: queueId,
        voucher_type: vType,
        voucher_no: payload.voucher_no || "OFFLINE-INV",
        total_amount: total.toFixed(2),
        queued_offline: true,
        stockDeltas: itemLines.map((l) => ({
          item_name: l.item_name,
          deltaQty: (vType === "PURCHASE" || vType === "CREDIT_NOTE" ? 1 : -1) * Number(l.qty || 0),
        })),
        localVoucher: {
          id: queueId,
          voucherNo: payload.voucher_no || "OFFLINE-INV",
          voucherType: vType,
          date: payload.voucher_date || today,
          narration: `[QUEUED OFFLINE] ${payload.narration || payload.party_name || "Itemized Invoice"}`,
          status: "QUEUED_OFFLINE",
          isPdc: false,
          pdcDate: "",
          partyName: payload.party_name || "Customer",
          partyGstin,
          itemLines,
          totals: {
            taxable_value: taxable.toFixed(2),
            cgst: cgst.toFixed(2),
            sgst: sgst.toFixed(2),
            igst: igst.toFixed(2),
            extra_charges: extraAmt.toFixed(2),
            extra_charges_label: extraLabel,
            round_off: roundDiff.toFixed(2),
            grand_total: total.toFixed(2),
          },
          entries,
        },
      };
    }
    if (path.endsWith("/vouchers") || path.endsWith("/vouchers/pro")) {
      const entries = Array.isArray(payload.entries) ? payload.entries : [];
      return {
        voucher_id: queueId,
        voucher_no: payload.voucher_no || "OFFLINE-VCH",
        queued_offline: true,
        localVoucher: {
          id: queueId,
          voucherNo: payload.voucher_no || "OFFLINE-VCH",
          voucherType: payload.voucher_type || "JOURNAL",
          date: payload.voucher_date || today,
          narration: `[QUEUED OFFLINE] ${payload.narration || "Offline Voucher"}`,
          status: "QUEUED_OFFLINE",
          isPdc: Boolean(payload.is_pdc),
          pdcDate: payload.pdc_date || "",
          entries: entries.map((e) => ({
            ledgerName: e.ledger_name || e.ledgerName || "Cash",
            drCr: e.dr_cr || e.drCr || "DR",
            amountPaise: Math.round(Number(e.amount || 0) * 100),
            billRef: e.bill_ref || "",
          })),
        },
      };
    }
    if (path.endsWith("/ledgers")) {
      return {
        queued_offline: true,
        localLedger: {
          name: payload.name,
          parentGroup: payload.parent_group || "Indirect Expenses",
          nature: "ASSET",
          gstin: payload.gstin || "",
          msmeCategory: payload.msme_category || "NONE",
          openingPaise: Math.round(Number(payload.opening_balance || 0) * 100),
          openingDrCr: payload.opening_dr_cr || "DR",
        },
      };
    }
    if (path.endsWith("/stock-items")) {
      return {
        queued_offline: true,
        localStockItem: {
          name: payload.name,
          barcode: payload.barcode || "",
          hsn_code: payload.hsn_code || "",
          base_unit: payload.base_unit || "Nos",
          gst_rate: Number(payload.gst_rate || 5),
          selling_rate: Number(payload.selling_rate || 0),
          purchase_rate: Number(payload.purchase_rate || 0),
          opening_qty: Number(payload.opening_qty || 0),
          closing_qty: Number(payload.opening_qty || 0),
        },
      };
    }
    return { queued_offline: true };
  }

  function applyStockDeltas(st, deltas) {
    if (!Array.isArray(deltas) || !Array.isArray(st.stockItems)) return;
    for (const d of deltas) {
      const it = st.stockItems.find((s) => String(s.name || "").toLowerCase() === String(d.item_name || "").toLowerCase());
      if (it) {
        const cur = Number(it.closing_qty ?? it.opening_qty ?? 0);
        it.closing_qty = Number((cur + Number(d.deltaQty || 0)).toFixed(2));
      }
    }
  }

  async function handleOfflineMutation(companyId, path, options) {
    if (!isOfflineQueueable(path, options)) return null;
    let payload = {};
    try {
      payload = JSON.parse(String(options.body));
    } catch (_err) {
      return null;
    }
    const queueId = `offline_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
    const method = String((options && options.method) || "POST").toUpperCase();
    const item = {
      id: queueId,
      companyId: companyId || "",
      path,
      method,
      bodyJson: String(options.body),
      label: payload.voucher_no || payload.name || payload.business_name || path.split("/").slice(-1)[0],
      createdAt: new Date().toISOString(),
      attempts: 0,
      lastError: "",
    };
    await putOutboxItem(item);
    const core = window.BooksCore;
    const coreState = core && typeof core.getState === "function" ? core.getState() : null;
    const optimistic = buildOptimisticResult(path, payload, queueId, coreState);
    applyOptimisticToCoreState(optimistic);
    await refreshStatusUi();
    return optimistic;
  }

  function applyOptimisticToCoreState(optimistic) {
    const core = window.BooksCore;
    if (!core || typeof core.getState !== "function") return;
    const st = core.getState();
    if (!st) return;
    if (optimistic.localVoucher && Array.isArray(st.vouchers)) {
      st.vouchers.unshift(optimistic.localVoucher);
    }
    if (optimistic.localLedger && Array.isArray(st.ledgers)) {
      if (!st.ledgers.some((l) => l.name === optimistic.localLedger.name)) {
        st.ledgers.push(optimistic.localLedger);
      }
    }
    if (optimistic.localStockItem && Array.isArray(st.stockItems)) {
      if (!st.stockItems.some((s) => s.name === optimistic.localStockItem.name)) {
        st.stockItems.push(optimistic.localStockItem);
      }
    }
    if (optimistic.stockDeltas) {
      applyStockDeltas(st, optimistic.stockDeltas);
    }
    if (typeof core.renderAll === "function") core.renderAll();
  }

  async function mergeQueuedVouchersIntoState(companyId, st) {
    if (!companyId || !st || !Array.isArray(st.vouchers)) return;
    const rows = await listOutbox();
    for (const r of rows) {
      if (r.companyId !== companyId) continue;
      try {
        const payload = JSON.parse(r.bodyJson);
        const opt = buildOptimisticResult(r.path, payload, r.id, st);
        if (opt.localLedger && Array.isArray(st.ledgers) && !st.ledgers.some((l) => l.name === opt.localLedger.name)) {
          st.ledgers.push(opt.localLedger);
        }
        if (opt.localStockItem && Array.isArray(st.stockItems) && !st.stockItems.some((s) => s.name === opt.localStockItem.name)) {
          st.stockItems.push(opt.localStockItem);
        }
        if (opt.localVoucher && !st.vouchers.some((v) => v.id === r.id)) {
          st.vouchers.unshift(opt.localVoucher);
          if (opt.stockDeltas) applyStockDeltas(st, opt.stockDeltas);
        }
      } catch (_err) {}
    }
  }

  async function flushOutbox(forceRetry = false) {
    if (isFlushing) return { flushed: 0, remaining: 0, errors: 0 };
    if (navigator.onLine === false) {
      await refreshStatusUi();
      return { flushed: 0, remaining: (await listOutbox()).length, errors: 0 };
    }
    const core = window.BooksCore;
    const base = core && typeof core.resolveApiBase === "function" ? core.resolveApiBase() : "/api/v1";
    const items = await listOutbox();
    if (!items.length) {
      await refreshStatusUi();
      return { flushed: 0, remaining: 0, errors: 0 };
    }

    isFlushing = true;
    await refreshStatusUi(true);
    let flushed = 0;
    let errors = 0;
    let session = null;
    try {
      session = JSON.parse(localStorage.getItem("algorise_books_session_v2") || "null");
    } catch (_e) {}

    try {
      for (const item of items) {
        if (!forceRetry && item.lastError && item.attempts >= 3) {
          errors += 1;
          continue;
        }
        const headers = { "Content-Type": "application/json" };
        if (session && session.apiKey) headers["X-Algorise-Key"] = session.apiKey;
        if (window.__tallyStaffToken) headers["X-Books-Staff-Token"] = window.__tallyStaffToken;

        try {
          const resp = await fetch(`${base}${item.path}`, {
            method: item.method,
            headers,
            body: item.bodyJson,
          });
          if (resp.ok) {
            await deleteOutboxItem(item.id);
            flushed += 1;
          } else if (resp.status >= 400 && resp.status < 500) {
            const txt = await resp.text();
            item.attempts = forceRetry ? 1 : Number(item.attempts || 0) + 1;
            item.lastError = txt || `HTTP ${resp.status}`;
            await putOutboxItem(item);
            errors += 1;
          } else {
            break;
          }
        } catch (_netErr) {
          break;
        }
      }
    } finally {
      isFlushing = false;
    }

    const remaining = (await listOutbox()).length;
    await refreshStatusUi();
    if (flushed > 0) {
      if (core && typeof core.syncWithBackend === "function") {
        try {
          await core.syncWithBackend();
        } catch (_e) {}
      }
      if (typeof window.autoPushCloudMirrorIfEnabled === "function") {
        window.autoPushCloudMirrorIfEnabled();
      }
    }
    return { flushed, remaining, errors };
  }

  async function refreshStatusUi(syncingNow = false) {
    const pill = document.getElementById("offlineStatusPill");
    if (!pill) return;
    const rows = await listOutbox();
    const pending = rows.length;
    const blocked = rows.filter((r) => Boolean(r.lastError)).length;
    const online = navigator.onLine !== false;

    if (syncingNow) {
      pill.className = "badge badge-info";
      pill.textContent = `Syncing ${pending}...`;
      pill.title = "Replaying offline queue chronologically";
      return;
    }
    if (blocked > 0) {
      pill.className = "badge badge-danger";
      pill.textContent = `${blocked} Sync Rejected`;
      pill.title = rows.find((r) => r.lastError)?.lastError || "Check account plan or period lock";
      return;
    }
    if (!online && pending > 0) {
      pill.className = "badge badge-warning";
      pill.textContent = `Offline · ${pending} Queued`;
      pill.title = "Saved safely in IndexedDB. Will auto-sync when online.";
      return;
    }
    if (!online) {
      pill.className = "badge badge-warning";
      pill.textContent = "Offline · Ready";
      pill.title = "Offline PWA mode active. Cached ledgers loaded locally.";
      return;
    }
    if (pending > 0) {
      pill.className = "badge badge-warning";
      pill.textContent = `Sync ${pending} Queued`;
      pill.title = "Click to sync pending offline transactions now";
      return;
    }
    pill.className = "badge badge-success";
    pill.textContent = "Offline Ready";
    pill.title = "Installed cache ready; live cloud/local sync healthy";
  }

  function setupPwaInstallAndSw() {
    if ("serviceWorker" in navigator) {
      window.addEventListener("load", () => {
        navigator.serviceWorker
          .register("/algorise-accounting/sw.js", { scope: "/algorise-accounting/" })
          .catch(() => {});
      });
    }

    const installBtn = document.getElementById("installPwaBtn");
    if (!installBtn) return;

    const alreadyStandalone =
      window.matchMedia?.("(display-mode: standalone)").matches ||
      window.navigator.standalone === true;
    const supportsWebInstall = typeof Navigator !== "undefined" && typeof Navigator.prototype.install === "function";

    if (!alreadyStandalone && supportsWebInstall) {
      installBtn.hidden = false;
    }

    window.addEventListener("beforeinstallprompt", (event) => {
      event.preventDefault();
      deferredInstallPrompt = event;
      if (!alreadyStandalone && !supportsWebInstall) {
        installBtn.hidden = false;
      }
    });

    window.addEventListener("appinstalled", () => {
      deferredInstallPrompt = null;
      installBtn.hidden = true;
    });

    installBtn.addEventListener("click", async () => {
      if (installBtn.getAttribute("aria-disabled") === "true") return;
      installBtn.setAttribute("aria-disabled", "true");
      try {
        if (supportsWebInstall) {
          await navigator.install();
          installBtn.hidden = true;
        } else if (deferredInstallPrompt) {
          const promptEv = deferredInstallPrompt;
          deferredInstallPrompt = null;
          await promptEv.prompt();
          const choice = await promptEv.userChoice;
          if (choice && choice.outcome === "accepted") {
            installBtn.hidden = true;
          }
        }
      } catch (_err) {
        // Ignore user AbortError cleanly so retry stays possible
      } finally {
        installBtn.removeAttribute("aria-disabled");
      }
    });
  }

  window.addEventListener("online", () => {
    flushOutbox(true);
    if (typeof window.autoPushCloudMirrorIfEnabled === "function") {
      window.autoPushCloudMirrorIfEnabled();
    }
  });
  window.addEventListener("offline", () => {
    refreshStatusUi();
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && navigator.onLine !== false) {
      flushOutbox(false);
    }
  });
  setInterval(() => {
    if (navigator.onLine === false || isFlushing || outboxCountHint === 0) return;
    listOutbox().then((rows) => {
      if (rows && rows.length > 0) flushOutbox(false);
    });
  }, 30000);

  document.addEventListener("DOMContentLoaded", () => {
    setupPwaInstallAndSw();
    refreshStatusUi();
    const pill = document.getElementById("offlineStatusPill");
    if (pill) {
      pill.addEventListener("click", () => {
        flushOutbox(true);
      });
    }
  });

  window.BooksOffline = {
    saveSnapshot,
    loadSnapshot,
    listOutbox,
    isOfflineQueueable,
    handleOfflineMutation,
    mergeQueuedVouchersIntoState,
    flushOutbox,
    refreshStatusUi,
  };
})();
