/**
 * Global Portal Engine:
 * 1. Native Dropdown Guard (disables Select2 conflict cleanly)
 * 2. 7-Tier Hierarchical RBAC (Developer Top + Admin, Manager, In-Charge, Supervisor, Employee, Canteen)
 * 3. Global Clickable Employee Code -> Full 360-Degree Employee History Card Modal
 */

(function() {
  'use strict';

  function esc(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function fmtInr(num) {
    return '₹' + Number(num || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function safeReadJson(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      if (raw) return JSON.parse(raw);
    } catch(e) {}
    return fallback;
  }

  function disableSelect2Globally() {
    if (typeof jQuery !== 'undefined' && jQuery.fn && jQuery.fn.select2) {
      jQuery('.select2-hidden-accessible').each(function() {
        try { jQuery(this).select2('destroy'); } catch(e) {}
      });
      jQuery.fn.select2 = function() { return this; };
    }
    const isTouchDevice = 'ontouchstart' in window || navigator.maxTouchPoints > 0;
    if (isTouchDevice && /iPhone|iPad|iPod/.test(navigator.userAgent)) {
      document.querySelectorAll('input, select, textarea').forEach(function(input) {
        if (parseFloat(window.getComputedStyle(input).fontSize) < 16) input.style.fontSize = '16px';
      });
    }
  }
  window.disableSelect2Globally = disableSelect2Globally;

  // =========================================================================
  // 1. 7-TIER HIERARCHICAL RBAC ENGINE
  // =========================================================================
  const ROLE_TIERS = {
    developer: {
      level: 0, label: 'Developer (Root)', badgeBg: '#7c3aed', home: 'index.html',
      allowAll: true
    },
    admin: {
      level: 1, label: 'Factory Owner (Admin)', badgeBg: '#0f766e', home: 'index.html',
      allowAll: true
    },
    manager: {
      level: 2, label: 'Senior Manager', badgeBg: '#2563eb', home: 'index.html',
      allowAll: true
    },
    incharge: {
      level: 3, label: 'Floor In-Charge', badgeBg: '#0284c7', home: 'attendance.html',
      allowed: [
        'index.html', 'employees.html', 'employee-master.html', 'employee-management.html', 'employee-create.html',
        'attendance.html', 'attendance-logs.html', 'attendance-report.html', 'monthly-report.html',
        'biometric-devices.html', 'qr.html', 'nfc.html', 'office-times.html', 'daily-credit.html',
        'location-logs.html', 'attendance-settings.html', 'leave-request.html', 'leave-request-create.html',
        'shift-management.html', 'canteen.html', 'face-kiosk.html', 'users.html', 'user-management.html', 'roles.html',
        'companies.html', 'company.html', 'company-management.html', 'branches.html', 'departments.html', 'machines.html', 'posts.html'
      ]
    },
    supervisor: {
      level: 4, label: 'Shift Supervisor', badgeBg: '#d97706', home: 'attendance.html',
      allowed: [
        'attendance.html', 'attendance-logs.html', 'attendance-report.html', 'monthly-report.html',
        'qr.html', 'nfc.html', 'location-logs.html', 'daily-credit.html', 'office-times.html',
        'face-kiosk.html', 'supervisor.html', 'mobile.html',
        'departments.html', 'machines.html', 'posts.html'
      ]
    },
    employee: {
      level: 5, label: 'Employee', badgeBg: '#16a34a', home: 'attendance-logs.html',
      allowed: [
        'index.html', 'attendance-logs.html', 'monthly-report.html', 'payroll.html',
        'employees.html', 'leave-request-create.html', 'leave-request.html', 'advance-salaries.html',
        'canteen.html', 'mobile.html', 'qr.html'
      ]
    },
    canteen: {
      level: 6, label: 'Canteen Operator', badgeBg: '#dc2626', home: 'canteen.html',
      allowed: ['canteen.html', 'employees.html', 'index.html']
    }
  };

  function getSession() {
    const raw = safeReadJson('algorise_session', null) ||
      (() => { try { return JSON.parse(sessionStorage.getItem('algorise_session') || 'null'); } catch(e) { return null; } })();
    if (!raw || !raw.user || !raw.authenticated) return null;
    const isStale = (raw.expiresAt && Date.now() > Number(raw.expiresAt))
      || (!raw.sessionVer && !raw.syncToken)
      || raw.user.role === 'Owner / Super Admin'
      || raw.user.roleLabel === 'Owner / Super Admin';
    if (isStale) {
      try {
        localStorage.removeItem('algorise_session');
        sessionStorage.removeItem('algorise_session');
      } catch(e) {}
      const page = (window.location.pathname.split('/').pop() || '').toLowerCase();
      if (page && page !== 'login.html' && page !== 'mobile.html') {
        window.location.replace('login.html?redirect=' + encodeURIComponent(page));
      }
      return null;
    }
    if (!raw.user.roleKey) {
      raw.user.roleKey = 'admin';
      raw.user.roleLevel = 1;
      raw.user.roleLabel = 'Client Admin';
    }
    return raw;
  }

  function isPageAllowed(roleKey, pageName) {
    if (!pageName || pageName === 'login.html' || pageName === 'mobile.html') return true;
    const tier = ROLE_TIERS[roleKey] || ROLE_TIERS.admin;
    if (tier.allowAll) return true;
    if (tier.denied && tier.denied.includes(pageName)) return false;
    if (tier.allowed) return tier.allowed.includes(pageName);
    return true;
  }

  function switchDeveloperPreviewRole(newRoleKey) {
    const sess = getSession();
    if (!sess) return;
    const rootIsDev = sess.user.rootDeveloper === true || sess.user.roleKey === 'developer';
    if (!rootIsDev) return;
    const t = ROLE_TIERS[newRoleKey] || ROLE_TIERS.developer;
    sess.user.rootDeveloper = true;
    sess.user.roleKey = newRoleKey;
    sess.user.roleLevel = t.level;
    sess.user.roleLabel = t.label;
    sess.user.role = t.label;
    sess.user.homePage = t.home;
    try {
      localStorage.setItem('algorise_session', JSON.stringify(sess));
      sessionStorage.setItem('algorise_session', JSON.stringify(sess));
    } catch(e) {}
    window.location.href = t.home || 'index.html';
  }

  function applyRbacAndNavbar() {
    const sess = getSession();
    if (!sess) return;
    const user = sess.user;
    const roleKey = user.roleKey || 'admin';
    const tier = ROLE_TIERS[roleKey] || ROLE_TIERS.admin;
    const isRootDev = user.rootDeveloper === true || roleKey === 'developer';
    const currentPage = (window.location.pathname.split('/').pop() || 'index.html').toLowerCase();

    // 1b. Inject Add Employee link into Employee Management submenu if absent
    const empSubMenu = document.querySelector('#employee_management ul.sub-menu');
    if (empSubMenu && !empSubMenu.querySelector('a[href="employee-create.html"]')) {
      const addLi = document.createElement('li');
      addLi.className = 'nav-item';
      addLi.innerHTML = `<a href="employee-create.html" data-href="employee-create.html" class="nav-link">+ Add Employee (Aadhaar)</a>`;
      if (empSubMenu.firstChild) {
        empSubMenu.insertBefore(addLi, empSubMenu.firstChild.nextSibling);
      } else {
        empSubMenu.appendChild(addLi);
      }
    }

    // 1. Inject Canteen link into NobleUI Sidebar if absent
    const sideNav = document.querySelector('.sidebar-body ul.nav');
    if (sideNav && !sideNav.querySelector('a[href="canteen.html"]')) {
      const li = document.createElement('li');
      li.className = 'nav-item';
      li.innerHTML = `<a href="canteen.html" data-href="canteen.html" class="nav-link"><i class="link-icon" data-feather="coffee"></i><span class="link-title">Canteen &amp; Mess</span></a>`;
      sideNav.appendChild(li);
      if (window.feather) { try { window.feather.replace(); } catch(e) {} }
    }

    // 2. Render Role Tier Pill + Developer Role Switcher inside top navbar
    const navBarList = document.querySelector('.navbar .navbar-nav');
    if (navBarList && !document.getElementById('algoriseRoleBadgeItem')) {
      const li = document.createElement('li');
      li.id = 'algoriseRoleBadgeItem';
      li.className = 'nav-item d-flex align-items-center me-2';
      let switcherHtml = '';
      if (isRootDev) {
        switcherHtml = `<select id="algDevRoleSwitch" title="Developer Top-Level Role Switcher" style="margin-left:6px;max-width:145px;border:1px solid #cbd5e1;border-radius:6px;padding:2px 6px;font-size:11px;font-weight:700;background:#fff;color:#0f172a;cursor:pointer;text-overflow:ellipsis;">
          ${Object.entries(ROLE_TIERS).map(([k, v]) => `<option value="${k}" ${k === roleKey ? 'selected' : ''}>L${v.level}: ${esc(v.label)}</option>`).join('')}
        </select>`;
      }
      li.innerHTML = `
        <div class="d-flex align-items-center px-2 py-1 rounded" style="background:#f8fafc;border:1px solid #e2e8f0;font-size:11px;gap:4px;">
          <span class="badge text-white" style="background:${tier.badgeBg};font-size:10px;">L${tier.level} <span class="d-none d-xl-inline">${esc(tier.label)}</span></span>
          ${tier.level <= 3 ? `<a href="users.html" class="ms-1 fw-bold text-primary text-decoration-none d-none d-xxl-inline">Manage Roles</a>` : ''}
          ${user.empCode && roleKey === 'employee' ? `<a href="javascript:void(0)" data-emp-code="${esc(user.empCode)}" class="ms-1 fw-bold text-primary text-decoration-none">My Card (${esc(user.empCode)})</a>` : ''}
          ${switcherHtml}
        </div>`;
      navBarList.insertBefore(li, navBarList.firstChild);
      const sw = document.getElementById('algDevRoleSwitch');
      if (sw) sw.onchange = e => switchDeveloperPreviewRole(e.target.value);

      // Visible 1-tap Live Cloud Sync status badge + Logout button right in top navbar
      if (!document.getElementById('algTopSyncItem')) {
        const syncLi = document.createElement('li');
        syncLi.id = 'algTopSyncItem';
        syncLi.className = 'nav-item d-flex align-items-center ms-1 me-1';
        syncLi.innerHTML = `<button type="button" id="algTopSyncBtn" data-alg-sync-badge="1" class="btn btn-xs btn-sm fw-bold" style="font-size:11px;white-space:nowrap;background:#f8fafc;color:#475569;border:1px solid #cbd5e1;" title="Click to Sync Now with Cloud">Syncing...</button>`;
        navBarList.appendChild(syncLi);
        const sBtn = document.getElementById('algTopSyncBtn');
        if (sBtn) {
          sBtn.onclick = function() {
            if (window.AlgoriseCloudSync && AlgoriseCloudSync.syncNow) AlgoriseCloudSync.syncNow();
          };
        }
      }
      if (!document.getElementById('algTopLogoutItem')) {
        const outLi = document.createElement('li');
        outLi.id = 'algTopLogoutItem';
        outLi.className = 'nav-item d-flex align-items-center ms-1 me-2';
        outLi.innerHTML = `<button type="button" id="algTopLogoutBtn" class="btn btn-xs btn-sm btn-outline-danger fw-bold" style="font-size:11px;white-space:nowrap;" title="Sign Out"><i class="fa-solid fa-right-from-bracket me-1"></i>Logout</button>`;
        navBarList.appendChild(outLi);
        const outBtn = document.getElementById('algTopLogoutBtn');
        if (outBtn) {
          outBtn.onclick = function() {
            try {
              localStorage.removeItem('algorise_session');
              sessionStorage.removeItem('algorise_session');
            } catch(e) {}
            window.location.replace('login.html?logout=true');
          };
        }
      }
    }

    // Point legacy mobile/ navbar shortcut to the full RBAC Mobile PWA & collapse verbose shortcut labels <1200px
    document.querySelectorAll('.navbar a[href="mobile/"], .navbar a[href="./mobile/"]').forEach(a => {
      a.setAttribute('href', 'mobile.html');
    });
    document.querySelectorAll('.navbar .navbar-nav > li > a.btn').forEach(btn => {
      const icon = btn.querySelector('i');
      if (icon && btn.textContent.trim()) {
        const labelText = btn.textContent.trim();
        btn.innerHTML = '';
        btn.appendChild(icon);
        const sp = document.createElement('span');
        sp.className = 'alg-nav-shortcut-label ms-1';
        sp.textContent = labelText;
        btn.appendChild(sp);
        btn.title = labelText;
      }
    });

    // 3. Filter sidebar items strictly for lower client tiers
    if (!tier.allowAll && sideNav) {
      if (roleKey === 'supervisor') {
        sideNav.querySelectorAll('li.nav-category').forEach(cat => { cat.style.display = 'none'; });
        sideNav.querySelectorAll(':scope > li.nav-item').forEach(item => {
          const attCollapse = item.querySelector('#attendance_section, a[href="#attendance_section"]');
          if (!attCollapse) {
            item.style.setProperty('display', 'none', 'important');
          } else {
            const sub = item.querySelector('#attendance_section');
            if (sub) {
              sub.classList.add('show');
              const subUl = sub.querySelector('ul.sub-menu');
              if (subUl) {
                [
                  ['supervisor.html', 'Supervisor Photo & ID Onboard'],
                  ['departments.html', 'Departments (Add / Edit / Del)'],
                  ['machines.html', 'Machines (Add / Edit / Del)'],
                  ['posts.html', 'Designations (Add / Edit / Del)']
                ].forEach(([href, lbl]) => {
                  if (!subUl.querySelector(`a[href="${href}"]`)) {
                    const sLi = document.createElement('li');
                    sLi.className = 'nav-item';
                    sLi.innerHTML = `<a href="${href}" data-href="${href}" class="nav-link">${esc(lbl)}</a>`;
                    subUl.appendChild(sLi);
                  }
                });
              }
            }
            const tog = item.querySelector('a[href="#attendance_section"]');
            if (tog) tog.setAttribute('aria-expanded', 'true');
            const catPrev = item.previousElementSibling;
            if (catPrev && catPrev.classList.contains('nav-category')) catPrev.style.display = '';
          }
        });
        document.querySelectorAll('.navbar a[href$=".html"]').forEach(a => {
          const href = (a.getAttribute('href') || '').split('/').pop().toLowerCase();
          if (href && !isPageAllowed(roleKey, href)) {
            a.style.setProperty('display', 'none', 'important');
          }
        });
      }
      sideNav.querySelectorAll('a.nav-link[href$=".html"]').forEach(a => {
        const href = (a.getAttribute('href') || '').split('/').pop().toLowerCase();
        if (href && !isPageAllowed(roleKey, href)) {
          const item = a.closest('li.nav-item');
          if (item) item.style.display = 'none';
        }
      });
    }

    // 4. Enforce page-level access boundary cleanly
    if (!isPageAllowed(roleKey, currentPage)) {
      if (roleKey === 'supervisor' && currentPage !== 'login.html') {
        window.location.replace('attendance.html');
        return;
      }
      const pc = document.querySelector('.page-content') || document.querySelector('main');
      if (pc) {
        pc.dataset.algRbacBlocked = '1';
        pc.innerHTML = `
          <div class="card border-0 shadow-sm my-4" style="border-radius:14px;">
            <div class="card-body p-5 text-center">
              <div class="badge mb-3 text-white fs-6 px-3 py-2" style="background:${tier.badgeBg};">Access Restricted &bull; Tier L${tier.level}: ${esc(tier.label)}</div>
              <h4 class="fw-bold text-dark mb-2">You do not have permission for <code>${esc(currentPage)}</code></h4>
              <p class="text-muted small mb-4">Your active session is scoped to <strong>${esc(tier.label)}</strong> privileges under the 7-Tier PeopleOS Security Hierarchy.</p>
              <div class="d-flex justify-content-center gap-2">
                <a href="${esc(tier.home)}" class="btn btn-primary btn-sm">Go to My Workspace (${esc(tier.home)})</a>
                <a href="login.html?logout=true" class="btn btn-outline-secondary btn-sm">Switch Role / Login</a>
              </div>
            </div>
          </div>`;
      }
    }
  }

  // =========================================================================
  // 2. GLOBAL CLICKABLE EMPLOYEE CODE -> FULL 360 HISTORY CARD MODAL
  // =========================================================================
  function getFullEmployeeSnapshot(empCode) {
    const code = String(empCode || '').trim().toUpperCase();
    const roster = (window.AlgoriseAttendance && AlgoriseAttendance.getRoster)
      ? AlgoriseAttendance.getRoster()
      : safeReadJson('algorise_employee_roster_v1', []);
    const emp = roster.find(e => e.code.toUpperCase() === code) || {
      code, employee: 'OPERATOR ' + code, dept: 'OPERATIONS', designation: 'Factory Staff',
      shift: 'Day Shift A (08:30-19:00)', basic: 13500, age: 30, uan: '10123456' + code, esicNo: 'N/A', aadhaarMasked: '', aadhaarVerified: false
    };

    const punches = ((window.AlgoriseAttendance && AlgoriseAttendance.getPunches)
      ? AlgoriseAttendance.getPunches()
      : safeReadJson('algorise_punches', [])).filter(p => (p.code || '').toUpperCase() === code);

    const today = new Date().toISOString().slice(0, 10);
    const musterStore = safeReadJson('algorise_daily_muster_v1', {});
    const todayMuster = (musterStore[today] || []).find(m => (m.code || '').toUpperCase() === code) || null;

    const payrollList = (window.AlgorisePayroll && AlgorisePayroll.getRecords)
      ? AlgorisePayroll.getRecords()
      : safeReadJson('algorise_payroll_records_v3', []);
    const payRec = payrollList.find(r => (r.empCode || '').toUpperCase() === code) || null;

    const advList = safeReadJson('algorise_payroll_advances_v1', []).filter(a => (a.empCode || '').toUpperCase() === code);
    const loanList = safeReadJson('algorise_payroll_loans_v1', []).filter(l => (l.empCode || '').toUpperCase() === code);
    const canteenList = ((window.AlgoriseAttendance && AlgoriseAttendance.getCanteenLogs)
      ? AlgoriseAttendance.getCanteenLogs()
      : safeReadJson('algorise_canteen_logs_v1', [])).filter(c => (c.empCode || '').toUpperCase() === code);

    return { emp, punches, todayMuster, payRec, advList, loanList, canteenList };
  }

  function ensureCardModalDom() {
    if (document.getElementById('algoriseEmpHistoryModal')) return;
    const style = document.createElement('style');
    style.textContent = `
      .algorise-emp-code-pill, [data-emp-code] { cursor: pointer; }
      .algorise-emp-code-pill {
        display: inline-flex; align-items: center; gap: 4px;
        padding: 2px 8px; border-radius: 6px; font-weight: 700; font-size: 12px;
        background: #eff6ff; color: #1d4ed8; border: 1px solid #bfdbfe;
        transition: all .15s; text-decoration: none !important;
      }
      .algorise-emp-code-pill:hover { background: #2563eb; color: #ffffff !important; border-color: #1d4ed8; }
      #algoriseEmpHistoryModal {
        position: fixed; inset: 0; z-index: 100000; display: none;
        background: rgba(15, 23, 42, 0.65); overflow-y: auto; padding: 16px 12px;
        overscroll-behavior: contain;
        font-family: 'Plus Jakarta Sans', system-ui, sans-serif;
      }
      #algoriseEmpHistoryModal .alg-card-shell {
        max-width: 820px; max-height: 90dvh; margin: 12px auto; background: #ffffff; border-radius: 16px;
        box-shadow: 0 25px 60px rgba(0,0,0,0.35); overflow: hidden; color: #0f172a;
        display: flex; flex-direction: column;
      }
      #algoriseEmpHistoryModal .alg-tab-btn {
        border: none; background: transparent; padding: 8px 10px; font-size: 11px;
        font-weight: 700; color: #64748b; border-bottom: 2px solid transparent; cursor: pointer;
        white-space: nowrap;
      }
      #algoriseEmpHistoryModal .alg-tab-btn.active { color: #0f766e; border-bottom-color: #0f766e; }
      #algoriseEmpHistoryModal .alg-kpi-grid {
        display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px;
        padding: 14px 20px; background: #f8fafc; border-bottom: 1px solid #e2e8f0;
      }
      @media (max-width: 640px) {
        #algoriseEmpHistoryModal .alg-kpi-grid { grid-template-columns: repeat(2, 1fr); padding: 12px 14px; }
      }
    `;
    document.head.appendChild(style);

    const wrap = document.createElement('div');
    wrap.id = 'algoriseEmpHistoryModal';
    wrap.innerHTML = `<div class="alg-card-shell" id="algEmpCardContent"></div>`;
    wrap.addEventListener('click', function(e) {
      if (e.target === wrap) closeEmployeeHistoryCard();
    });
    if (!document._algEscHistoryBound) {
      document._algEscHistoryBound = true;
      document.addEventListener('keydown', function(e) {
        if (e.key === 'Escape') {
          const m = document.getElementById('algoriseEmpHistoryModal');
          if (m && m.style.display === 'block') closeEmployeeHistoryCard();
        }
      });
    }
    document.body.appendChild(wrap);
  }

  function closeEmployeeHistoryCard() {
    const m = document.getElementById('algoriseEmpHistoryModal');
    if (m) m.style.display = 'none';
  }

  function openEmployeeHistoryCard(empCode) {
    ensureCardModalDom();
    const modal = document.getElementById('algoriseEmpHistoryModal');
    const shell = document.getElementById('algEmpCardContent');
    const snap = getFullEmployeeSnapshot(empCode);
    const { emp, punches, todayMuster, payRec, advList, loanList, canteenList } = snap;
    const canteenTot = canteenList.reduce((s, c) => s + Number(c.total || 0), 0);
    const advTot = advList.filter(a => a.status === 'Approved').reduce((s, a) => s + Number(a.amount || 0), 0);
    const initials = (emp.employee || 'OP').split(/\s+/).slice(0, 2).map(w => w[0] || '').join('');

    const sess = getSession();
    const isSupViewer = !!(sess && sess.user && sess.user.roleKey === 'supervisor');
    const salBasis = emp.salaryBasis || 'Per Month';
    const salRate = Number(emp.salaryRate || emp.basic || 13500);
    const salLabel = salBasis === 'Per Day' ? `${fmtInr(salRate)} / Day` : salBasis === 'Per Hour' ? `${fmtInr(salRate)} / Hr` : `${fmtInr(salRate)} / Mo`;

    shell.innerHTML = `
      <div style="background:linear-gradient(135deg,#0f766e 0%,#134e4a 100%);color:#fff;padding:20px 24px;display:flex;justify-content:space-between;align-items:flex-start;gap:12px;">
        <div style="display:flex;gap:14px;align-items:center;">
          <div style="display:flex;flex-direction:column;align-items:center;gap:4px;flex-shrink:0;">
            <div style="width:72px;height:72px;min-width:72px;border-radius:12px;background:rgba(255,255,255,0.18);display:flex;align-items:center;justify-content:center;font-weight:800;font-size:20px;border:2px solid rgba(255,255,255,0.4);overflow:hidden;">
              ${emp.photoDataUrl ? `<img src="${emp.photoDataUrl}" style="width:100%;height:100%;object-fit:cover;" alt="Portrait">` : esc(initials)}
            </div>
            <div style="display:flex;gap:8px;align-items:center;justify-content:center;">
              <label style="font-size:10px;font-weight:700;color:#fef08a;cursor:pointer;text-decoration:underline;margin:0;">
                ${emp.photoDataUrl ? 'Change Pic' : 'Upload Pic'}
                <input type="file" id="algCardPhotoInput" accept="image/*" style="display:none;">
              </label>
              ${emp.photoDataUrl ? `<button type="button" id="algCardRemovePhotoBtn" style="background:rgba(239,68,68,0.2);border:1px solid rgba(254,202,202,0.7);color:#fecaca;border-radius:4px;padding:1px 5px;font-size:10px;font-weight:700;cursor:pointer;">Remove Pic</button>` : ''}
            </div>
          </div>
          <div>
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              <h5 style="margin:0;font-weight:800;font-size:18px;">${esc(emp.employee)}</h5>
              <span style="background:#fef08a;color:#713f12;font-family:monospace;font-size:12px;font-weight:800;padding:2px 8px;border-radius:6px;">ID: ${esc(emp.code)}</span>
              ${emp.aadhaarVerified
                ? `<span style="background:#dcfce7;color:#15803d;font-size:11px;font-weight:700;padding:2px 8px;border-radius:6px;">Aadhaar Verified (${esc(emp.aadhaarMasked)})</span>`
                : `<span style="background:rgba(255,255,255,0.16);color:#fed7aa;font-size:11px;font-weight:600;padding:2px 8px;border-radius:6px;">Aadhaar Upload Pending</span>`}
            </div>
            <div style="font-size:12px;color:#ccfbf1;margin-top:4px;">
              ${esc(emp.dept)} &bull; ${esc(emp.designation || 'Operator')} &bull; ${esc(emp.machineOrWork || 'Folding Line 1')}
            </div>
            <div style="font-size:11px;color:#99f6e4;margin-top:2px;font-family:monospace;">
              UAN: ${esc(emp.uan || 'Verified')} &bull; ESIC: ${esc(emp.esicNo || 'N/A')}
              ${emp.dob ? ` &bull; DOB: ${esc(emp.dob)}` : ''}${emp.gender ? ` (${esc(emp.gender)})` : ''}
            </div>
            ${emp.fatherName || emp.address ? `<div style="font-size:11px;color:#e2e8f0;margin-top:2px;">${emp.fatherName ? esc(emp.fatherName) + ' &bull; ' : ''}${esc(emp.address || '')}</div>` : ''}
          </div>
        </div>
        <button type="button" id="algCloseCardBtn" style="background:rgba(255,255,255,0.15);border:1px solid rgba(255,255,255,0.3);color:#fff;border-radius:8px;padding:6px 12px;font-size:12px;font-weight:700;cursor:pointer;">Close &times;</button>
      </div>

      <div class="alg-kpi-grid" style="${isSupViewer ? 'grid-template-columns:repeat(2,1fr);' : ''}">
        <div style="background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:10px;">
          <div style="font-size:10px;color:#64748b;font-weight:700;text-transform:uppercase;">Attendance / OT</div>
          <div style="font-size:16px;font-weight:800;color:#0f172a;">${payRec ? payRec.presentDays + '/' + payRec.workingDays + 'd' : (todayMuster ? todayMuster.status : 'Present')}</div>
          <div style="font-size:11px;color:#0f766e;">${payRec ? payRec.otHours + 'h 2x OT' : (todayMuster ? todayMuster.workedHours + 'h today' : 'Synced')}</div>
        </div>
        ${isSupViewer ? '' : `
        <div style="background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:10px;">
          <div style="font-size:10px;color:#64748b;font-weight:700;text-transform:uppercase;">Salary Per (${esc(salBasis)})</div>
          <div style="font-size:16px;font-weight:800;color:#15803d;">${esc(salLabel)}</div>
          <div style="font-size:11px;color:#64748b;">Net Take-Home: ${payRec ? fmtInr(payRec.net) : fmtInr(emp.basic)}</div>
        </div>
        <div style="background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:10px;">
          <div style="font-size:10px;color:#64748b;font-weight:700;text-transform:uppercase;">Kharchi &amp; Loans</div>
          <div style="font-size:16px;font-weight:800;color:#b91c1c;">${fmtInr(advTot)}</div>
          <div style="font-size:11px;color:#64748b;">Active Loans: ${loanList.filter(l => l.status === 'Active').length}</div>
        </div>`}
        <div style="background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:10px;">
          <div style="font-size:10px;color:#64748b;font-weight:700;text-transform:uppercase;">Canteen Account</div>
          <div style="font-size:16px;font-weight:800;color:#d97706;">${fmtInr(canteenTot)}</div>
          <div style="font-size:11px;color:#64748b;">${canteenList.length} Meal Coupon(s)</div>
        </div>
      </div>

      <div style="display:flex;gap:4px;padding:0 16px;border-bottom:1px solid #e2e8f0;background:#fff;flex-wrap:wrap;">
        <button type="button" class="alg-tab-btn active" data-alg-tab="att">1. Attendance &amp; Punches (${punches.length})</button>
        ${isSupViewer ? '' : `<button type="button" class="alg-tab-btn" data-alg-tab="pay">2. Payroll &amp; Statutory</button>
        <button type="button" class="alg-tab-btn" data-alg-tab="adv">3. Advances &amp; Loans (${advList.length + loanList.length})</button>`}
        <button type="button" class="alg-tab-btn" data-alg-tab="cnt">Canteen History (${canteenList.length})</button>
      </div>

      <div style="padding:18px 24px;flex:1 1 auto;min-height:0;overflow-y:auto;overscroll-behavior:contain;">
        <div id="algTab-att">
          ${todayMuster ? `<div style="padding:10px 12px;border-radius:8px;background:#f0fdfa;border:1px solid #99f6e4;font-size:12px;margin-bottom:12px;">
            <strong>Today's Muster (${esc(todayMuster.date)}):</strong> In <strong>${esc(todayMuster.inTime)}</strong> &rarr; Out <strong>${esc(todayMuster.outTime)}</strong> &bull; Worked <strong>${todayMuster.workedHours}h</strong> (+${todayMuster.otHours}h OT) &bull; Status: <strong>${esc(todayMuster.status)}</strong> (${esc(todayMuster.source)})
          </div>` : ''}
          ${punches.length ? `<table style="width:100%;border-collapse:collapse;font-size:12px;">
            <thead><tr style="background:#f1f5f9;text-align:left;"><th style="padding:6px;">Date &amp; Time</th><th style="padding:6px;">Shift</th><th style="padding:6px;">Dept / Machine</th><th style="padding:6px;">Hrs</th><th style="padding:6px;">Type / Method</th></tr></thead>
            <tbody>${punches.slice(0, 25).map(p => `<tr style="border-bottom:1px solid #f1f5f9;">
              <td style="padding:6px;"><strong>${esc(p.date || '')}</strong><div style="font-size:11px;color:#64748b;">${esc(p.time)}</div></td>
              <td style="padding:6px;">${esc(p.shift || 'Day Shift A')}</td>
              <td style="padding:6px;"><div>${esc(p.dept || '')}</div><div style="font-size:11px;color:#0f766e;">${esc(p.machineOrWork || '-')}</div></td>
              <td style="padding:6px;font-weight:700;">${Number(p.dutyHours || 12)}h</td>
              <td style="padding:6px;"><span style="font-weight:700;">${esc(p.type)}</span><div style="font-size:10px;color:#64748b;">${esc(p.method)}</div></td>
            </tr>`).join('')}</tbody>
          </table>` : `<div style="font-size:12px;color:#64748b;">No gate punch timestamps logged for ${esc(emp.code)} yet; present via Daily Muster.</div>`}
        </div>

        <div id="algTab-pay" style="display:none;">
          ${payRec ? `<table style="width:100%;border-collapse:collapse;font-size:12px;">
            <tr style="border-bottom:1px solid #f1f5f9;"><td style="padding:6px;">Earned Basic + HRA (${payRec.presentDays}/${payRec.workingDays}d)</td><td style="padding:6px;text-align:right;font-weight:700;">${fmtInr(payRec.basic + payRec.hra)}</td></tr>
            <tr style="border-bottom:1px solid #f1f5f9;"><td style="padding:6px;">2x Overtime (${payRec.otHours}h) + Bonus</td><td style="padding:6px;text-align:right;font-weight:700;">${fmtInr(payRec.otPay + payRec.bonus)}</td></tr>
            <tr style="border-bottom:1px solid #e2e8f0;background:#f8fafc;"><td style="padding:6px;font-weight:700;">Gross Earnings</td><td style="padding:6px;text-align:right;font-weight:800;color:#2563eb;">${fmtInr(payRec.gross)}</td></tr>
            <tr style="border-bottom:1px solid #f1f5f9;"><td style="padding:6px;">EPF (12%) + ESIC (0.75%) + PT + LWF</td><td style="padding:6px;text-align:right;color:#dc2626;">- ${fmtInr(payRec.epf + payRec.esic + payRec.pt + (payRec.lwf || 0))}</td></tr>
            <tr style="border-bottom:1px solid #f1f5f9;"><td style="padding:6px;">Saturday Kharchi / Advances</td><td style="padding:6px;text-align:right;color:#dc2626;">- ${fmtInr(payRec.advance)}</td></tr>
            <tr style="border-bottom:1px solid #e2e8f0;background:#f0fdf4;"><td style="padding:8px;font-weight:800;">Net Payable Salary</td><td style="padding:8px;text-align:right;font-weight:800;color:#15803d;">${fmtInr(payRec.net)}</td></tr>
          </table>
          <div style="margin-top:10px;display:flex;gap:8px;"><a href="payroll.html" style="font-size:12px;font-weight:700;color:#0f766e;">Open Payroll &amp; Form XIX Payslip &rarr;</a></div>` : `<div style="font-size:12px;color:#64748b;">Monthly Base Basic configured at ${fmtInr(emp.basic)}.</div>`}
        </div>

        <div id="algTab-adv" style="display:none;font-size:12px;">
          <h6 style="font-weight:700;margin-bottom:6px;">Advance / Saturday Kharchi History</h6>
          ${advList.length ? `<ul style="padding-left:18px;margin-bottom:12px;">${advList.map(a => `<li><strong>${esc(a.date)}</strong>: ${fmtInr(a.amount)} — ${esc(a.reason)} (<strong>${esc(a.status)}</strong>)</li>`).join('')}</ul>` : '<div style="color:#64748b;margin-bottom:10px;">No advance salary vouchers recorded.</div>'}
          <h6 style="font-weight:700;margin-bottom:6px;">Staff Welfare Loans</h6>
          ${loanList.length ? `<ul style="padding-left:18px;">${loanList.map(l => `<li><strong>${esc(l.id)}</strong>: Principal ${fmtInr(l.amount)} (${l.paidEmis}/${l.tenureMonths} EMIs paid, Remaining: <strong>${fmtInr(l.remaining)}</strong>)</li>`).join('')}</ul>` : '<div style="color:#64748b;">No active staff loans.</div>'}
        </div>

        <div id="algTab-cnt" style="display:none;font-size:12px;">
          <div style="display:flex;gap:8px;margin-bottom:12px;flex-wrap:wrap;align-items:center;background:#fffbeb;padding:10px;border-radius:8px;border:1px solid #fde68a;">
            <strong>Quick Canteen Token:</strong>
            <select id="algQuickMealSel" style="padding:4px 8px;border:1px solid #cbd5e1;border-radius:6px;font-size:12px;">
              <option value="Morning Chai & Snacks|15">Chai &amp; Snacks (₹15)</option>
              <option value="Standard Lunch Thali|55">Lunch Thali (₹55)</option>
              <option value="Night Shift Dinner Thali|55">Dinner Thali (₹55)</option>
              <option value="Tea / Coffee Cup|10">Tea / Coffee (₹10)</option>
            </select>
            <button type="button" id="algIssueMealBtn" style="background:#0f766e;color:#fff;border:none;border-radius:6px;padding:5px 12px;font-weight:700;cursor:pointer;">Charge Token</button>
          </div>
          ${canteenList.length ? `<table style="width:100%;border-collapse:collapse;">
            <thead><tr style="background:#f1f5f9;text-align:left;"><th style="padding:6px;">Token</th><th style="padding:6px;">Item</th><th style="padding:6px;">Date / Time</th><th style="padding:6px;text-align:right;">Total</th></tr></thead>
            <tbody>${canteenList.map(c => `<tr style="border-bottom:1px solid #f1f5f9;">
              <td style="padding:6px;font-weight:700;">${esc(c.id)}</td><td style="padding:6px;">${esc(c.item)} x${c.qty}</td>
              <td style="padding:6px;">${esc(c.date)} ${esc(c.time)}</td><td style="padding:6px;text-align:right;font-weight:700;">${fmtInr(c.total)}</td>
            </tr>`).join('')}</tbody>
          </table>` : `<div style="color:#64748b;">No canteen meal tokens recorded yet.</div>`}
        </div>
      </div>`;

    modal.style.display = 'block';
    shell.querySelector('#algCloseCardBtn').onclick = closeEmployeeHistoryCard;
    const cardPhotoIn = shell.querySelector('#algCardPhotoInput');
    if (cardPhotoIn) {
      cardPhotoIn.onchange = function() {
        const f = this.files && this.files[0];
        if (!f) return;
        const r = new FileReader();
        r.onload = ev => {
          const im = new Image();
          im.onload = () => {
            const sc = Math.min(1, 180 / Math.max(im.width || 1, 1));
            const cn = document.createElement('canvas');
            cn.width = Math.round((im.width || 180) * sc);
            cn.height = Math.round((im.height || 180) * sc);
            cn.getContext('2d').drawImage(im, 0, 0, cn.width, cn.height);
            const url = cn.toDataURL('image/jpeg', 0.72);
            if (window.AlgoriseAttendance && AlgoriseAttendance.updateEmployeeAssignment) {
              AlgoriseAttendance.updateEmployeeAssignment(emp.code, { photoDataUrl: url });
            }
            openEmployeeHistoryCard(emp.code);
          };
          im.src = ev.target.result;
        };
        r.readAsDataURL(f);
      };
    }
    const cardRemoveBtn = shell.querySelector('#algCardRemovePhotoBtn');
    if (cardRemoveBtn) {
      cardRemoveBtn.onclick = function() {
        if (window.AlgoriseAttendance && AlgoriseAttendance.updateEmployeeAssignment) {
          AlgoriseAttendance.updateEmployeeAssignment(emp.code, { photoDataUrl: '' });
        }
        openEmployeeHistoryCard(emp.code);
      };
    }
    shell.querySelectorAll('.alg-tab-btn').forEach(b => {
      b.onclick = function() {
        shell.querySelectorAll('.alg-tab-btn').forEach(x => x.classList.remove('active'));
        b.classList.add('active');
        ['att', 'pay', 'adv', 'cnt'].forEach(t => {
          const panel = shell.querySelector('#algTab-' + t);
          if (panel) panel.style.display = (t === b.dataset.algTab) ? 'block' : 'none';
        });
      };
    });
    const mealBtn = shell.querySelector('#algIssueMealBtn');
    if (mealBtn) {
      mealBtn.onclick = function() {
        const val = shell.querySelector('#algQuickMealSel').value.split('|');
        if (window.AlgoriseAttendance && AlgoriseAttendance.issueCanteenToken) {
          AlgoriseAttendance.issueCanteenToken({ empCode: emp.code, employee: emp.employee, dept: emp.dept, item: val[0], unitPrice: Number(val[1]), qty: 1 });
        } else {
          const list = safeReadJson('algorise_canteen_logs_v1', []);
          list.unshift({ id: 'CNT-' + Math.floor(600 + Math.random() * 399), empCode: emp.code, employee: emp.employee, dept: emp.dept, item: val[0], qty: 1, unitPrice: Number(val[1]), total: Number(val[1]), date: new Date().toISOString().slice(0, 10), time: 'Just now', issuedBy: 'Card Counter' });
          localStorage.setItem('algorise_canteen_logs_v1', JSON.stringify(list));
        }
        openEmployeeHistoryCard(emp.code);
        const tabBtn = document.querySelector('#algoriseEmpHistoryModal .alg-tab-btn[data-alg-tab="cnt"]');
        if (tabBtn) tabBtn.click();
      };
    }
  }

  function canAccessCurrentPage() {
    const sess = getSession();
    if (!sess) return true;
    const roleKey = (sess.user && sess.user.roleKey) || 'admin';
    const currentPage = (window.location.pathname.split('/').pop() || 'index.html').toLowerCase();
    return isPageAllowed(roleKey, currentPage);
  }

  function enhanceClickableEmployeeCodes() {
    const pc = document.querySelector('.page-content') || document.querySelector('main');
    if (!pc) return;
    const roster = safeReadJson('algorise_employee_roster_v1', []);
    const validIds = new Set(roster.map(e => String(e.code).toUpperCase()));

    pc.querySelectorAll('td, div, small, strong, span').forEach(el => {
      if (el.dataset.algEmpBound || el.closest('#algoriseEmpHistoryModal') || el.children.length > 0) return;
      const txt = (el.textContent || '').trim();
      if (/^EMP-\d{3,6}$/i.test(txt) || /^\d{12}$/.test(txt) || (validIds.has(txt.toUpperCase()) && /^[A-Z0-9-]{3,16}$/i.test(txt))) {
        el.dataset.algEmpBound = '1';
        el.setAttribute('data-emp-code', txt.toUpperCase());
        el.classList.add('algorise-emp-code-pill');
        el.title = 'Click to view full Employee History Card';
      }
    });
  }

  window.AlgoriseRBAC = { ROLE_TIERS, getSession, isPageAllowed, canAccessCurrentPage, switchDeveloperPreviewRole };
  window.AlgoriseEmployeeCard = { open: openEmployeeHistoryCard, close: closeEmployeeHistoryCard };

  document.addEventListener('click', function(e) {
    const target = e.target.closest('[data-emp-code]');
    if (target) {
      e.preventDefault();
      e.stopPropagation();
      openEmployeeHistoryCard(target.getAttribute('data-emp-code'));
    }
  });

  function setupMobilePwaAndResponsive() {
    try {
      if (document.head && !document.querySelector('link[rel="manifest"]')) {
        const m = document.createElement('link');
        m.rel = 'manifest';
        m.href = 'manifest.webmanifest';
        document.head.appendChild(m);
      }
      if (document.head && !document.getElementById('algGlobalMobileCss')) {
        const st = document.createElement('style');
        st.id = 'algGlobalMobileCss';
        st.textContent = `
          @media (max-width: 767px) {
            .page-wrapper { margin-left: 0 !important; width: 100% !important; }
            .page-content { padding: 72px 10px 80px 10px !important; }
            .modal-dialog { margin: 8px auto !important; max-width: calc(100vw - 16px) !important; }
          }`;
        document.head.appendChild(st);
      }
      if ('serviceWorker' in navigator && location.protocol.startsWith('http')) {
        navigator.serviceWorker.register('sw.js').catch(function() {});
      }
      let deferredInstallPrompt = null;
      window.addEventListener('beforeinstallprompt', function(ev) {
        ev.preventDefault();
        deferredInstallPrompt = ev;
        const navList = document.querySelector('.navbar .navbar-nav');
        if (navList && !document.getElementById('algInstallAppBtn')) {
          const btnLi = document.createElement('li');
          btnLi.className = 'nav-item d-flex align-items-center me-2';
          btnLi.innerHTML = `<button type="button" id="algInstallAppBtn" class="btn btn-xs btn-sm btn-success fw-bold" style="font-size:11px;white-space:nowrap;">Install App</button>`;
          navList.insertBefore(btnLi, navList.firstChild);
          btnLi.querySelector('#algInstallAppBtn').onclick = async function() {
            if (!deferredInstallPrompt) return;
            deferredInstallPrompt.prompt();
            try { await deferredInstallPrompt.userChoice; } catch(e) {}
            deferredInstallPrompt = null;
          };
        }
      });
    } catch(e) {}
  }

  function bootPortalEnhancements() {
    setupMobilePwaAndResponsive();
    disableSelect2Globally();
    applyRbacAndNavbar();
    ensureCardModalDom();
    enhanceClickableEmployeeCodes();
  }

  document.addEventListener('DOMContentLoaded', bootPortalEnhancements);
  if (typeof jQuery !== 'undefined') {
    jQuery(document).ready(disableSelect2Globally);
  }
})();
