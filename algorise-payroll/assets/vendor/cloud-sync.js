/**
 * Algorise PeopleOS - Real-Time Cross-Device Cloud Auto-Sync Engine
 * Syncs employees (with photos & Aadhaar), dated/shifted punches, edits, deletions (tombstones),
 * daily muster, shifts, role accounts, canteen, payroll, and stock seamlessly across phones & desktop.
 */
(function () {
  'use strict';

  const API_BASE = (typeof window !== 'undefined' && window.location && (window.location.hostname === '127.0.0.1' || window.location.hostname === 'localhost') && window.location.port === '8000')
    ? `${window.location.origin}/api/v1`
    : 'https://algorise-ai-backend.onrender.com/api/v1';

  const WORKSPACE_ID = 'jmfu2_process_house';
  const VER_KEY = 'algorise_cloud_sync_ver_v1';
  const DIRTY_KEY = 'algorise_cloud_sync_dirty_v1';
  const DELETED_PUNCHES_KEY = 'algorise_deleted_punches_v1';

  const KEY_MAP = {
    roster: { storageKey: 'algorise_employee_roster_v1', type: 'array', idField: 'code' },
    punches: { storageKey: 'algorise_punches', type: 'array', idField: 'id' },
    deletedPunchIds: { storageKey: DELETED_PUNCHES_KEY, type: 'tombstones' },
    dailyMuster: { storageKey: 'algorise_daily_muster_v1', type: 'muster' },
    shifts: { storageKey: 'algorise_office_shifts_v1', type: 'array', idField: 'id' },
    userAccounts: { storageKey: 'algorise_user_accounts_v1', type: 'array', idField: 'id' },
    attendanceSettings: { storageKey: 'algorise_attendance_settings_v1', type: 'object' },
    canteenLogs: { storageKey: 'algorise_canteen_logs_v1', type: 'array', idField: 'id' },
    leaves: { storageKey: 'algorise_leaves_v1', type: 'array', idField: 'id' },
    payrollRecords: { storageKey: 'algorise_payroll_records_v3', type: 'array', idField: 'empCode' },
    advances: { storageKey: 'algorise_payroll_advances_v1', type: 'array', idField: 'id' },
    loans: { storageKey: 'algorise_payroll_loans_v1', type: 'array', idField: 'id' },
    stockInventory: { storageKey: 'algorise_stock_inventory_v1', type: 'array', idField: 'sku' },
    stockInward: { storageKey: 'algorise_stock_inward_v1', type: 'array', idField: 'id' },
    stockOutward: { storageKey: 'algorise_stock_outward_v1', type: 'array', idField: 'id' }
  };

  let pushTimer = null;
  let syncInFlight = false;
  let pollTimer = null;
  let lastStatus = { state: 'idle', label: 'Ready' };

  function safeReadJson(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      if (raw) return JSON.parse(raw);
    } catch (e) {}
    return fallback;
  }

  function safeWriteJson(key, val) {
    try {
      localStorage.setItem(key, JSON.stringify(val));
      return true;
    } catch (e) {
      return false;
    }
  }

  function getSession() {
    return safeReadJson('algorise_session', null) ||
      (() => { try { return JSON.parse(sessionStorage.getItem('algorise_session') || 'null'); } catch (e) { return null; } })();
  }

  function getSyncToken() {
    const s = getSession();
    return (s && s.syncToken) || '';
  }

  function getActorName() {
    const s = getSession();
    return (s && s.user && (s.user.email || s.user.name)) || 'device';
  }

  function setStatus(stateName, label) {
    lastStatus = { state: stateName, label: label || stateName };
    try {
      document.querySelectorAll('[data-alg-sync-badge]').forEach(el => {
        el.textContent = lastStatus.label;
        el.dataset.syncState = stateName;
        if (stateName === 'synced') {
          el.style.background = '#ecfdf5';
          el.style.color = '#047857';
          el.style.borderColor = '#a7f3d0';
        } else if (stateName === 'syncing') {
          el.style.background = '#eff6ff';
          el.style.color = '#1d4ed8';
          el.style.borderColor = '#bfdbfe';
        } else if (stateName === 'offline' || stateName === 'error') {
          el.style.background = '#fffbeb';
          el.style.color = '#b45309';
          el.style.borderColor = '#fde68a';
        } else {
          el.style.background = '#f8fafc';
          el.style.color = '#475569';
          el.style.borderColor = '#cbd5e1';
        }
      });
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('algorise:sync-status', { detail: lastStatus }));
      }
    } catch (e) {}
  }

  function recTs(rec) {
    if (!rec || typeof rec !== 'object') return 0;
    for (const k of ['_ts', 'timestamp', 'deletedAt']) {
      if (typeof rec[k] === 'number' && rec[k] > 0) return rec[k];
    }
    for (const k of ['editedAt', 'updatedAt', 'aadhaarUploadedAt']) {
      if (typeof rec[k] === 'string' && rec[k]) {
        const ms = Date.parse(rec[k]);
        if (!Number.isNaN(ms)) return ms;
      }
    }
    return 0;
  }

  function mergeArrayById(localArr, remoteArr, idField) {
    const map = new Map();
    const order = [];
    for (const item of (Array.isArray(remoteArr) ? remoteArr : [])) {
      if (!item || typeof item !== 'object') continue;
      const k = String(item[idField] || '').trim();
      if (!k) continue;
      map.set(k, Object.assign({}, item));
      order.push(k);
    }
    for (const item of (Array.isArray(localArr) ? localArr : [])) {
      if (!item || typeof item !== 'object') continue;
      const k = String(item[idField] || '').trim();
      if (!k) continue;
      if (!map.has(k)) {
        map.set(k, Object.assign({}, item));
        order.unshift(k);
      } else {
        const cur = map.get(k);
        if (recTs(item) >= recTs(cur)) {
          const merged = Object.assign({}, cur, item);
          if ('photoDataUrl' in item) {
            if (item.photoDataUrl === '' && Number(item._photoTs || 0) < Number(cur._photoTs || 0)) {
              merged.photoDataUrl = cur.photoDataUrl || '';
            }
          } else if (cur.photoDataUrl) {
            merged.photoDataUrl = cur.photoDataUrl;
          }
          map.set(k, merged);
        }
      }
    }
    return order.filter(k => map.has(k)).map(k => map.get(k));
  }

  function mergeTombstones(localList, remoteList) {
    const map = new Map();
    for (const src of [remoteList || [], localList || []]) {
      for (const entry of src) {
        if (!entry) continue;
        const id = typeof entry === 'string' ? entry : String(entry.id || '');
        const ts = typeof entry === 'object' ? Number(entry.deletedAt || 0) : 1;
        if (id) map.set(id, Math.max(map.get(id) || 0, ts));
      }
    }
    return [...map.entries()].slice(-500).map(([id, deletedAt]) => ({ id, deletedAt }));
  }

  function applyRemoteState(remoteState) {
    if (!remoteState || typeof remoteState !== 'object') return false;
    let updatedAny = false;
    const prevSnapshot = {};
    for (const k of Object.keys(KEY_MAP)) {
      prevSnapshot[k] = localStorage.getItem(KEY_MAP[k].storageKey) || '';
    }

    const mergedTombs = mergeTombstones(
      safeReadJson(DELETED_PUNCHES_KEY, []),
      remoteState.deletedPunchIds || []
    );
    const tombSet = new Map(mergedTombs.map(x => [x.id, Number(x.deletedAt || 0)]));
    if (mergedTombs.length) {
      safeWriteJson(DELETED_PUNCHES_KEY, mergedTombs);
    }

    for (const [field, spec] of Object.entries(KEY_MAP)) {
      if (field === 'deletedPunchIds') continue;
      if (!(field in remoteState) || remoteState[field] == null) continue;

      if (spec.type === 'array') {
        const localArr = safeReadJson(spec.storageKey, []);
        let merged = mergeArrayById(localArr, remoteState[field], spec.idField);
        if (field === 'punches' && tombSet.size) {
          merged = merged.filter(p => !tombSet.has(p.id) || recTs(p) > (tombSet.get(p.id) || 0));
          merged.sort((a, b) => Number(b.timestamp || 0) - Number(a.timestamp || 0));
        }
        safeWriteJson(spec.storageKey, merged);
      } else if (spec.type === 'muster') {
        const localM = safeReadJson(spec.storageKey, {});
        const outM = Object.assign({}, localM);
        for (const [dKey, rows] of Object.entries(remoteState[field] || {})) {
          if (Array.isArray(rows)) {
            outM[dKey] = mergeArrayById(outM[dKey] || [], rows, 'code');
          }
        }
        safeWriteJson(spec.storageKey, outM);
      } else if (spec.type === 'object') {
        const localObj = safeReadJson(spec.storageKey, {});
        safeWriteJson(spec.storageKey, Object.assign({}, localObj, remoteState[field]));
      }
      if ((localStorage.getItem(spec.storageKey) || '') !== prevSnapshot[field]) {
        updatedAny = true;
      }
    }

    if (updatedAny && typeof window !== 'undefined') {
      try {
        window.dispatchEvent(new CustomEvent('algorise:cloud-synced', { detail: { updated: true } }));
      } catch (e) {}
    }
    return updatedAny;
  }

  function collectLocalState() {
    const sess = getSession();
    const roleKey = (sess && sess.user && sess.user.roleKey) || 'employee';
    const isPriv = roleKey === 'developer' || roleKey === 'admin' || roleKey === 'manager';
    const state = {};
    for (const [field, spec] of Object.entries(KEY_MAP)) {
      if (!isPriv && (field === 'userAccounts' || field === 'payrollRecords' || field === 'advances' || field === 'loans' || field === 'attendanceSettings')) {
        continue;
      }
      const val = safeReadJson(spec.storageKey, null);
      if (val !== null) state[field] = val;
    }
    return state;
  }

  async function authenticate(userId, password) {
    const resp = await fetch(`${API_BASE}/hrms/portal-auth`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        workspace_id: WORKSPACE_ID,
        user_id: String(userId || '').trim(),
        password: String(password || '')
      })
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const err = new Error(data.detail || `HTTP ${resp.status}`);
      err.status = resp.status;
      throw err;
    }
    return data;
  }

  async function pullNow(forceFull) {
    const tok = getSyncToken();
    if (!tok) {
      setStatus('local', 'Sign in to Sync');
      return null;
    }
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      setStatus('offline', 'Offline Queue');
      return null;
    }
    if (syncInFlight) return null;
    syncInFlight = true;
    try {
      const curVer = forceFull ? 0 : Number(localStorage.getItem(VER_KEY) || 0);
      const url = `${API_BASE}/hrms/portal-sync?workspace_id=${encodeURIComponent(WORKSPACE_ID)}&since_version=${curVer}`;
      const resp = await fetch(url, {
        method: 'GET',
        headers: { Authorization: `Bearer ${tok}` }
      });
      if (resp.status === 401) {
        setStatus('error', 'Re-login to Sync');
        return null;
      }
      if (!resp.ok) {
        setStatus('offline', 'Sync Retry');
        return null;
      }
      const data = await resp.json();
      if (data.version === 0) {
        // Server empty — push current local records once to seed cloud workspace
        syncInFlight = false;
        return await pushNow();
      }
      if (data.changed && data.state) {
        applyRemoteState(data.state);
      }
      if (data.version) {
        localStorage.setItem(VER_KEY, String(data.version));
      }
      setStatus('synced', 'Synced • Live');
      if (localStorage.getItem(DIRTY_KEY) === '1') {
        syncInFlight = false;
        return await pushNow();
      }
      return data;
    } catch (e) {
      setStatus('offline', 'Offline Queue');
      return null;
    } finally {
      syncInFlight = false;
    }
  }

  async function pushNow() {
    const tok = getSyncToken();
    if (!tok) {
      setStatus('local', 'Local Mode');
      return null;
    }
    try { localStorage.setItem(DIRTY_KEY, '1'); } catch (e) {}
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      setStatus('offline', 'Offline Queue');
      return null;
    }
    if (syncInFlight) {
      schedulePush();
      return null;
    }
    syncInFlight = true;
    setStatus('syncing', 'Syncing...');
    try {
      const curVer = Number(localStorage.getItem(VER_KEY) || 0);
      const resp = await fetch(`${API_BASE}/hrms/portal-sync`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${tok}`
        },
        body: JSON.stringify({
          workspace_id: WORKSPACE_ID,
          client_version: curVer,
          updated_by: getActorName(),
          state: collectLocalState()
        })
      });
      if (!resp.ok) {
        setStatus(resp.status === 401 ? 'error' : 'offline', resp.status === 401 ? 'Re-login to Sync' : 'Sync Retry');
        return null;
      }
      const data = await resp.json();
      localStorage.removeItem(DIRTY_KEY);
      if (data.state) applyRemoteState(data.state);
      if (data.version) localStorage.setItem(VER_KEY, String(data.version));
      setStatus('synced', 'Synced • Live');
      return data;
    } catch (e) {
      setStatus('offline', 'Offline Queue');
      return null;
    } finally {
      syncInFlight = false;
    }
  }

  function schedulePush() {
    try { localStorage.setItem(DIRTY_KEY, '1'); } catch (e) {}
    clearTimeout(pushTimer);
    pushTimer = setTimeout(() => { pushNow(); }, 350);
  }

  function startAutoSyncLoop() {
    if (typeof window === 'undefined' || window._algCloudSyncStarted) return;
    window._algCloudSyncStarted = true;

    const events = [
      'algorise:roster',
      'algorise:punch',
      'algorise:muster',
      'algorise:accounts',
      'algorise:payroll',
      'algorise:stock',
      'algorise:canteen',
      'algorise:settings'
    ];
    events.forEach(evName => {
      window.addEventListener(evName, () => { schedulePush(); });
    });

    window.addEventListener('online', () => {
      if (localStorage.getItem(DIRTY_KEY) === '1') pushNow();
      else pullNow();
    });
    window.addEventListener('focus', () => { pullNow(); });
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') pullNow();
    });

    if (getSyncToken()) {
      setStatus('syncing', 'Syncing...');
      pullNow(true);
    }
    pollTimer = setInterval(() => {
      if (document.visibilityState === 'hidden') return;
      if (getSyncToken()) pullNow(false);
    }, 5000);
  }

  window.AlgoriseCloudSync = {
    API_BASE,
    WORKSPACE_ID,
    authenticate,
    pullNow,
    pushNow,
    syncNow: () => (localStorage.getItem(DIRTY_KEY) === '1' ? pushNow() : pullNow(true)),
    schedulePush,
    getStatus: () => lastStatus,
    startAutoSyncLoop
  };

  if (typeof document !== 'undefined') {
    document.addEventListener('DOMContentLoaded', startAutoSyncLoop);
  }
})();
