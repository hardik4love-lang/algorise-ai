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

  async function saveSnapshot(companyId, payload) {
    if (!companyId || !payload) return;
    const record = {
      companyId,
      boot: payload.boot,
      auditBlocks: payload.auditBlocks || [],
      savedAt: new Date().toISOString(),
    };
    try {
      const done = await idbTx(STORE_SNAPSHOTS, "readwrite", (s) => s.put(record));
      if (done) return;
    } catch (_err) {}
    try {
      localStorage.setItem(SNAPSHOT_FALLBACK_PREFIX + companyId, JSON.stringify(record));
    } catch (_err) {}
  }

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
        return rows.sort((a, b) => String(a.createdAt || "").localeCompare(String(b.createdAt || "")));
      }
    } catch (_err) {}
    try {
      const raw = localStorage.getItem(OUTBOX_FALLBACK_KEY);
      const rows = raw ? JSON.parse(raw) : [];
      return rows.sort((a, b) => String(a.createdAt || "").localeCompare(String(b.createdAt || "")));
    } catch (_err) {
      return [];
    }
  }

  async function putOutboxItem(item) {
    try {
      const done = await idbTx(STORE_OUTBOX, "readwrite", (s) => s.put(item));
      if (done) return;
    } catch (_err) {}
    try {
      const rows = await listOutbox();
      const idx = rows.findIndex((r) => r.id === item.id);
      if (idx >= 0) rows[idx] = item;
      else rows.push(item);
      localStorage.setItem(OUTBOX_FALLBACK_KEY, JSON.stringify(rows));
    } catch (_err) {}
  }

  async function deleteOutboxItem(id) {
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

  function buildOptimisticResult(path, payload, queueId) {
    const today = new Date().toISOString().slice(0, 10);
    if (path.endsWith("/invoices/itemized")) {
      const items = Array.isArray(payload.items) ? payload.items : [];
      let total = 0;
      for (const it of items) {
        const sub = Number(it.qty || 0) * Number(it.rate || 0);
        total += sub + (sub * Number(it.gst_rate || 0)) / 100;
      }
      return {
        voucher_id: queueId,
        voucher_type: payload.voucher_type || "SALES",
        voucher_no: payload.voucher_no || "OFFLINE-INV",
        total_amount: total.toFixed(2),
        queued_offline: true,
        localVoucher: {
          id: queueId,
          voucherNo: payload.voucher_no || "OFFLINE-INV",
          voucherType: payload.voucher_type || "SALES",
          date: payload.voucher_date || today,
          narration: `[QUEUED OFFLINE] ${payload.narration || payload.party_name || "Itemized Invoice"}`,
          status: "QUEUED_OFFLINE",
          isPdc: false,
          pdcDate: "",
          entries: [
            { ledgerName: payload.party_name || "Customer", drCr: "DR", amountPaise: Math.round(total * 100), billRef: payload.voucher_no || "" },
            { ledgerName: "Sales GST", drCr: "CR", amountPaise: Math.round(total * 100), billRef: "" },
          ],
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
    const optimistic = buildOptimisticResult(path, payload, queueId);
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
      st.stockItems.push(optimistic.localStockItem);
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
        const opt = buildOptimisticResult(r.path, payload, r.id);
        if (opt.localVoucher && !st.vouchers.some((v) => v.id === r.id)) {
          st.vouchers.unshift(opt.localVoucher);
        }
        if (opt.localLedger && Array.isArray(st.ledgers) && !st.ledgers.some((l) => l.name === opt.localLedger.name)) {
          st.ledgers.push(opt.localLedger);
        }
        if (opt.localStockItem && Array.isArray(st.stockItems) && !st.stockItems.some((s) => s.name === opt.localStockItem.name)) {
          st.stockItems.push(opt.localStockItem);
        }
      } catch (_err) {}
    }
  }

  async function flushOutbox() {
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
        if (item.lastError && item.attempts >= 3) {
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
            item.attempts = Number(item.attempts || 0) + 1;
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
    if (flushed > 0 && core && typeof core.syncWithBackend === "function") {
      try {
        await core.syncWithBackend();
      } catch (_e) {}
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
    flushOutbox();
  });
  window.addEventListener("offline", () => {
    refreshStatusUi();
  });

  document.addEventListener("DOMContentLoaded", () => {
    setupPwaInstallAndSw();
    refreshStatusUi();
    const pill = document.getElementById("offlineStatusPill");
    if (pill) {
      pill.addEventListener("click", () => {
        flushOutbox();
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
