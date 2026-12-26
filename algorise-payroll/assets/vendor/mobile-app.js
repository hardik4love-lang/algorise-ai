/**
 * Algorise PeopleOS - Mobile App (PWA) Controller
 * Provides real RBAC Login/Logout, Manual Punching (Date, Shift, Emp Code/Name Search,
 * Dept, Machine/Clerical, Designation, Hours), Edit/Delete Punches, Punched Name List View,
 * Employee History Inspection, Photo+Aadhaar Onboard, Cam Punch, and Stock/Payroll (role-scoped).
 */
(function () {
  const AUTHORIZED_HASH = '4741a3cecb32cdc3de7b3b543873c608a0a95c6ed1318a6638d7deb9875c4737';

  const ROLE_ACCOUNTS = [
    { roleKey: 'developer', roleLevel: 0, roleLabel: 'Developer (Platform Root)', ids: ['developer@algorise-ai.com', 'dev@algorise-ai.com', 'developer', 'dev'], pass: 'Dev@2026', name: 'Hardik Patel (Lead Developer)', email: 'developer@algorise-ai.com', empCode: 'EMP-001' },
    { roleKey: 'admin', roleLevel: 1, roleLabel: 'Factory Owner (Admin)', ids: ['owner@algorise-ai.com', 'workspace@algorise-ai.com', 'owner', 'admin'], pass: 'Admin@1234', name: 'Factory Owner (Admin)', email: 'owner@algorise-ai.com', empCode: 'EMP-000' },
    { roleKey: 'manager', roleLevel: 2, roleLabel: 'Senior Manager', ids: ['anilraymanga@gmail.com', 'anil', 'anilraymanga', 'manager@algorise-ai.com', 'manager'], pass: 'Anil@1234', passHash: AUTHORIZED_HASH, name: 'Anil Thakker (Senior Manager)', email: 'Anilraymanga@gmail.com', empCode: 'EMP-001' },
    { roleKey: 'incharge', roleLevel: 3, roleLabel: 'Floor In-Charge', ids: ['incharge@algorise-ai.com', 'incharge'], pass: 'Incharge@123', name: 'Aman Sanjay Pandey (In-Charge)', email: 'incharge@algorise-ai.com', empCode: 'EMP-005' },
    { roleKey: 'supervisor', roleLevel: 4, roleLabel: 'Shift Supervisor', ids: ['supervisor', 'superwisor', 'supervisor@algorise-ai.com'], pass: '123456', name: 'Diwakar Ray (Shift Supervisor)', email: 'supervisor', empCode: 'EMP-007' },
    { roleKey: 'employee', roleLevel: 5, roleLabel: 'Employee Self-Service', ids: ['employee@algorise-ai.com', 'employee', '4829', 'emp-002'], pass: 'Employee@123', name: 'Dheeraj Kumar Singh (Employee)', email: 'employee@algorise-ai.com', empCode: 'EMP-002' },
    { roleKey: 'canteen', roleLevel: 6, roleLabel: 'Canteen Operator', ids: ['canteen@algorise-ai.com', 'canteen'], pass: 'Canteen@123', name: 'Maheshbhai Counter #1 (Canteen)', email: 'canteen@algorise-ai.com', empCode: 'EMP-006' }
  ];

  const DEFAULT_DEPTS = [
    'RO PLANT', 'SPOTTING', 'MAINTENANCE', 'GREY LOADING', 'FOLDING',
    'DYEING DEPT (RBC)', 'DYEING DEPT (BM)', 'DYEING DEPT (Y)', 'SECURITY',
    'GREY SIKKA (D)', 'GREY SIKKA (S)', 'GENERAL STAFF', 'COLOUR STORE', 'OFFICE',
    'LABOUR', 'DRUM', 'JET', 'WASHING', 'BOILER & UTILITY', 'ADMINISTRATION'
  ];

  function getDepartmentsList() {
    if (window.AlgoriseAttendance && AlgoriseAttendance.getDepartments) {
      const list = AlgoriseAttendance.getDepartments().filter(d => d.status !== 'Inactive').map(d => d.name);
      if (list.length) return list;
    }
    return DEFAULT_DEPTS.slice();
  }

  const state = {
    session: null,
    activeTab: 'punch',
    masterKind: 'company',
    editingMasterId: null,
    editingPunchId: null,
    editingDraft: null,
    listDate: new Date().toISOString().slice(0, 10),
    listShift: 'ALL',
    listSearch: '',
    empQuery: '',
    selectedEmpCode: '',
    onboardPhotoDataUrl: '',
    onboardState: {},
    camStream: null,
    deferredInstallPrompt: null
  };

  function esc(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function todayIso() {
    return new Date().toISOString().slice(0, 10);
  }

  function assetPrefix() {
    return window.ALGORISE_MOBILE_PREFIX || '';
  }

  function showToast(msg, type) {
    const c = document.getElementById('toastContainer');
    if (!c) return;
    const t = document.createElement('div');
    const bg = type === 'success' ? 'bg-emerald-900 border-emerald-700' : type === 'danger' ? 'bg-rose-900 border-rose-700' : 'bg-slate-900 border-slate-700';
    t.className = `${bg} text-white p-3 rounded-xl shadow-xl text-xs font-bold border flex items-center justify-between pointer-events-auto`;
    t.innerHTML = `<span>${esc(msg)}</span><button type="button" class="text-slate-300 ml-2 font-bold" onclick="this.parentElement.remove()">&times;</button>`;
    c.appendChild(t);
    setTimeout(() => { try { t.remove(); } catch (e) {} }, 3500);
  }

  async function sha256(message) {
    const buf = new TextEncoder().encode(message);
    const hashBuf = await crypto.subtle.digest('SHA-256', buf);
    return Array.from(new Uint8Array(hashBuf)).map(b => b.toString(16).padStart(2, '0')).join('');
  }

  function isLegacyOrExpiredSession(raw) {
    if (!raw || !raw.authenticated || !raw.user) return true;
    if (raw.expiresAt && Date.now() > Number(raw.expiresAt)) return true;
    if (!raw.sessionVer && !raw.syncToken) return true;
    if (raw.user.role === 'Owner / Super Admin' || raw.user.roleLabel === 'Owner / Super Admin') return true;
    return false;
  }

  function readSession() {
    try {
      const raw = JSON.parse(localStorage.getItem('algorise_session') || sessionStorage.getItem('algorise_session') || 'null');
      if (isLegacyOrExpiredSession(raw)) {
        if (raw) clearSession();
        return null;
      }
      return raw;
    } catch (e) {}
    return null;
  }

  function saveSession(sess) {
    try {
      localStorage.setItem('algorise_session', JSON.stringify(sess));
      sessionStorage.setItem('algorise_session', JSON.stringify(sess));
    } catch (e) {}
  }

  function clearSession() {
    try {
      localStorage.removeItem('algorise_session');
      sessionStorage.removeItem('algorise_session');
    } catch (e) {}
  }

  function allowedTabsForRole(roleKey) {
    if (roleKey === 'supervisor') return ['punch', 'punches', 'onboard', 'masters', 'camera'];
    if (roleKey === 'incharge') return ['punch', 'punches', 'onboard', 'camera', 'masters', 'stock'];
    if (roleKey === 'canteen') return ['punches'];
    if (roleKey === 'employee') return ['punches', 'camera'];
    return ['punch', 'punches', 'onboard', 'camera', 'masters', 'stock', 'payroll'];
  }

  function filterRoster(query) {
    const roster = AlgoriseAttendance.getRoster();
    const q = String(query || '').trim().toLowerCase();
    if (!q) return roster;
    const normQ = q.replace(/[-\s]+/g, '');
    const exactLast4 = [];
    const partial = [];
    roster.forEach(e => {
      const code = String(e.code || '').toLowerCase();
      const normCode = code.replace(/[-\s]+/g, '');
      const l4 = String(e.aadhaarLast4 || code.slice(-4)).toLowerCase();
      const nm = String(e.employee || '').toLowerCase();
      const dept = String(e.dept || '').toLowerCase();
      if (l4 === normQ || normCode.endsWith(normQ)) {
        exactLast4.push(e);
      } else if (code.includes(q) || normCode.includes(normQ) || l4.includes(normQ) || nm.includes(q) || dept.includes(q)) {
        partial.push(e);
      }
    });
    return exactLast4.concat(partial);
  }

  function getFilteredPunches(rosterMap) {
    const punches = AlgoriseAttendance.getPunches();
    const q = String(state.listSearch || '').trim().toLowerCase();
    const normQ = q.replace(/[-\s]+/g, '');
    return punches.filter(p => {
      if (state.listDate && (p.date || '') !== state.listDate) return false;
      if (state.listShift !== 'ALL' && (p.shift || '') !== state.listShift) return false;
      if (!q) return true;
      const emp = (rosterMap && rosterMap[p.code]) || {};
      const code = String(p.code || '').toLowerCase();
      const normCode = code.replace(/[-\s]+/g, '');
      const l4 = String(emp.aadhaarLast4 || code.slice(-4)).toLowerCase();
      return (p.employee || '').toLowerCase().includes(q)
        || code.includes(q)
        || normCode.includes(normQ)
        || l4.includes(normQ)
        || (p.dept || '').toLowerCase().includes(q)
        || (p.machineOrWork || '').toLowerCase().includes(q)
        || (p.designation || '').toLowerCase().includes(q);
    });
  }

  function compressImageFile(file, cb) {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = ev => {
      const img = new Image();
      img.onload = () => {
        const maxW = 180;
        const scale = Math.min(1, maxW / Math.max(img.width || 1, 1));
        const c = document.createElement('canvas');
        c.width = Math.round((img.width || 180) * scale);
        c.height = Math.round((img.height || 180) * scale);
        c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
        cb(c.toDataURL('image/jpeg', 0.72));
      };
      img.src = ev.target.result;
    };
    reader.readAsDataURL(file);
  }

  function getShiftsList() {
    if (window.AlgoriseAttendance && AlgoriseAttendance.getShifts) {
      return AlgoriseAttendance.getShifts().map(s => s.name);
    }
    return ['Day Shift A (General Production)', 'Night Shift B (RBC & Jet Dyeing)', 'General Admin Shift', 'Rotational Utility Shift (Boiler/RO)'];
  }

  function getWorkOptionsList() {
    if (window.AlgoriseAttendance && AlgoriseAttendance.getWorkOptions) {
      return AlgoriseAttendance.getWorkOptions();
    }
    return {
      machines: ['Jet Dyeing #1', 'Jet Dyeing #2', 'RBC Dyeing Line A', 'Folding Line 1', 'RO Plant & Utility', 'Boiler Utility'],
      clerical: ['Clerical Work — Office / Accounts', 'Clerical Work — Store / Dispatch', 'Clerical Work — HR / Timekeeper'],
      designations: ['Machine Operator', 'Senior Master', 'Jet Operator', 'Folding Master', 'Shift Supervisor', 'Helper']
    };
  }

  async function handleLoginSubmit(e) {
    e.preventDefault();
    const rawId = (document.getElementById('mobUserId').value || '').trim();
    const rawPwd = document.getElementById('mobPassword').value || '';
    if (!rawId || !rawPwd) {
      showToast('Enter both User ID and Password.', 'danger');
      return;
    }
    const btn = document.getElementById('mobLoginSubmitBtn');
    const origBtnText = btn ? btn.textContent : 'Sign In to Mobile App';
    if (btn) {
      btn.disabled = true;
      btn.textContent = 'Signing in...';
    }
    try {
      const normalizedId = rawId.toLowerCase();
      let pwdHash = '';
      try {
        if (window.crypto && crypto.subtle) pwdHash = await sha256(rawPwd);
      } catch (err) {}

      let matched = ROLE_ACCOUNTS.find(a => a.ids.includes(normalizedId) && ((a.passHash && pwdHash === a.passHash) || rawPwd === a.pass));
      if (!matched) {
        try {
          const storedAccts = JSON.parse(localStorage.getItem('algorise_user_accounts_v1') || '[]');
          const dyn = storedAccts.find(u => u.active !== false && String(u.email || '').toLowerCase() === normalizedId && rawPwd === u.pass);
          if (dyn) {
            matched = {
              roleKey: dyn.roleKey,
              roleLevel: dyn.roleLevel,
              roleLabel: dyn.roleLabel,
              name: dyn.name,
              email: dyn.email,
              empCode: dyn.empCode || 'EMP-002'
            };
          }
        } catch (err) {}
      }

      if (!matched && (/^\d{12}$/.test(normalizedId) || /^\d{4}$/.test(normalizedId) || /^emp-\d{3,6}$/.test(normalizedId)) && rawPwd === 'Employee@123') {
        matched = Object.assign({}, ROLE_ACCOUNTS.find(a => a.roleKey === 'employee'), {
          name: `Operator (${rawId.toUpperCase()})`,
          empCode: rawId.toUpperCase(),
          email: rawId.toUpperCase()
        });
      }

      let cloudSyncToken = '';
      if (!matched && window.AlgoriseCloudSync && AlgoriseCloudSync.authenticate) {
        try {
          const cloudAuth = await AlgoriseCloudSync.authenticate(rawId, rawPwd, 8000);
          if (cloudAuth && cloudAuth.authenticated) {
            cloudSyncToken = cloudAuth.sync_token || '';
            if (cloudAuth.user) matched = cloudAuth.user;
          }
        } catch (authErr) {
          if (authErr && authErr.status === 401) matched = null;
        }
      }

      if (!matched) {
        showToast('Invalid User ID or Password.', 'danger');
        return;
      }

      const sess = {
        authenticated: true,
        sessionVer: '20261224_sync',
        syncToken: cloudSyncToken,
        user: {
          name: matched.name,
          email: matched.email,
          roleKey: matched.roleKey,
          roleLevel: matched.roleLevel,
          roleLabel: matched.roleLabel,
          role: matched.roleLabel,
          empCode: matched.empCode,
          rootDeveloper: matched.roleKey === 'developer',
          company: 'Process House HRMS',
          branch: 'JMFU2 (17-33-37, TANTITHAIYA)'
        },
        token: 'alg_mob_' + btoa(Date.now() + ':' + matched.roleKey),
        expiresAt: Date.now() + 7 * 24 * 60 * 60 * 1000
      };
      saveSession(sess);
      state.session = sess;
      const allowed = allowedTabsForRole(matched.roleKey);
      state.activeTab = allowed[0] || 'punch';
      renderAppView();
      showToast(`Signed in as ${matched.name} (${matched.roleLabel})`, 'success');

      if (window.AlgoriseCloudSync) {
        if (cloudSyncToken && AlgoriseCloudSync.pullNow) {
          AlgoriseCloudSync.pullNow(true).catch(() => {});
        } else if (!cloudSyncToken && AlgoriseCloudSync.attachSessionTokenAndSync) {
          AlgoriseCloudSync.attachSessionTokenAndSync(rawId, rawPwd).catch(() => {});
        }
      }
    } finally {
      if (btn && document.body.contains(btn)) {
        btn.disabled = false;
        btn.textContent = origBtnText;
      }
    }
  }

  function fillCredential(roleKey) {
    const acct = ROLE_ACCOUNTS.find(r => r.roleKey === roleKey);
    if (!acct) return;
    const idEl = document.getElementById('mobUserId');
    const pwEl = document.getElementById('mobPassword');
    if (idEl) idEl.value = acct.email;
    if (pwEl) pwEl.value = acct.pass;
    showToast(`Loaded ${acct.roleLabel} credentials — tap Sign In`, 'info');
  }

  function logout() {
    if (state.camStream) {
      try { state.camStream.getTracks().forEach(t => t.stop()); } catch (e) {}
      state.camStream = null;
    }
    clearSession();
    state.session = null;
    state.editingPunchId = null;
    renderRoot();
    showToast('Logged out cleanly.', 'info');
  }

  function renderEmpCardPreview() {
    const card = document.getElementById('mobSelEmpCard');
    if (!card) return;
    const roster = AlgoriseAttendance.getRoster();
    const emp = roster.find(e => e.code === state.selectedEmpCode) || null;
    if (!emp) {
      card.innerHTML = `<div class="text-xs text-slate-400">No employee selected</div>`;
      return;
    }
    const l4 = emp.aadhaarLast4 || String(emp.code || '').slice(-4);
    const av = emp.photoDataUrl
      ? `<img src="${emp.photoDataUrl}" class="w-12 h-12 rounded-xl object-cover border border-slate-300 shrink-0" />`
      : `<div class="w-12 h-12 rounded-xl bg-blue-100 text-blue-700 font-extrabold flex items-center justify-center text-sm shrink-0">${esc((emp.employee || 'OP').slice(0, 2))}</div>`;
    card.innerHTML = `
      <div class="flex items-center justify-between gap-2">
        <div class="flex items-center gap-2.5 min-w-0">
          ${av}
          <div class="min-w-0">
            <div class="text-xs font-extrabold text-slate-900 truncate">${esc(emp.employee)}</div>
            <div class="text-[11px] text-blue-700 font-mono font-bold">${esc(emp.code)} [${esc(l4)}]</div>
            <div class="text-[10px] text-slate-500 truncate">${esc(emp.dept)} &bull; ${esc(emp.designation || 'Operator')}</div>
            <div class="flex items-center gap-2 mt-1">
              <label class="text-[10px] font-bold text-blue-600 cursor-pointer underline">
                ${emp.photoDataUrl ? 'Change Pic' : '+ Add Pic'}
                <input type="file" accept="image/*" class="hidden" onchange="AlgoriseMobileApp.updateEmpPhoto('${esc(emp.code)}', this, true)">
              </label>
              ${emp.photoDataUrl ? `<button type="button" onclick="AlgoriseMobileApp.removeEmpPhoto('${esc(emp.code)}', true)" class="text-[10px] font-bold text-rose-600 underline">Remove Pic</button>` : ''}
            </div>
          </div>
        </div>
        <button type="button" onclick="AlgoriseMobileApp.openHistory('${esc(emp.code)}')" class="px-2.5 py-1.5 rounded-lg bg-teal-50 text-teal-800 border border-teal-200 text-[11px] font-bold shrink-0">
          History
        </button>
      </div>`;
  }

  function populateWorkSelect(workTypeVal, selectedMach, deptVal, showAll) {
    const sel = document.getElementById('mobManMachine');
    if (!sel) return;
    const opts = getWorkOptionsList();
    const targetWt = workTypeVal || 'Machine';
    const fullList = targetWt === 'Clerical Work' ? opts.clerical : opts.machines;
    const masterMachs = (window.AlgoriseAttendance && AlgoriseAttendance.getMachines)
      ? AlgoriseAttendance.getMachines().filter(m => m.status !== 'Inactive' && (m.workType || 'Machine') === targetWt)
      : [];
    const normD = deptVal ? String(deptVal).trim().toUpperCase() : '';
    if (!showAll && normD && masterMachs.length) {
      const matched = masterMachs.filter(m => String(m.dept || '').trim().toUpperCase() === normD).map(m => m.name);
      if (matched.length) {
        const rest = fullList.filter(n => !matched.includes(n));
        const custom = selectedMach && !fullList.includes(selectedMach) ? `<option value="${esc(selectedMach)}" selected>${esc(selectedMach)}</option>` : '';
        sel.innerHTML = `${custom}<optgroup label="Dept Matched (${esc(normD)})">${matched.map(m => `<option value="${esc(m)}" ${m === selectedMach ? 'selected' : ''}>${esc(m)}</option>`).join('')}</optgroup>${rest.length ? `<optgroup label="All Others">${rest.map(m => `<option value="${esc(m)}" ${m === selectedMach ? 'selected' : ''}>${esc(m)}</option>`).join('')}</optgroup>` : ''}`;
        return;
      }
    }
    const all = selectedMach && !fullList.includes(selectedMach) ? [selectedMach].concat(fullList) : fullList;
    sel.innerHTML = all.map(m => `<option value="${esc(m)}" ${m === selectedMach ? 'selected' : ''}>${esc(m)}</option>`).join('');
  }

  function syncFormFieldsToEmployee(code) {
    const roster = AlgoriseAttendance.getRoster();
    const emp = roster.find(e => e.code === code) || roster[0];
    if (!emp) return;
    state.selectedEmpCode = emp.code;
    renderEmpCardPreview();
    if (state.editingPunchId) return; // Don't overwrite fields while editing a specific punch
    const deptEl = document.getElementById('mobManDept');
    const desigEl = document.getElementById('mobManDesig');
    const wtEl = document.getElementById('mobManWorkType');
    const shEl = document.getElementById('mobManShift');
    if (deptEl && emp.dept) deptEl.value = emp.dept;
    if (desigEl && emp.designation) {
      if (![...desigEl.options].some(o => o.value === emp.designation)) {
        const o = document.createElement('option');
        o.value = emp.designation; o.textContent = emp.designation;
        desigEl.insertBefore(o, desigEl.firstChild);
      }
      desigEl.value = emp.designation;
    }
    const inferred = AlgoriseAttendance.inferWorkAssignment ? AlgoriseAttendance.inferWorkAssignment(emp) : { workType: 'Machine', machineOrWork: 'Folding Line 1' };
    const mach = emp.machineOrWork || inferred.machineOrWork;
    const wt = emp.workType || (mach.toLowerCase().includes('clerical') ? 'Clerical Work' : 'Machine');
    if (wtEl) wtEl.value = wt;
    const showAllChk = document.getElementById('mobManShowAllMachines');
    populateWorkSelect(wt, mach, deptEl ? deptEl.value : emp.dept, showAllChk ? showAllChk.checked : false);
    if (shEl && emp.shift) {
      const m = [...shEl.options].find(o => o.value === emp.shift || o.value.toLowerCase().includes(String(emp.shift).split('(')[0].trim().toLowerCase()));
      if (m) shEl.value = m.value;
    }
  }

  function refreshEmpDropdown(query) {
    state.empQuery = query || '';
    const roster = AlgoriseAttendance.getRoster();
    const matches = filterRoster(state.empQuery);
    const sel = document.getElementById('mobManEmpSel');
    const infoEl = document.getElementById('mobEmpSearchInfo');
    if (!sel) return;
    if (!matches.length) {
      sel.innerHTML = `<option value="">No employee found matching "${esc(state.empQuery)}"</option>`;
      state.selectedEmpCode = '';
      renderEmpCardPreview();
      if (infoEl) infoEl.innerHTML = `<span class="text-rose-600 font-bold">No match found for "${esc(state.empQuery.trim())}"</span>`;
      return;
    }
    sel.innerHTML = matches.map(e => {
      const l4 = e.aadhaarLast4 || String(e.code || '').slice(-4);
      return `<option value="${esc(e.code)}">${esc(e.code)} [${esc(l4)}] — ${esc(e.employee)} (${esc(e.dept)})</option>`;
    }).join('');
    if (!matches.some(m => m.code === state.selectedEmpCode)) {
      state.selectedEmpCode = matches[0].code;
    }
    sel.value = state.selectedEmpCode;
    syncFormFieldsToEmployee(state.selectedEmpCode);
    if (infoEl) {
      if (state.empQuery.trim()) {
        const top = matches.find(m => m.code === state.selectedEmpCode) || matches[0];
        const l4 = top.aadhaarLast4 || String(top.code || '').slice(-4);
        infoEl.innerHTML = `<span class="text-emerald-700 font-bold">Matched ${matches.length}/${roster.length}: ${esc(top.employee)} [${esc(l4)}]</span>`;
      } else {
        infoEl.innerHTML = '';
      }
    }
  }

  function startEditPunch(punchId) {
    const p = AlgoriseAttendance.getPunches().find(x => x.id === punchId);
    if (!p) return;
    state.editingPunchId = p.id;
    state.editingDraft = Object.assign({}, p);
    state.empQuery = '';
    state.selectedEmpCode = p.code;
    state.activeTab = 'punch';
    renderAppView();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function cancelEditPunch() {
    state.editingPunchId = null;
    state.editingDraft = null;
    renderAppView();
  }

  function submitManualPunchForm(e) {
    e.preventDefault();
    const code = document.getElementById('mobManEmpSel').value;
    if (!code) { showToast('Search and select an employee first.', 'danger'); return; }
    const payload = {
      code,
      date: document.getElementById('mobManDate').value || todayIso(),
      shift: document.getElementById('mobManShift').value,
      dept: document.getElementById('mobManDept').value,
      designation: document.getElementById('mobManDesig').value,
      workType: document.getElementById('mobManWorkType').value,
      machineOrWork: document.getElementById('mobManMachine').value,
      dutyHours: Number(document.getElementById('mobManHours').value || 12),
      type: document.getElementById('mobManType').value,
      method: 'Mobile App Manual Punch',
      location: 'JMFU2 Mobile App',
      bypassCooldown: true
    };
    if (state.editingPunchId) {
      const updated = AlgoriseAttendance.updatePunch(state.editingPunchId, payload);
      const editedId = state.editingPunchId;
      state.editingPunchId = null;
      state.editingDraft = null;
      state.listDate = payload.date;
      showToast(`Updated ${editedId} (${updated ? updated.employee : code})`, 'success');
    } else {
      const rec = AlgoriseAttendance.recordPunch(payload);
      state.listDate = payload.date;
      showToast(`Punched ${rec.employee} on ${rec.date} (${rec.shift}) • ${rec.dutyHours}h`, 'success');
    }
    renderAppView();
  }

  function deletePunchItem(punchId) {
    if (!confirm(`Delete punch ${punchId}?`)) return;
    const res = AlgoriseAttendance.deletePunch(punchId);
    if (res && res.deleted) {
      showToast(`Deleted punch ${punchId} (${res.removed.employee})`, 'info');
      renderAppView();
    }
  }

  function openHistory(code) {
    const modal = document.getElementById('mobHistoryModal');
    const body = document.getElementById('mobHistoryBody');
    if (!modal || !body) return;
    const roster = AlgoriseAttendance.getRoster();
    const emp = roster.find(e => e.code.toUpperCase() === String(code || '').toUpperCase());
    if (!emp) return;
    const history = AlgoriseAttendance.getPunchHistoryForEmp
      ? AlgoriseAttendance.getPunchHistoryForEmp(emp.code)
      : AlgoriseAttendance.getPunches().filter(p => p.code === emp.code);
    const av = emp.photoDataUrl
      ? `<img src="${emp.photoDataUrl}" class="w-16 h-16 rounded-2xl object-cover border-2 border-white/50 shadow shrink-0" />`
      : `<div class="w-16 h-16 rounded-2xl bg-teal-600 text-white font-black flex items-center justify-center text-xl shrink-0">${esc((emp.employee || 'OP').slice(0, 2))}</div>`;
    body.innerHTML = `
      <div class="bg-gradient-to-r from-teal-800 to-slate-900 text-white p-4 flex items-start justify-between gap-2">
        <div class="flex items-center gap-3 min-w-0">
          ${av}
          <div class="min-w-0">
            <div class="text-sm font-black truncate">${esc(emp.employee)}</div>
            <div class="text-[11px] font-mono text-amber-300 font-bold">ID: ${esc(emp.code)}</div>
            <div class="text-[11px] text-teal-100 truncate">${esc(emp.dept)} &bull; ${esc(emp.designation || 'Operator')}</div>
            <div class="text-[10px] text-teal-200 truncate">${esc(emp.machineOrWork || 'Folding Line 1')} &bull; ${esc(emp.shift || '')}</div>
          </div>
        </div>
        <button type="button" onclick="AlgoriseMobileApp.closeHistory()" class="px-2.5 py-1 rounded-lg bg-white/20 text-white text-xs font-bold shrink-0">&times;</button>
      </div>
      <div class="p-3 bg-slate-50 border-b border-slate-200 flex items-center justify-between gap-2 flex-wrap">
        <div class="flex items-center gap-2">
          <label class="px-2.5 py-1 rounded-lg bg-blue-600 text-white text-[11px] font-bold cursor-pointer">
            ${emp.photoDataUrl ? 'Change Pic' : 'Upload Pic'}
            <input type="file" accept="image/*" class="hidden" onchange="AlgoriseMobileApp.updateEmpPhoto('${esc(emp.code)}', this)">
          </label>
          ${emp.photoDataUrl ? `<button type="button" onclick="AlgoriseMobileApp.removeEmpPhoto('${esc(emp.code)}')" class="px-2.5 py-1 rounded-lg bg-rose-600 text-white text-[11px] font-bold">Remove Pic</button>` : ''}
        </div>
        <span class="text-[10px] font-mono text-slate-600">${emp.dob ? 'DOB: ' + esc(emp.dob) : ''}</span>
      </div>
      <div class="p-3 max-h-[60dvh] overflow-y-auto overscroll-contain space-y-2 flex-1 min-h-0">
        <div class="text-xs font-extrabold text-slate-800 uppercase">Attendance &amp; Punch History (${history.length})</div>
        ${history.length ? history.map(p => `
          <div class="p-2.5 rounded-xl bg-white border border-slate-200 text-xs flex items-center justify-between gap-2">
            <div class="min-w-0">
              <div class="font-bold text-slate-900">${esc(p.date || '')} &bull; ${esc(p.shift || 'Day Shift A')}</div>
              <div class="text-[11px] text-slate-600">${esc(p.dept || '')} &bull; ${esc(p.machineOrWork || '-')} &bull; <strong>${Number(p.dutyHours || 12)}h</strong></div>
              <div class="text-[10px] text-slate-400 font-mono">${esc(p.time)} &bull; ${esc(p.type)} &bull; ${esc(p.method)}</div>
            </div>
            <div class="flex flex-col gap-1 shrink-0">
              <button type="button" onclick="AlgoriseMobileApp.closeHistory(); AlgoriseMobileApp.startEditPunch('${esc(p.id)}')" class="px-2 py-1 rounded bg-blue-50 text-blue-700 text-[10px] font-bold border border-blue-200">Edit</button>
              <button type="button" onclick="AlgoriseMobileApp.deletePunchItem('${esc(p.id)}'); AlgoriseMobileApp.openHistory('${esc(emp.code)}')" class="px-2 py-1 rounded bg-rose-50 text-rose-700 text-[10px] font-bold border border-rose-200">Delete</button>
            </div>
          </div>
        `).join('') : '<div class="text-xs text-slate-500">No punches recorded yet for this employee.</div>'}
      </div>`;
    modal.classList.remove('hidden');
    if (!document._algMobEscBound) {
      document._algMobEscBound = true;
      document.addEventListener('keydown', function (ev) {
        if (ev.key === 'Escape') closeHistory();
      });
    }
  }

  function closeHistory() {
    const modal = document.getElementById('mobHistoryModal');
    if (modal) modal.classList.add('hidden');
  }

  function updateEmpPhoto(code, inputEl, skipModal) {
    const f = inputEl && inputEl.files && inputEl.files[0];
    if (!f) return;
    compressImageFile(f, url => {
      AlgoriseAttendance.updateEmployeeAssignment(code, { photoDataUrl: url });
      showToast('Updated employee photo.', 'success');
      if (!skipModal) openHistory(code);
      if (skipModal && document.getElementById('mobSelEmpCard')) {
        renderEmpCardPreview();
      } else {
        renderAppView();
      }
    });
  }

  function removeEmpPhoto(code, skipModal) {
    AlgoriseAttendance.updateEmployeeAssignment(code, { photoDataUrl: '' });
    showToast('Removed mistaken employee photo.', 'info');
    if (!skipModal) openHistory(code);
    if (skipModal && document.getElementById('mobSelEmpCard')) {
      renderEmpCardPreview();
    } else {
      renderAppView();
    }
  }

  function punchedListCardsHtml(filtered, rosterMap) {
    if (!filtered.length) {
      return `<div class="p-4 text-center text-xs text-slate-500 bg-white rounded-xl border border-slate-200">No punches recorded for this Date / Shift filter.</div>`;
    }
    return filtered.map((p, idx) => {
      const rEmp = rosterMap[p.code] || p;
      const l4 = (rEmp && rEmp.aadhaarLast4) || String(p.code || '').slice(-4);
      const av = (rEmp && rEmp.photoDataUrl)
        ? `<img src="${rEmp.photoDataUrl}" class="w-10 h-10 rounded-xl object-cover border border-slate-300 shrink-0" />`
        : `<div class="w-10 h-10 rounded-xl bg-blue-100 text-blue-700 font-bold flex items-center justify-center text-xs shrink-0">${esc((p.employee || 'OP').slice(0, 2))}</div>`;
      return `
        <div class="p-3 bg-white rounded-xl border border-slate-200 shadow-xs space-y-2" style="content-visibility:auto;contain-intrinsic-size:auto 110px;">
          <div class="flex items-start justify-between gap-2">
            <div class="flex items-center gap-2.5 min-w-0">
              <span class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 text-[11px] font-bold">${idx + 1}</span>
              <div onclick="AlgoriseMobileApp.openHistory('${esc(p.code)}')" class="cursor-pointer shrink-0">${av}</div>
              <div class="min-w-0">
                <div class="text-xs font-extrabold text-slate-900 truncate cursor-pointer" onclick="AlgoriseMobileApp.openHistory('${esc(p.code)}')">${esc(p.employee)}</div>
                <div class="text-[11px] font-mono text-blue-700 font-bold cursor-pointer" onclick="AlgoriseMobileApp.openHistory('${esc(p.code)}')">${esc(p.code)} [${esc(l4)}]</div>
                <div class="text-[11px] text-slate-600 truncate">${esc(p.date || '')} &bull; ${esc(p.shift || 'SHIFT-1')}</div>
                <div class="text-[11px] text-slate-500 truncate">${esc(p.dept || '')} &bull; ${esc(p.machineOrWork || '-')} &bull; ${esc(p.designation || '')} &bull; <strong>${Number(p.dutyHours || 12)}h</strong></div>
              </div>
            </div>
            <span class="px-2 py-0.5 rounded ${p.type === 'CHECK_OUT' ? 'bg-slate-200 text-slate-800' : 'bg-emerald-100 text-emerald-800'} text-[10px] font-bold shrink-0">${esc(p.type)}</span>
          </div>
          <div class="grid grid-cols-3 gap-1.5 pt-1 border-t border-slate-100">
            <button type="button" onclick="AlgoriseMobileApp.openHistory('${esc(p.code)}')" class="min-h-[44px] py-2 rounded-lg bg-teal-50 text-teal-800 border border-teal-200 text-xs font-bold">History</button>
            <button type="button" onclick="AlgoriseMobileApp.startEditPunch('${esc(p.id)}')" class="min-h-[44px] py-2 rounded-lg bg-blue-50 text-blue-700 border border-blue-200 text-xs font-bold">Edit</button>
            <button type="button" onclick="AlgoriseMobileApp.deletePunchItem('${esc(p.id)}')" class="min-h-[44px] py-2 rounded-lg bg-rose-50 text-rose-700 border border-rose-200 text-xs font-bold">Delete</button>
          </div>
        </div>`;
    }).join('');
  }

  function renderLoginView() {
    const root = document.getElementById('mobileAppRoot');
    if (!root) return;
    const pref = assetPrefix();
    root.innerHTML = `
      <div class="flex-1 flex flex-col justify-between p-5 bg-white min-h-screen">
        <div class="pt-3 text-center">
          <div class="flex flex-col items-center mb-2">
            <img src="${pref}assets/logo.png" alt="Algorise AI" class="w-16 h-16 rounded-full object-cover ring-2 ring-teal-500/40 shadow-lg mb-2" onerror="this.onerror=null;this.src='${pref}mobile/icons/icon-192.png';" />
            <div class="text-base font-extrabold text-slate-900 leading-none">Algorise PeopleOS Mobile</div>
            <span class="text-[10px] text-teal-700 font-bold uppercase tracking-wider mt-1">Process House HRMS &bull; Unit JMFU2</span>
          </div>
          <p class="text-xs text-slate-500 mt-1">Sign in with User ID &amp; Password (Role-Restricted)</p>
        </div>

        <form id="mobLoginForm" class="bg-slate-50 p-4 rounded-2xl border border-slate-200 space-y-3 my-4 shadow-xs">
          <div>
            <label class="block text-[11px] font-bold text-slate-700 uppercase mb-1">User ID / Email / Employee ID</label>
            <input type="text" id="mobUserId" required placeholder="e.g. supervisor" class="w-full px-3 py-2.5 border border-slate-300 rounded-xl text-xs font-semibold bg-white" autocomplete="username" />
          </div>
          <div>
            <label class="block text-[11px] font-bold text-slate-700 uppercase mb-1">Password</label>
            <div class="relative">
              <input type="password" id="mobPassword" required placeholder="Enter password" class="w-full px-3 py-2.5 border border-slate-300 rounded-xl text-xs font-semibold bg-white pr-10" autocomplete="current-password" />
              <button type="button" id="mobTogglePwd" class="absolute right-2.5 top-2 text-slate-500 text-xs p-1"><i class="fa-solid fa-eye"></i></button>
            </div>
          </div>
          <button type="submit" id="mobLoginSubmitBtn" class="w-full py-3 bg-teal-700 hover:bg-teal-800 text-white rounded-xl text-xs font-extrabold transition shadow">
            Sign In to Mobile App
          </button>
        </form>

        <div class="space-y-2">
          <div class="text-[10px] font-extrabold uppercase tracking-wider text-slate-500 text-center">Quick Fill Trial Role Credentials</div>
          <div class="grid grid-cols-2 gap-2 text-[11px]">
            <button type="button" onclick="AlgoriseMobileApp.fillCredential('supervisor')" class="p-2.5 rounded-xl border-2 border-amber-400 bg-amber-50 text-amber-950 font-bold text-left col-span-2">
              <div>L4 Shift Supervisor (ID: supervisor &bull; Pass: 123456)</div>
              <div class="text-[9px] font-normal text-amber-700">Attendance &amp; Punch Only</div>
            </button>
            <button type="button" onclick="AlgoriseMobileApp.fillCredential('admin')" class="p-2.5 rounded-xl border border-teal-300 bg-teal-50 text-teal-900 font-bold text-left">
              <div>L1 Factory Owner</div>
              <div class="text-[9px] font-normal text-teal-700">Full Access (Pending Info)</div>
            </button>
            <button type="button" onclick="AlgoriseMobileApp.fillCredential('manager')" class="p-2 rounded-xl border border-slate-200 bg-white text-slate-800 font-bold text-left"><div>L2 Senior Manager</div><div class="text-[9px] font-normal text-blue-700">Anil Thakker (Full Ops)</div></button>
            <button type="button" onclick="AlgoriseMobileApp.fillCredential('incharge')" class="p-2 rounded-xl border border-slate-200 bg-white text-slate-800 font-bold text-left">L3 In-Charge</button>
          </div>
        </div>

        <div class="pt-4 text-center space-y-2">
          ${state.deferredInstallPrompt ? `<button type="button" onclick="AlgoriseMobileApp.triggerInstall()" class="w-full py-2 rounded-xl bg-emerald-600 text-white text-xs font-extrabold">Install Mobile App</button>` : ''}
          <a href="${pref}login.html" class="block text-xs font-bold text-teal-700 hover:underline">Open Full Web Portal &rarr;</a>
        </div>
      </div>`;

    document.getElementById('mobLoginForm').onsubmit = handleLoginSubmit;
    document.getElementById('mobTogglePwd').onclick = function () {
      const pw = document.getElementById('mobPassword');
      pw.type = pw.type === 'password' ? 'text' : 'password';
    };
  }

  function renderAppView() {
    const root = document.getElementById('mobileAppRoot');
    if (!root || !state.session) return;
    const user = state.session.user;
    const roleKey = user.roleKey || 'admin';
    const allowedTabs = allowedTabsForRole(roleKey);
    if (!allowedTabs.includes(state.activeTab)) state.activeTab = allowedTabs[0];

    const roster = AlgoriseAttendance.getRoster();
    const rosterMap = {};
    roster.forEach(e => { rosterMap[e.code] = e; });
    if (!state.selectedEmpCode && roster[0]) state.selectedEmpCode = roster[0].code;

    const filteredPunches = getFilteredPunches(rosterMap);
    const deptsList = getDepartmentsList();

    const workOpts = getWorkOptionsList();
    const shifts = getShiftsList();
    const pref = assetPrefix();
    const stockSum = (typeof AlgoriseStock !== 'undefined' && AlgoriseStock.getSummary) ? AlgoriseStock.getSummary() : null;
    const payList = (typeof AlgorisePayroll !== 'undefined' && AlgorisePayroll.getRecords) ? AlgorisePayroll.getRecords() : [];
    const paySum = (typeof AlgorisePayroll !== 'undefined' && AlgorisePayroll.getSummary) ? AlgorisePayroll.getSummary() : { net: 0 };

    const allMasterKinds = [
      { key: 'company', label: 'Company', e1Label: 'Owner / Head', e1Key: 'owner', e2Label: 'Phone', e2Key: 'phone', e3Label: 'Email', e3Key: 'email' },
      { key: 'branch', label: 'Branch', e1Label: 'Company', e1Key: 'company', e2Label: 'Location / Address', e2Key: 'location', e3Label: 'Phone', e3Key: 'phone' },
      { key: 'department', label: 'Dept', e1Label: 'Branch', e1Key: 'branch', e2Label: 'Department Head', e2Key: 'head' },
      { key: 'machine', label: 'Machine', e1Label: 'Work Type', e1Key: 'workType', e2Label: 'Department', e2Key: 'dept', e3Label: 'Rate / Day (INR)', e3Key: 'ratePerDay' },
      { key: 'designation', label: 'Desig', e1Label: 'Department Scope', e1Key: 'dept' }
    ];
    const masterKinds = roleKey === 'supervisor'
      ? allMasterKinds.filter(k => k.key === 'department' || k.key === 'machine' || k.key === 'designation')
      : allMasterKinds;
    if (!masterKinds.some(k => k.key === state.masterKind)) {
      state.masterKind = masterKinds[0].key;
    }
    const activeMasterSpec = masterKinds.find(k => k.key === state.masterKind) || masterKinds[0];
    const masterItems = (AlgoriseAttendance.getMasterList && AlgoriseAttendance.getMasterList(activeMasterSpec.key)) || [];
    const editingMaster = state.editingMasterId ? masterItems.find(x => x.id === state.editingMasterId) : null;
    const companiesList = (AlgoriseAttendance.getCompanies && AlgoriseAttendance.getCompanies().map(c => c.name)) || ['Process House HRMS'];
    const branchesList = (AlgoriseAttendance.getBranches && AlgoriseAttendance.getBranches().map(b => b.name)) || ['JMFU2 (17-33-37, TANTITHAIYA)'];

    const navMeta = {
      punch: { icon: 'fa-fingerprint', label: 'Manual Punch' },
      punches: { icon: 'fa-clipboard-list', label: 'Punched List' },
      onboard: { icon: 'fa-id-card', label: 'Add Emp' },
      camera: { icon: 'fa-camera', label: 'Cam Punch' },
      masters: { icon: 'fa-sliders', label: 'Masters' },
      stock: { icon: 'fa-boxes-stacked', label: 'Stock' },
      payroll: { icon: 'fa-indian-rupee-sign', label: 'Payroll' }
    };

    const curSync = (window.AlgoriseCloudSync && AlgoriseCloudSync.getStatus) ? AlgoriseCloudSync.getStatus() : { state: 'idle', label: 'Syncing...' };
    const syncStyle = curSync.state === 'synced'
      ? 'background:#ecfdf5;color:#047857;border-color:#a7f3d0;'
      : curSync.state === 'offline' || curSync.state === 'error'
        ? 'background:#fffbeb;color:#b45309;border-color:#fde68a;'
        : 'background:#f8fafc;color:#475569;border-color:#cbd5e1;';

    root.innerHTML = `
      <div class="flex-1 flex flex-col justify-between bg-slate-50 min-h-screen">
        <!-- Header with Visible Logout -->
        <div class="bg-white border-b border-slate-200 px-3 py-2 flex flex-wrap items-center justify-between gap-2 sticky top-0 z-20 shadow-xs">
          <div class="flex items-center gap-2 min-w-0 flex-1">
            <div class="w-9 h-9 rounded-full bg-teal-700 text-white flex items-center justify-center font-bold text-xs shrink-0">${esc((user.name || 'U').charAt(0))}</div>
            <div class="min-w-0">
              <div class="text-xs font-black text-slate-900 truncate">${esc(user.name)}</div>
              <div class="text-[11px] text-teal-700 font-bold truncate">${esc(user.roleLabel || user.role || 'User')} &bull; JMFU2</div>
            </div>
          </div>
          <div class="flex items-center gap-1.5 flex-wrap shrink-0">
            <button type="button" data-alg-sync-badge="1" onclick="if(!window.AlgoriseCloudSync)return; var s=(AlgoriseCloudSync.getStatus&&AlgoriseCloudSync.getStatus().state); if(s==='local'||s==='error'){AlgoriseMobileApp.logout();}else{AlgoriseCloudSync.syncNow();}" class="min-h-[36px] px-2.5 py-1.5 rounded-lg border text-[11px] font-bold" style="${syncStyle}" title="Tap to Sync Now">${esc(curSync.label || 'Syncing...')}</button>
            ${state.deferredInstallPrompt ? `<button type="button" onclick="AlgoriseMobileApp.triggerInstall()" class="min-h-[36px] px-2.5 py-1.5 rounded-lg bg-emerald-600 text-white text-[11px] font-bold">Install</button>` : ''}
            <a href="${pref}${roleKey === 'supervisor' ? 'attendance.html' : 'index.html'}" class="min-h-[36px] inline-flex items-center px-2.5 py-1.5 rounded-lg bg-slate-100 text-slate-700 border border-slate-300 text-[11px] font-bold">Web</a>
            <button type="button" onclick="AlgoriseMobileApp.logout()" class="min-h-[36px] px-2.5 py-1.5 rounded-lg bg-rose-50 text-rose-700 border border-rose-200 text-[11px] font-extrabold">
              <i class="fa-solid fa-right-from-bracket"></i> Logout
            </button>
          </div>
        </div>

        <div class="flex-1 overflow-y-auto p-3 pb-24 space-y-3">
          ${state.activeTab === 'punch' ? `
            <div class="bg-white rounded-2xl border ${state.editingPunchId ? 'border-amber-400' : 'border-slate-200'} p-3.5 shadow-xs space-y-3">
              <div class="flex items-center justify-between gap-2">
                <span class="text-xs font-black ${state.editingPunchId ? 'text-amber-800' : 'text-slate-900'} uppercase">
                  ${state.editingPunchId ? 'Editing Punch: ' + esc(state.editingPunchId) : 'Manual Punching'}
                </span>
                ${state.editingPunchId
                  ? `<button type="button" onclick="AlgoriseMobileApp.cancelEditPunch()" class="px-2 py-1 rounded bg-slate-200 text-slate-800 text-[10px] font-bold">Cancel Edit</button>`
                  : `<span class="text-[10px] font-bold text-teal-700 bg-teal-50 px-2 py-0.5 rounded">Date + Shift + Edit/Delete</span>`}
              </div>

              <form id="mobManualPunchForm" class="space-y-2.5 text-xs">
                <div>
                  <label class="block text-[10px] font-bold text-slate-600 uppercase mb-1">Search Employee (Code / Last 4 / Name)</label>
                  <div class="flex gap-1.5 mb-1">
                    <input type="text" id="mobEmpSearch" value="${esc(state.empQuery)}" placeholder="Type last 4 ID, code, or name..." autocomplete="off" class="flex-1 min-h-[44px] px-3 py-2 border border-slate-300 rounded-xl text-sm bg-white" />
                    <button type="button" id="mobEmpSearchClear" class="min-w-[44px] min-h-[44px] px-3 py-2 rounded-xl border border-slate-300 bg-slate-50 text-slate-700 text-sm font-bold" title="Clear search">&times;</button>
                  </div>
                  <div id="mobEmpSearchInfo" class="text-[11px] mb-1"></div>
                  <select id="mobManEmpSel" class="w-full min-h-[44px] px-2.5 py-2 border border-slate-300 rounded-xl text-sm font-semibold bg-white"></select>
                </div>
                <div id="mobSelEmpCard" class="p-2.5 rounded-xl bg-slate-50 border border-slate-200"></div>

                <div class="grid grid-cols-2 gap-2">
                  <div>
                    <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Date</label>
                    <input type="date" id="mobManDate" value="${esc(state.listDate || todayIso())}" class="w-full min-h-[44px] px-2.5 py-2 border border-slate-300 rounded-xl text-sm bg-white font-semibold" />
                  </div>
                  <div>
                    <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Shift</label>
                    <select id="mobManShift" class="w-full min-h-[44px] px-2 py-2 border border-slate-300 rounded-xl text-sm bg-white font-semibold">
                      ${shifts.map(s => `<option value="${esc(s)}">${esc(s)}</option>`).join('')}
                    </select>
                  </div>
                </div>

                <div class="grid grid-cols-2 gap-2">
                  <div>
                    <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Department</label>
                    <select id="mobManDept" class="w-full min-h-[44px] px-2 py-2 border border-slate-300 rounded-xl text-sm bg-white font-semibold">
                      ${deptsList.map(d => `<option value="${esc(d)}">${esc(d)}</option>`).join('')}
                    </select>
                  </div>
                  <div>
                    <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Work Type</label>
                    <select id="mobManWorkType" class="w-full min-h-[44px] px-2 py-2 border border-slate-300 rounded-xl text-sm bg-white font-semibold">
                      <option value="Machine">Machine</option>
                      <option value="Clerical Work">Clerical Work</option>
                    </select>
                  </div>
                </div>

                <div class="grid grid-cols-2 gap-2">
                  <div>
                    <div class="flex items-center justify-between mb-1">
                      <label class="block text-[11px] font-bold text-slate-600 uppercase">Machine / Work</label>
                      <label class="flex items-center gap-1 text-[11px] text-slate-600 font-semibold cursor-pointer"><input type="checkbox" id="mobManShowAllMachines" class="rounded">All</label>
                    </div>
                    <select id="mobManMachine" class="w-full min-h-[44px] px-2 py-2 border border-slate-300 rounded-xl text-sm bg-white font-semibold"></select>
                  </div>
                  <div>
                    <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Designation / Post</label>
                    <select id="mobManDesig" class="w-full min-h-[44px] px-2 py-2 border border-slate-300 rounded-xl text-sm bg-white font-semibold">
                      ${(workOpts.designations || []).map(d => `<option value="${esc(d)}">${esc(d)}</option>`).join('')}
                    </select>
                  </div>
                </div>

                <div class="grid grid-cols-2 gap-2">
                  <div>
                    <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Hours of Duty (12h)</label>
                    <input type="number" id="mobManHours" step="0.5" min="0.5" max="24" value="12" class="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-xl text-sm font-mono font-bold bg-white" />
                    <div class="flex gap-1 mt-1.5">
                      ${[4, 8, 10, 12].map(h => `<button type="button" onclick="document.getElementById('mobManHours').value=${h}" class="min-h-[36px] flex-1 px-2 py-1 rounded-lg border border-slate-300 bg-slate-50 text-xs font-bold">${h}h</button>`).join('')}
                    </div>
                  </div>
                  <div>
                    <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Punch Type</label>
                    <select id="mobManType" class="w-full min-h-[44px] px-2 py-2 border border-slate-300 rounded-xl text-sm bg-white font-semibold">
                      <option value="CHECK_IN">CHECK_IN</option>
                      <option value="CHECK_OUT">CHECK_OUT</option>
                    </select>
                  </div>
                </div>

                <div class="flex items-center justify-between gap-1.5 pt-0.5 text-[11px]">
                  <span class="font-bold text-slate-500">Add/Edit/Del:</span>
                  <div class="flex gap-1.5">
                    <button type="button" onclick="AlgoriseMobileApp.openMasterTab('department')" class="px-2 py-1 rounded-lg bg-slate-100 text-teal-800 border border-slate-200 font-bold">+ Dept</button>
                    <button type="button" onclick="AlgoriseMobileApp.openMasterTab('machine')" class="px-2 py-1 rounded-lg bg-slate-100 text-teal-800 border border-slate-200 font-bold">+ Machine</button>
                    <button type="button" onclick="AlgoriseMobileApp.openMasterTab('designation')" class="px-2 py-1 rounded-lg bg-slate-100 text-teal-800 border border-slate-200 font-bold">+ Desig</button>
                  </div>
                </div>
                <button type="submit" class="w-full min-h-[48px] py-3 ${state.editingPunchId ? 'bg-amber-600 hover:bg-amber-700' : 'bg-blue-600 hover:bg-blue-700'} text-white rounded-xl text-sm font-extrabold shadow">
                  ${state.editingPunchId ? 'Update Punch Record' : 'Submit Manual Punch'}
                </button>
              </form>
            </div>

            <!-- Live Punched Name List View below Manual Punch -->
            <div class="space-y-2">
              <div class="flex items-center justify-between">
                <span class="text-xs font-black text-slate-800 uppercase">Punched Name List (${filteredPunches.length})</span>
                <button type="button" onclick="AlgoriseMobileApp.switchTab('punches')" class="text-[11px] font-bold text-blue-600">Full Filter &rarr;</button>
              </div>
              ${punchedListCardsHtml(filteredPunches.slice(0, 12), rosterMap)}
            </div>
          ` : ''}

          ${state.activeTab === 'punches' ? `
            <div class="bg-white rounded-2xl border border-slate-200 p-3 shadow-xs space-y-2 text-xs">
              <div class="flex items-center justify-between">
                <span class="font-black text-slate-900 uppercase">Punched Name List &amp; History</span>
                <span id="mobPunchedCountBadge" class="px-2 py-0.5 rounded bg-emerald-100 text-emerald-800 text-[10px] font-bold">${filteredPunches.length} Punched</span>
              </div>
              <div class="grid grid-cols-2 gap-2">
                <div class="flex gap-1">
                  <input type="date" id="mobFilterDate" value="${esc(state.listDate)}" class="w-full min-h-[44px] px-2 py-1.5 border border-slate-300 rounded-lg text-sm" />
                  <button type="button" id="mobFilterDateAllBtn" class="min-w-[44px] min-h-[44px] px-2.5 py-1 rounded-lg border border-slate-300 text-xs font-bold bg-slate-50">All</button>
                </div>
                <select id="mobFilterShift" class="w-full min-h-[44px] px-2 py-1.5 border border-slate-300 rounded-lg text-sm">
                  <option value="ALL">All Shifts</option>
                  ${shifts.map(s => `<option value="${esc(s)}" ${state.listShift === s ? 'selected' : ''}>${esc(s)}</option>`).join('')}
                </select>
              </div>
              <input type="text" id="mobFilterSearch" value="${esc(state.listSearch)}" placeholder="Search by last 4 ID, emp code, name, or machine..." autocomplete="off" class="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-lg text-sm" />
            </div>
            <div id="mobPunchedListWrap" class="space-y-2">${punchedListCardsHtml(filteredPunches, rosterMap)}</div>
          ` : ''}

          ${state.activeTab === 'onboard' ? `
            <div class="bg-white rounded-2xl border border-slate-200 p-3.5 shadow-xs space-y-3 text-xs">
              <div class="flex items-center justify-between">
                <span class="font-black text-slate-900 uppercase">Employee Photo + Aadhaar Onboard</span>
                <a href="${pref}supervisor.html" class="text-[11px] font-bold text-teal-700">Full View &rarr;</a>
              </div>
              <div class="flex items-center gap-3 p-2.5 rounded-xl bg-slate-50 border border-slate-200">
                <div id="mobOnboardPhotoBox" class="w-16 h-16 rounded-xl bg-slate-200 border border-slate-300 flex items-center justify-center overflow-hidden shrink-0 font-bold text-slate-500">
                  ${state.onboardPhotoDataUrl ? `<img src="${state.onboardPhotoDataUrl}" class="w-full h-full object-cover" />` : 'Photo'}
                </div>
                <div class="space-y-1.5">
                  <label class="inline-flex items-center min-h-[44px] px-3 py-1.5 rounded-lg bg-blue-600 text-white font-bold cursor-pointer">
                    Click / Upload Photo
                    <input type="file" id="mobOnboardPhotoIn" accept="image/*" class="hidden" />
                  </label>
                  <button type="button" id="mobOnboardRemPhoto" class="${state.onboardPhotoDataUrl ? '' : 'hidden '}block min-h-[38px] px-2.5 py-1 rounded-lg bg-rose-50 text-rose-700 border border-rose-200 font-bold">Remove Photo</button>
                </div>
              </div>
              <form id="mobOnboardForm" class="space-y-2">
                <div class="grid grid-cols-2 gap-2">
                  <div>
                    <label class="block text-[10px] font-bold text-slate-600 uppercase mb-1">1. Aadhaar FRONT (OCR)</label>
                    <input type="file" id="mobOnboardAadhaarIn" accept="image/*,.pdf" class="w-full text-[11px] border border-slate-300 rounded-lg p-1.5 bg-white" />
                  </div>
                  <div>
                    <label class="block text-[10px] font-bold text-slate-600 uppercase mb-1">2. Aadhaar BACK (S/O, Addr)</label>
                    <input type="file" id="mobOnboardBackIn" accept="image/*,.pdf" class="w-full text-[11px] border border-slate-300 rounded-lg p-1.5 bg-white" />
                  </div>
                </div>
                <div class="grid grid-cols-2 gap-2">
                  <div>
                    <label class="block text-[10px] font-bold text-slate-600 uppercase mb-1">12-Digit Aadhaar ID *</label>
                    <input type="text" id="mobOnbAadhaar" required maxlength="14" placeholder="8573 7919 0767" class="w-full px-2.5 py-2 border border-slate-300 rounded-lg font-mono text-xs" />
                  </div>
                  <div>
                    <label class="block text-[10px] font-bold text-slate-600 uppercase mb-1">Department</label>
                    <select id="mobOnbDept" class="w-full px-2 py-2 border border-slate-300 rounded-lg text-xs">
                      ${deptsList.map(d => `<option value="${esc(d)}">${esc(d)}</option>`).join('')}
                    </select>
                  </div>
                </div>
                <div class="grid grid-cols-3 gap-1.5">
                  <input type="text" id="mobOnbFirst" required placeholder="First Name *" class="px-2 py-2 border border-slate-300 rounded-lg text-xs" />
                  <input type="text" id="mobOnbMid" placeholder="Middle Name" class="px-2 py-2 border border-slate-300 rounded-lg text-xs" />
                  <input type="text" id="mobOnbLast" placeholder="Last Name" class="px-2 py-2 border border-slate-300 rounded-lg text-xs" />
                </div>
                <div class="grid grid-cols-2 gap-2">
                  <input type="text" id="mobOnbDob" placeholder="DOB (DD/MM/YYYY)" class="px-2.5 py-2 border border-slate-300 rounded-lg text-xs" />
                  <input type="text" id="mobOnbFather" placeholder="Father / S/O" class="px-2.5 py-2 border border-slate-300 rounded-lg text-xs" />
                </div>
                <input type="text" id="mobOnbAddr" placeholder="Address (Auto from Aadhaar Back)" class="w-full px-2.5 py-2 border border-slate-300 rounded-lg text-xs" />
                <div class="grid grid-cols-2 gap-2">
                  <select id="mobOnbMach" class="px-2 py-2 border border-slate-300 rounded-lg text-xs">
                    ${(workOpts.machines || []).map(m => `<option value="${esc(m)}">${esc(m)}</option>`).join('')}
                  </select>
                  <select id="mobOnbDesig" class="px-2 py-2 border border-slate-300 rounded-lg text-xs">
                    ${(workOpts.designations || []).map(d => `<option value="${esc(d)}">${esc(d)}</option>`).join('')}
                  </select>
                </div>
                <button type="submit" class="w-full py-2.5 rounded-xl bg-teal-700 text-white font-extrabold">Save Employee &amp; Mark Present</button>
              </form>
            </div>
          ` : ''}

          ${state.activeTab === 'camera' ? `
            <div class="bg-white rounded-2xl border border-slate-200 p-3.5 shadow-xs space-y-3 text-xs">
              <div class="font-black text-slate-900 uppercase">Mobile Camera Punch</div>
              <div class="h-56 bg-slate-950 rounded-xl relative overflow-hidden flex items-center justify-center">
                <video id="mobCamVid" class="w-full h-full object-cover hidden" autoplay playsinline muted></video>
                <div id="mobCamPlaceholder" class="text-slate-400 text-center p-4">Tap Start Camera to capture attendance</div>
              </div>
              <div class="grid grid-cols-2 gap-2">
                <button type="button" onclick="AlgoriseMobileApp.startCamera()" class="py-2.5 rounded-xl bg-emerald-600 text-white font-bold">Start Camera</button>
                <button type="button" onclick="AlgoriseMobileApp.camPunchNow()" class="py-2.5 rounded-xl bg-blue-600 text-white font-bold">Capture &amp; Punch</button>
              </div>
            </div>
          ` : ''}

          ${state.activeTab === 'masters' ? `
            <div class="bg-white rounded-2xl border border-slate-200 p-3 shadow-xs space-y-3 text-xs">
              <div class="flex items-center justify-between">
                <span class="font-black text-slate-900 uppercase">Masters Setup (Auto-Sync)</span>
                <span class="text-[11px] font-bold text-teal-700">${masterItems.length} ${esc(activeMasterSpec.label)}</span>
              </div>
              <div class="grid ${masterKinds.length === 3 ? 'grid-cols-3' : 'grid-cols-5'} gap-1">
                ${masterKinds.map(k => `
                  <button type="button" onclick="AlgoriseMobileApp.setMasterKind('${k.key}')" class="min-h-[40px] py-1.5 px-1 rounded-lg text-[11px] font-extrabold border ${state.masterKind === k.key ? 'bg-teal-700 text-white border-teal-700' : 'bg-slate-50 text-slate-700 border-slate-200'}">${k.label}</button>
                `).join('')}
              </div>
              <form id="mobMastersForm" class="p-2.5 rounded-xl bg-slate-50 border ${editingMaster ? 'border-amber-400' : 'border-slate-200'} space-y-2">
                <div class="flex items-center justify-between">
                  <span class="font-bold text-xs text-slate-800">${editingMaster ? 'Edit ' + esc(activeMasterSpec.label) : '+ Add ' + esc(activeMasterSpec.label)}</span>
                  ${editingMaster ? `<button type="button" onclick="AlgoriseMobileApp.cancelMasterEdit()" class="text-xs font-bold text-slate-600 underline">Cancel</button>` : ''}
                </div>
                <input type="text" id="mobMasterName" required value="${esc((editingMaster && editingMaster.name) || '')}" placeholder="${esc(activeMasterSpec.label)} Name *" class="w-full min-h-[44px] px-2.5 py-2 border border-slate-300 rounded-lg text-sm bg-white font-semibold" />
                ${activeMasterSpec.key === 'machine' ? `
                  <div class="grid grid-cols-2 gap-2">
                    <select id="mobMasterExtra1" class="min-h-[44px] px-2 py-2 border border-slate-300 rounded-lg text-sm bg-white">
                      <option value="Machine" ${(editingMaster && editingMaster.workType === 'Clerical Work') ? '' : 'selected'}>Machine</option>
                      <option value="Clerical Work" ${(editingMaster && editingMaster.workType === 'Clerical Work') ? 'selected' : ''}>Clerical Work</option>
                    </select>
                    <select id="mobMasterExtra2" class="min-h-[44px] px-2 py-2 border border-slate-300 rounded-lg text-sm bg-white">
                      ${deptsList.map(d => `<option value="${esc(d)}" ${editingMaster && editingMaster.dept === d ? 'selected' : ''}>${esc(d)}</option>`).join('')}
                    </select>
                  </div>
                  <div class="grid grid-cols-2 gap-2">
                    <input type="number" id="mobMasterExtra3" value="${esc((editingMaster && editingMaster.ratePerDay) || '')}" placeholder="Rate / Day (INR)" class="min-h-[44px] px-2.5 py-2 border border-slate-300 rounded-lg text-sm bg-white" />
                    <select id="mobMasterStatus" class="min-h-[44px] px-2 py-2 border border-slate-300 rounded-lg text-sm bg-white">
                      <option value="Active" ${(!editingMaster || editingMaster.status !== 'Inactive') ? 'selected' : ''}>Active</option>
                      <option value="Inactive" ${(editingMaster && editingMaster.status === 'Inactive') ? 'selected' : ''}>Inactive</option>
                    </select>
                  </div>
                ` : activeMasterSpec.key === 'branch' ? `
                  <div class="grid grid-cols-2 gap-2">
                    <select id="mobMasterExtra1" class="min-h-[44px] px-2 py-2 border border-slate-300 rounded-lg text-sm bg-white">
                      ${companiesList.map(c => `<option value="${esc(c)}" ${editingMaster && editingMaster.company === c ? 'selected' : ''}>${esc(c)}</option>`).join('')}
                    </select>
                    <input type="text" id="mobMasterExtra2" value="${esc((editingMaster && editingMaster.location) || '')}" placeholder="Location / Address" class="min-h-[44px] px-2.5 py-2 border border-slate-300 rounded-lg text-sm bg-white" />
                  </div>
                  <div class="grid grid-cols-2 gap-2">
                    <input type="text" id="mobMasterExtra3" value="${esc((editingMaster && editingMaster.phone) || '')}" placeholder="Phone" class="min-h-[44px] px-2.5 py-2 border border-slate-300 rounded-lg text-sm bg-white" />
                    <select id="mobMasterStatus" class="min-h-[44px] px-2 py-2 border border-slate-300 rounded-lg text-sm bg-white">
                      <option value="Active" ${(!editingMaster || editingMaster.status !== 'Inactive') ? 'selected' : ''}>Active</option>
                      <option value="Inactive" ${(editingMaster && editingMaster.status === 'Inactive') ? 'selected' : ''}>Inactive</option>
                    </select>
                  </div>
                ` : activeMasterSpec.key === 'department' ? `
                  <div class="grid grid-cols-2 gap-2">
                    <select id="mobMasterExtra1" class="min-h-[44px] px-2 py-2 border border-slate-300 rounded-lg text-sm bg-white">
                      ${branchesList.map(b => `<option value="${esc(b)}" ${editingMaster && editingMaster.branch === b ? 'selected' : ''}>${esc(b)}</option>`).join('')}
                    </select>
                    <input type="text" id="mobMasterExtra2" value="${esc((editingMaster && editingMaster.head) || '')}" placeholder="Department Head" class="min-h-[44px] px-2.5 py-2 border border-slate-300 rounded-lg text-sm bg-white" />
                  </div>
                  <select id="mobMasterStatus" class="w-full min-h-[44px] px-2 py-2 border border-slate-300 rounded-lg text-sm bg-white">
                    <option value="Active" ${(!editingMaster || editingMaster.status !== 'Inactive') ? 'selected' : ''}>Active</option>
                    <option value="Inactive" ${(editingMaster && editingMaster.status === 'Inactive') ? 'selected' : ''}>Inactive</option>
                  </select>
                ` : activeMasterSpec.key === 'company' ? `
                  <div class="grid grid-cols-2 gap-2">
                    <input type="text" id="mobMasterExtra1" value="${esc((editingMaster && editingMaster.owner) || '')}" placeholder="Owner / Head" class="min-h-[44px] px-2.5 py-2 border border-slate-300 rounded-lg text-sm bg-white" />
                    <input type="text" id="mobMasterExtra2" value="${esc((editingMaster && editingMaster.phone) || '')}" placeholder="Phone" class="min-h-[44px] px-2.5 py-2 border border-slate-300 rounded-lg text-sm bg-white" />
                  </div>
                  <div class="grid grid-cols-2 gap-2">
                    <input type="email" id="mobMasterExtra3" value="${esc((editingMaster && editingMaster.email) || '')}" placeholder="Email" class="min-h-[44px] px-2.5 py-2 border border-slate-300 rounded-lg text-sm bg-white" />
                    <select id="mobMasterStatus" class="min-h-[44px] px-2 py-2 border border-slate-300 rounded-lg text-sm bg-white">
                      <option value="Active" ${(!editingMaster || editingMaster.status !== 'Inactive') ? 'selected' : ''}>Active</option>
                      <option value="Inactive" ${(editingMaster && editingMaster.status === 'Inactive') ? 'selected' : ''}>Inactive</option>
                    </select>
                  </div>
                ` : `
                  <div class="grid grid-cols-2 gap-2">
                    <input type="text" id="mobMasterExtra1" value="${esc((editingMaster && editingMaster.dept) || '')}" placeholder="Department Scope (e.g. ALL)" class="min-h-[44px] px-2.5 py-2 border border-slate-300 rounded-lg text-sm bg-white" />
                    <select id="mobMasterStatus" class="min-h-[44px] px-2 py-2 border border-slate-300 rounded-lg text-sm bg-white">
                      <option value="Active" ${(!editingMaster || editingMaster.status !== 'Inactive') ? 'selected' : ''}>Active</option>
                      <option value="Inactive" ${(editingMaster && editingMaster.status === 'Inactive') ? 'selected' : ''}>Inactive</option>
                    </select>
                  </div>
                `}
                <button type="submit" class="w-full min-h-[44px] py-2.5 rounded-xl ${editingMaster ? 'bg-amber-600' : 'bg-teal-700'} text-white font-extrabold text-sm">
                  ${editingMaster ? 'Update ' + esc(activeMasterSpec.label) : 'Add ' + esc(activeMasterSpec.label)}
                </button>
              </form>
              <div class="space-y-1.5">
                ${masterItems.map(m => `
                  <div class="p-2.5 rounded-xl border border-slate-200 bg-white flex items-center justify-between gap-2" style="content-visibility:auto;contain-intrinsic-size:auto 64px;">
                    <div class="min-w-0">
                      <div class="font-extrabold text-slate-900 truncate">${esc(m.name)} <span class="text-[10px] font-bold ${m.status === 'Inactive' ? 'text-slate-400' : 'text-emerald-700'}">(${esc(m.status || 'Active')})</span></div>
                      <div class="text-[11px] text-slate-500 truncate">${esc(m.workType || m.owner || m.company || m.branch || m.dept || m.id)}${m.ratePerDay ? ' &bull; ₹' + m.ratePerDay + '/d' : ''}</div>
                    </div>
                    <div class="flex gap-1.5 shrink-0">
                      <button type="button" onclick="AlgoriseMobileApp.editMaster('${activeMasterSpec.key}','${esc(m.id)}')" class="min-h-[38px] px-3 py-1 rounded-lg bg-blue-50 text-blue-700 border border-blue-200 text-xs font-bold">Edit</button>
                      <button type="button" onclick="AlgoriseMobileApp.deleteMaster('${activeMasterSpec.key}','${esc(m.id)}')" class="min-h-[38px] px-3 py-1 rounded-lg bg-rose-50 text-rose-700 border border-rose-200 text-xs font-bold">Del</button>
                    </div>
                  </div>
                `).join('') || '<div class="text-center text-slate-400 py-3">No items added yet.</div>'}
              </div>
            </div>
          ` : ''}

          ${state.activeTab === 'stock' && stockSum ? `
            <div class="bg-emerald-800 text-white p-4 rounded-2xl shadow">
              <div class="text-[10px] font-bold uppercase text-emerald-200">Process House Stock</div>
              <div class="text-2xl font-black font-mono mt-1">&#8377; ${stockSum.totalValuation.toLocaleString('en-IN')}</div>
              <div class="text-[11px] text-emerald-100 mt-1">Grey: ${stockSum.totalGreyMeters.toLocaleString('en-IN')} m &bull; Finished: ${stockSum.totalFinishedMeters.toLocaleString('en-IN')} m</div>
              <a href="${pref}stock-management.html" class="inline-block mt-2 text-xs font-bold underline">Open Desktop Stock Console &rarr;</a>
            </div>
          ` : ''}

          ${state.activeTab === 'payroll' ? `
            <div class="space-y-2">
              <div class="bg-indigo-800 text-white p-4 rounded-2xl shadow">
                <div class="text-[10px] font-bold uppercase text-indigo-200">Net Payroll Summary</div>
                <div class="text-2xl font-black font-mono mt-1">&#8377; ${Number(paySum.net || 0).toLocaleString('en-IN')}</div>
                <a href="${pref}payroll.html" class="inline-block mt-2 text-xs font-bold underline">Open Full Payroll &rarr;</a>
              </div>
              ${payList.map(r => `
                <div class="p-3 bg-white rounded-xl border border-slate-200 flex justify-between items-center text-xs">
                  <div>
                    <div class="font-extrabold">${esc(r.name)}</div>
                    <div class="text-[10px] text-slate-500 font-mono">${esc(r.empCode)} &bull; ${r.presentDays}d + ${r.otHours}h OT</div>
                  </div>
                  <div class="font-black text-emerald-700 font-mono">&#8377;${Number(r.net || 0).toLocaleString('en-IN')}</div>
                </div>
              `).join('')}
            </div>
          ` : ''}
        </div>

        <!-- Bottom Role-Scoped Navigation -->
        <div class="bg-white border-t border-slate-200 px-2 py-1.5 flex items-center justify-around fixed bottom-0 left-0 right-0 max-w-md mx-auto shadow-lg z-30">
          ${allowedTabs.map(t => `
            <button type="button" onclick="AlgoriseMobileApp.switchTab('${t}')" class="min-h-[44px] min-w-[44px] px-1.5 flex flex-col items-center justify-center text-[11px] ${state.activeTab === t ? 'text-teal-700 font-extrabold' : 'text-slate-500 font-semibold'}">
              <i class="fa-solid ${navMeta[t].icon} text-base mb-0.5"></i>
              <span>${navMeta[t].label}</span>
            </button>
          `).join('')}
        </div>
      </div>

      <!-- Employee History Modal -->
      <div id="mobHistoryModal" class="hidden fixed inset-0 z-50 bg-slate-900/70 flex items-center justify-center p-3 overscroll-contain" onclick="if(event.target===this)AlgoriseMobileApp.closeHistory()">
        <div id="mobHistoryBody" class="bg-white rounded-2xl w-full max-w-md max-h-[90dvh] flex flex-col overflow-hidden shadow-2xl"></div>
      </div>
    `;

    // Bind interactive controls per active tab
    if (state.activeTab === 'punch') {
      refreshEmpDropdown(state.empQuery);
      if (state.editingPunchId && state.editingDraft) {
        const d = state.editingDraft;
        const empSel = document.getElementById('mobManEmpSel');
        if (empSel && d.code) {
          state.selectedEmpCode = d.code;
          empSel.value = d.code;
          renderEmpCardPreview();
        }
        document.getElementById('mobManDate').value = d.date || todayIso();
        document.getElementById('mobManShift').value = d.shift || shifts[0];
        if (d.dept) document.getElementById('mobManDept').value = d.dept;
        if (d.designation) document.getElementById('mobManDesig').value = d.designation;
        const wt = d.workType || 'Machine';
        document.getElementById('mobManWorkType').value = wt;
        populateWorkSelect(wt, d.machineOrWork);
        document.getElementById('mobManHours').value = Number(d.dutyHours !== undefined ? d.dutyHours : 12);
        document.getElementById('mobManType').value = d.type || 'CHECK_IN';
      }
      document.getElementById('mobEmpSearch').oninput = e => refreshEmpDropdown(e.target.value);
      const clrBtn = document.getElementById('mobEmpSearchClear');
      if (clrBtn) clrBtn.onclick = () => { const inp = document.getElementById('mobEmpSearch'); if (inp) { inp.value = ''; refreshEmpDropdown(''); inp.focus(); } };
      document.getElementById('mobManEmpSel').onchange = e => syncFormFieldsToEmployee(e.target.value);
      const refreshMobMach = () => {
        const wt = document.getElementById('mobManWorkType').value;
        const dp = document.getElementById('mobManDept').value;
        const cur = document.getElementById('mobManMachine').value;
        const sa = document.getElementById('mobManShowAllMachines');
        populateWorkSelect(wt, cur, dp, sa ? sa.checked : false);
      };
      document.getElementById('mobManWorkType').onchange = refreshMobMach;
      document.getElementById('mobManDept').onchange = refreshMobMach;
      const showAllEl = document.getElementById('mobManShowAllMachines');
      if (showAllEl) showAllEl.onchange = refreshMobMach;
      document.getElementById('mobManualPunchForm').onsubmit = submitManualPunchForm;
    } else if (state.activeTab === 'punches') {
      const updatePunchesListOnly = () => {
        const wrap = document.getElementById('mobPunchedListWrap');
        const badge = document.getElementById('mobPunchedCountBadge');
        const list = getFilteredPunches(rosterMap);
        if (wrap) wrap.innerHTML = punchedListCardsHtml(list, rosterMap);
        if (badge) badge.textContent = `${list.length} Punched`;
      };
      document.getElementById('mobFilterDate').onchange = e => { state.listDate = e.target.value; updatePunchesListOnly(); };
      const allBtn = document.getElementById('mobFilterDateAllBtn');
      if (allBtn) allBtn.onclick = () => { state.listDate = ''; document.getElementById('mobFilterDate').value = ''; updatePunchesListOnly(); };
      document.getElementById('mobFilterShift').onchange = e => { state.listShift = e.target.value; updatePunchesListOnly(); };
      document.getElementById('mobFilterSearch').oninput = e => {
        state.listSearch = e.target.value.trim().toLowerCase();
        updatePunchesListOnly();
      };
    } else if (state.activeTab === 'masters') {
      const mForm = document.getElementById('mobMastersForm');
      if (mForm) {
        mForm.onsubmit = e => {
          e.preventDefault();
          const nameVal = (document.getElementById('mobMasterName') && document.getElementById('mobMasterName').value || '').trim();
          const ex1El = document.getElementById('mobMasterExtra1');
          const ex2El = document.getElementById('mobMasterExtra2');
          const ex3El = document.getElementById('mobMasterExtra3');
          const stEl = document.getElementById('mobMasterStatus');
          const ex1 = ex1El ? ex1El.value.trim() : '';
          const ex2 = ex2El ? ex2El.value.trim() : '';
          const ex3 = ex3El ? ex3El.value.trim() : '';
          const payload = {
            id: state.editingMasterId || undefined,
            name: nameVal,
            status: (stEl && stEl.value) || 'Active'
          };
          if (state.masterKind === 'company') {
            payload.owner = ex1 || 'Anil Thakker';
            if (ex2) payload.phone = ex2;
            if (ex3) payload.email = ex3;
          } else if (state.masterKind === 'branch') {
            payload.company = ex1 || 'Process House HRMS';
            payload.location = ex2 || 'Tantithaiya, Surat';
            if (ex3) payload.phone = ex3;
          } else if (state.masterKind === 'department') {
            payload.branch = ex1 || 'JMFU2';
            payload.head = ex2 || 'Section Incharge';
          } else if (state.masterKind === 'machine') {
            payload.workType = ex1 || 'Machine';
            payload.dept = ex2 || 'FOLDING';
            if (ex3) payload.ratePerDay = Number(ex3) || 520;
          } else if (state.masterKind === 'designation') {
            payload.dept = ex1 || 'ALL';
          }
          const res = AlgoriseAttendance.upsertMasterItem(state.masterKind, payload);
          if (res && res.error) { showToast(res.message, 'danger'); return; }
          state.editingMasterId = null;
          showToast(`Saved ${res.name} (auto-syncing)!`, 'success');
          renderAppView();
        };
      }
    } else if (state.activeTab === 'onboard') {
      const pIn = document.getElementById('mobOnboardPhotoIn');
      if (pIn) {
        pIn.onchange = () => {
          const f = pIn.files && pIn.files[0];
          if (!f) return;
          compressImageFile(f, url => {
            state.onboardPhotoDataUrl = url;
            const box = document.getElementById('mobOnboardPhotoBox');
            if (box) box.innerHTML = `<img src="${url}" class="w-full h-full object-cover" />`;
            const rb = document.getElementById('mobOnboardRemPhoto');
            if (rb) rb.classList.remove('hidden');
          });
        };
      }
      const remBtn = document.getElementById('mobOnboardRemPhoto');
      if (remBtn) remBtn.onclick = () => {
        state.onboardPhotoDataUrl = '';
        const box = document.getElementById('mobOnboardPhotoBox');
        if (box) box.innerHTML = 'Photo';
        remBtn.classList.add('hidden');
      };
      const aadIn = document.getElementById('mobOnboardAadhaarIn');
      const backIn = document.getElementById('mobOnboardBackIn');
      async function runMobileAadhaarOcr() {
        const frontFile = aadIn && aadIn.files && aadIn.files[0];
        const backFile = backIn && backIn.files && backIn.files[0];
        if (!frontFile && !backFile) return;
        if (frontFile) {
          state.onboardState.fileName = frontFile.name;
          state.onboardState.fileType = frontFile.type || 'image/jpeg';
        }
        if (backFile) {
          state.onboardState.backFileName = backFile.name;
          state.onboardState.backFileType = backFile.type || 'image/jpeg';
        }
        if (window.AlgoriseAadhaarOCR && AlgoriseAadhaarOCR.scanFiles) {
          showToast('Scanning Aadhaar OCR...', 'info');
          try {
            const parsed = await AlgoriseAadhaarOCR.scanFiles({
              frontFile: frontFile || null,
              backFile: backFile || null,
              onProgress: m => showToast(m, 'info')
            });
            if (parsed.frontPreview) state.onboardState.fileDataUrl = parsed.frontPreview;
            if (parsed.backPreview) state.onboardState.backFileDataUrl = parsed.backPreview;
            if (parsed.aadhaarNumber) document.getElementById('mobOnbAadhaar').value = parsed.aadhaarNumber;
            if (parsed.firstName) document.getElementById('mobOnbFirst').value = parsed.firstName;
            if (parsed.middleName) document.getElementById('mobOnbMid').value = parsed.middleName;
            if (parsed.lastName) document.getElementById('mobOnbLast').value = parsed.lastName;
            if (parsed.dob) document.getElementById('mobOnbDob').value = parsed.dob;
            if (parsed.fatherName) document.getElementById('mobOnbFather').value = parsed.fatherName;
            if (parsed.address) document.getElementById('mobOnbAddr').value = parsed.address;
            if (parsed.gender) state.onboardState.gender = parsed.gender;
            if (parsed.age) state.onboardState.age = parsed.age;
            showToast(parsed.aadhaarNumber ? 'Extracted Aadhaar ID & details!' : 'Aadhaar scanned; verify details.', 'success');
          } catch (ocrErr) {
            showToast('Aadhaar attached; enter fields manually if blurry.', 'info');
          }
        }
      }
      if (aadIn) aadIn.onchange = runMobileAadhaarOcr;
      if (backIn) backIn.onchange = runMobileAadhaarOcr;
      document.getElementById('mobOnboardForm').onsubmit = e => {
        e.preventDefault();
        const res = AlgoriseAttendance.upsertEmployeeWithAadhaar({
          aadhaarNumber: document.getElementById('mobOnbAadhaar').value,
          fileName: state.onboardState.fileName || 'mobile_aadhaar.jpg',
          fileType: state.onboardState.fileType || 'image/jpeg',
          fileDataUrl: state.onboardState.fileDataUrl || '',
          backFileName: state.onboardState.backFileName || '',
          backFileType: state.onboardState.backFileType || '',
          backFileDataUrl: state.onboardState.backFileDataUrl || '',
          photoDataUrl: state.onboardPhotoDataUrl || '',
          firstName: document.getElementById('mobOnbFirst').value.trim(),
          middleName: document.getElementById('mobOnbMid').value.trim(),
          lastName: document.getElementById('mobOnbLast').value.trim(),
          dob: document.getElementById('mobOnbDob').value.trim(),
          fatherName: document.getElementById('mobOnbFather').value.trim(),
          address: document.getElementById('mobOnbAddr').value.trim(),
          gender: state.onboardState.gender || '',
          age: state.onboardState.age || 30,
          dept: document.getElementById('mobOnbDept').value,
          designation: document.getElementById('mobOnbDesig').value,
          machineOrWork: document.getElementById('mobOnbMach').value
        });
        if (res.error) { showToast(res.message, 'danger'); return; }
        AlgoriseAttendance.markMuster(res.code, { status: 'Present', dutyHours: 12, source: 'Mobile Onboard' }, todayIso());
        state.selectedEmpCode = res.code;
        state.onboardPhotoDataUrl = '';
        state.onboardState = {};
        state.activeTab = 'punch';
        showToast(`Saved ${res.employee} (${res.code})!`, 'success');
        renderAppView();
      };
    }
  }

  function renderRoot() {
    const sess = readSession();
    state.session = sess;
    if (sess) {
      const allowed = allowedTabsForRole((sess.user && sess.user.roleKey) || 'admin');
      if (!allowed.includes(state.activeTab)) state.activeTab = allowed[0];
      renderAppView();
    } else {
      renderLoginView();
    }
  }

  async function startCamera() {
    try {
      const v = document.getElementById('mobCamVid');
      if (!v) return;
      state.camStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: 'environment' } }, audio: false });
      v.srcObject = state.camStream;
      v.classList.remove('hidden');
      const ph = document.getElementById('mobCamPlaceholder');
      if (ph) ph.classList.add('hidden');
    } catch (e) {
      showToast('Camera unavailable in this browser.', 'danger');
    }
  }

  function camPunchNow() {
    const emp = AlgoriseAttendance.getRoster().find(e => e.code === state.selectedEmpCode) || AlgoriseAttendance.getRoster()[0];
    if (!emp) return;
    const rec = AlgoriseAttendance.recordPunch({
      code: emp.code,
      date: todayIso(),
      shift: emp.shift || getShiftsList()[0],
      method: 'Mobile Cam PWA',
      location: 'JMFU2 Mobile Cam',
      bypassCooldown: true
    });
    showToast(`Camera Punch Saved: ${rec.employee}`, 'success');
    renderAppView();
  }

  async function triggerInstall() {
    if (!state.deferredInstallPrompt) return;
    state.deferredInstallPrompt.prompt();
    try { await state.deferredInstallPrompt.userChoice; } catch (e) {}
    state.deferredInstallPrompt = null;
    renderRoot();
  }

  window.addEventListener('beforeinstallprompt', ev => {
    ev.preventDefault();
    state.deferredInstallPrompt = ev;
    renderRoot();
  });

  window.AlgoriseMobileApp = {
    switchTab: t => { state.activeTab = t; state.editingMasterId = null; renderAppView(); },
    openMasterTab: k => { state.masterKind = k || 'department'; state.editingMasterId = null; state.activeTab = 'masters'; renderAppView(); },
    setListDate: d => { state.listDate = d; renderAppView(); },
    setMasterKind: k => { state.masterKind = k; state.editingMasterId = null; renderAppView(); },
    editMaster: (k, id) => { state.masterKind = k; state.editingMasterId = id; renderAppView(); },
    cancelMasterEdit: () => { state.editingMasterId = null; renderAppView(); },
    deleteMaster: (k, id) => {
      if (!confirm('Delete this master entry across all devices?')) return;
      AlgoriseAttendance.deleteMasterItem(k, id);
      if (state.editingMasterId === id) state.editingMasterId = null;
      showToast('Master entry deleted.', 'info');
      renderAppView();
    },
    fillCredential,
    logout,
    startEditPunch,
    cancelEditPunch,
    deletePunchItem,
    openHistory,
    closeHistory,
    updateEmpPhoto,
    removeEmpPhoto,
    startCamera,
    camPunchNow,
    triggerInstall
  };

  window.addEventListener('algorise:storage-full', () => {
    showToast('Device storage nearly full! Remove old unused photos or clear browser cache.', 'danger');
  });

  window.addEventListener('algorise:cloud-synced', () => {
    if (!state.session) return;
    const histModal = document.getElementById('mobHistoryModal');
    if (histModal && !histModal.classList.contains('hidden')) return;
    const tag = document.activeElement && document.activeElement.tagName;
    if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;
    if (state.editingPunchId) return;
    renderAppView();
  });

  document.addEventListener('DOMContentLoaded', renderRoot);
})();
